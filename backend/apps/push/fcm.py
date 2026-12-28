"""FCM(Firebase Cloud Messaging) HTTP v1 으로 폰에 알림을 보낸다.

서비스 계정 열쇠(환경변수 FCM_SERVICE_ACCOUNT_JSON, Firebase 콘솔의 프로젝트 설정 >
서비스 계정에서 받은 JSON 그대로)로 한 시간짜리 접근 토큰을 받고, 기기마다 한 번씩
보낸다. v1 에는 여러 기기에 한꺼번에 보내는 주소가 없다.

토큰 교환은 google-auth 가 한다. 열쇠로 서명한 JWT 를 보내는 방식이라 직접 짜면 RSA 서명을
손으로 다뤄야 한다. 교환에 쓰는 HTTP 는 이미 있는 urllib3 로 한다(google-auth 의 기본
requests 는 이 저장소에 없다).
"""

from __future__ import annotations

import json
import logging

import google.auth.exceptions
import google.auth.transport.urllib3
import httpx
import urllib3
from django.conf import settings
from google.oauth2 import service_account

logger = logging.getLogger(__name__)

SCOPE = "https://www.googleapis.com/auth/firebase.messaging"
TIMEOUT = httpx.Timeout(5.0)

# 앱이 만드는 알림 채널(앱 저장소 PushSetting.CHANNEL_ID 와 같은 값). 사용자가 폰 설정에서 이 채널만 끌 수 있다.
CHANNEL_ID = "study"
# 같은 tag 의 알림은 알림 창에서 앞 것을 덮는다. 고른 시각 알림을 안 본 채 22시 알림이 오면 하나만 남는다.
TAG = "study"
# 폰이 꺼져 있다가 다음 날 아침에 켜지면 "오늘 공부" 알림이 어제 것으로 도착한다. 한 시간 안에
# 못 전하면 버린다.
TTL = "3600s"

# 401·403 가운데 토큰 하나 때문에 오는 것. 회원이 아무 토큰이나 넣어 일으킬 수 있다.
TOKEN_AUTH_CODES = {"SENDER_ID_MISMATCH", "THIRD_PARTY_AUTH_ERROR"}

SENT = "sent"
GONE = "gone"
FAILED = "failed"


class FcmNotConfigured(Exception):
    """FCM_SERVICE_ACCOUNT_JSON 이 없거나 읽을 수 없다."""


class FcmAuthError(Exception):
    """접근 토큰을 받지 못했다. 열쇠가 지워졌거나 망가졌다. 보내기 전에 멈춘다."""


class FcmUnavailable(Exception):
    """구글 토큰 서버에 닿지 못했다. 열쇠는 맞을 수 있다. 다음 시각에 다시 돈다."""


class Sender:
    """한 번 돌 때 하나 만든다. 접근 토큰은 한 시간 동안 쓸 수 있고 한 번은 몇 초면 끝난다."""

    def __init__(self) -> None:
        raw = settings.FCM_SERVICE_ACCOUNT_JSON
        if not raw:
            raise FcmNotConfigured("FCM_SERVICE_ACCOUNT_JSON 이 비어 있다")
        try:
            info = json.loads(raw)
            if not isinstance(info, dict):
                raise ValueError("JSON 객체가 아니다")
            credentials = service_account.Credentials.from_service_account_info(
                info, scopes=[SCOPE]
            )
            project = info["project_id"]
        except (ValueError, KeyError) as exc:
            # 문구에 열쇠 내용을 넣지 않는다. 예외 이름만으로 어디가 틀렸는지 안다.
            raise FcmNotConfigured(
                f"FCM_SERVICE_ACCOUNT_JSON 을 읽지 못했다({type(exc).__name__})"
            ) from exc
        # 제한을 두지 않으면 연결이 반쯤 열린 채 멈췄을 때 명령이 끝나지 않는다. Railway 크론은 앞 실행이
        # 돌고 있으면 다음 시각을 건너뛰므로 알림과 정리가 오류 없이 멈춘다.
        http = urllib3.PoolManager(timeout=urllib3.Timeout(total=10))
        try:
            credentials.refresh(google.auth.transport.urllib3.Request(http))
        except google.auth.exceptions.TransportError as exc:
            raise FcmUnavailable(f"구글 토큰 서버에 닿지 못했다({type(exc).__name__})") from exc
        except google.auth.exceptions.GoogleAuthError as exc:
            # 세 번 다시 해도 5xx 면 retryable 이 붙어 온다. 열쇠가 아니라 구글 쪽 장애다.
            if getattr(exc, "retryable", False):
                raise FcmUnavailable(
                    f"구글 토큰 서버가 응답하지 않았다({type(exc).__name__})"
                ) from exc
            raise FcmAuthError(f"접근 토큰을 받지 못했다({type(exc).__name__})") from exc

        self._url = f"https://fcm.googleapis.com/v1/projects/{project}/messages:send"
        self._client = httpx.Client(
            timeout=TIMEOUT, headers={"Authorization": f"Bearer {credentials.token}"}
        )

    def __enter__(self) -> Sender:
        return self

    def __exit__(self, *exc) -> None:
        self._client.close()

    def send(self, token: str, title: str, body: str) -> str:
        """SENT, GONE(앱을 지웠거나 토큰이 바뀌었다. 부르는 쪽이 지운다), FAILED 중 하나.

        로그에 토큰을 넣지 않는다. 표준 출력은 호스팅 업체의 로그로 나간다.
        """
        message = {
            "message": {
                "token": token,
                "notification": {"title": title, "body": body},
                "android": {
                    "ttl": TTL,
                    "notification": {"channel_id": CHANNEL_ID, "tag": TAG},
                },
            }
        }
        try:
            response = self._client.post(self._url, json=message)
        except httpx.HTTPError as exc:
            logger.warning("FCM 연결 실패: %s", type(exc).__name__)
            return FAILED

        if response.status_code == 200:
            return SENT
        code = _error_code(response)
        # 앱을 지웠거나 데이터를 지워 토큰이 죽었다.
        if code == "UNREGISTERED":
            return GONE
        # 401·403 도 이 기기 하나의 실패로 센다. SENDER_ID_MISMATCH(다른 Firebase 프로젝트의 토큰)나
        # THIRD_PARTY_AUTH_ERROR 는 토큰 하나의 일이고, 토큰은 회원이 보낸 값 그대로라 누구나 넣을 수 있다.
        # 여기서 멈추면 순서상 그 뒤의 사람들이 그 시각 알림을 못 받는다. 열쇠가 정말 틀렸으면 모든 기기가
        # 실패해 명령의 "하나도 못 보냄" 이 잡는다. 토큰 때문에 올 수 없는 401·403(서비스 계정의 권한,
        # 꺼진 FCM API)은 대상이 한 대뿐인 시각에도 알도록 오류로 남긴다. Sentry 로 간다.
        if response.status_code in (401, 403) and code not in TOKEN_AUTH_CODES:
            logger.error("FCM 인증 거절: %s %s", response.status_code, code)
            return FAILED
        # 400(INVALID_ARGUMENT)은 토큰이 망가졌을 때도 오지만, 보낸 내용이 틀렸을 때도 온다.
        # 후자를 GONE 으로 보면 한 번 도는 동안 모든 기기를 지운다. 죽은 토큰은 언젠가
        # UNREGISTERED 로 바뀌므로 여기서는 남긴다.
        logger.warning("FCM 실패: %s %s", response.status_code, code)
        return FAILED


def _error_code(response: httpx.Response) -> str:
    """FCM 오류 응답의 details[].errorCode. 없으면 error.status, 그것도 없으면 빈 문자열."""
    try:
        data = response.json()
    except ValueError:
        return ""
    error = data.get("error") if isinstance(data, dict) else None
    if not isinstance(error, dict):
        return ""
    details = error.get("details")
    for detail in details if isinstance(details, list) else []:
        if isinstance(detail, dict) and detail.get("errorCode"):
            return str(detail["errorCode"])
    return str(error.get("status") or "")
