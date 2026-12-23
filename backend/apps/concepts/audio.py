"""개념 카드의 소리. 그림 자막을 읽어 주고, 앱은 읽는 시간에 맞춰 장면을 넘긴다.

topic_audio 명령이 카드마다 mp3 하나를 만들어 Railway 버킷에 올리고, 장면 시작 초를 audio.json 에
적는다. 앱은 이 서버를 거쳐 받는다(TopicAudioView). 버킷이 Tigris 위에 있어서, 폰이 버킷에서 바로
받으면 폰의 IP 가 Tigris 로 간다. 그러면 처리방침에 업체를 더 적어야 한다. 서버는 버킷에서 받은
파일을 디스크에 두고 다음부터는 거기서 준다(fetch).

audio.json 은 {slug: [카드마다 {"voice", "digest", "scenes"} 또는 null]} 이다. 글 파일에 넣지 않는
것은 load_topics 가 카드가 바뀐 것으로 쳐서 주제를 검수 대기로 내리기 때문이다.

지문(digest)은 만드는 방식의 판(MAKE), 목소리, 장면마다 자막과 읽는 말로 만든다. 읽는 말은
장면의 speak, 없으면 자막이다. 자막이나 speak 를 고치고 소리를 다시 안 만들면 지문이 안 맞아
소리를 내보내지 않는다. 화면과 다른 말을 읽는 소리가 나가는 것보다 소리가 없는 편이 낫다.
"""

from __future__ import annotations

import contextlib
import hashlib
import hmac
import http.client
import json
import logging
import os
import tempfile
import threading
import time
import urllib.request
from datetime import UTC, datetime
from functools import cache
from pathlib import Path
from urllib.parse import quote, urlsplit

from django.conf import settings
from django.urls import reverse

logger = logging.getLogger(__name__)

INDEX_PATH = Path(__file__).parent / "audio.json"
# 주제마다 하나로 고정한다. 번호가 홀수면 남자, 짝수면 여자 목소리다(사용자 결정, 12-17).
MALE = "ko-KR-HyunsuMultilingualNeural"
FEMALE = "en-US-EmmaMultilingualNeural"
# 버킷이 답하지 않으면 이만큼 기다리고 포기한다. 요청을 받는 스레드가 8개뿐이라(Procfile) 오래
# 기다리면 로그인과 문제풀기까지 멈춘다.
TIMEOUT = 3
# 버킷이 한 번 실패하면 이 동안은 부르지 않고 바로 실패를 돌려준다. 앱은 소리 없이 넘긴다.
REST = 30
# 버킷에서 받은 소리를 두는 곳. 운영 컨테이너의 /tmp 는 메모리가 아니라 디스크(overlay)다(12-23 확인).
# 열쇠는 TopicAudioView 가 audio.json 과 맞춰 본 것만 오므로 지금 소리 수(871장, 약 130MB)를 넘지 않는다.
# 새로 배포하면 비워진다. 다시 띄우기만 하면 남을 수 있지만, 이름에 지문이 있어 틀린 소리는 안 나간다.
CACHE_DIR = Path(tempfile.gettempdir()) / "devvoca-topic-audio"
# 소리를 만드는 방식(장면 사이, 음량, 비트레이트)을 바꾸면 올린다. 지문이 모두 바뀌어 새 주소로
# 올라가므로, 폰에 캐시된 옛 mp3 가 새 장면 시작 초와 어긋나지 않는다.
MAKE = "1"

Entry = dict  # {"voice": str, "digest": str, "scenes": list[float]}


def voice_for(code: str) -> str:
    return MALE if int(code[1:]) % 2 else FEMALE


def spoken(scene: dict) -> str:
    """장면에서 소리로 읽는 말. 자막을 그대로 읽으면 뜻이 바뀌는 장면만 speak 를 따로 둔다."""
    return scene.get("speak") or scene["caption"]


def digest(voice: str, card: dict) -> str:
    # speak 가 있는 장면은 자막도 넣는다. 자막만 고치고 speak 를 잊으면 옛 말이 나가지 않게 한다.
    # speak 가 없는 장면은 자막 하나라, speak 를 들이기 전에 만든 지문이 그대로 맞는다.
    said = [
        f"{scene['caption']}\t{scene['speak']}" if scene.get("speak") else scene["caption"]
        for scene in card["figure"]["scenes"]
    ]
    return hashlib.sha256("\n".join([MAKE, voice, *said]).encode()).hexdigest()[:8]


def object_key(slug: str, number: int, card_digest: str) -> str:
    return f"topics/{slug}/{number}-{card_digest}.mp3"


@cache
def index() -> dict[str, list[Entry | None]]:
    """audio.json. 배포에 같이 실리므로 프로세스마다 한 번만 읽는다.

    로컬에서 topic_audio 를 돌린 뒤에는 runserver 를 다시 켜야 새 파일을 읽는다.
    """
    if not INDEX_PATH.exists():
        return {}
    return json.loads(INDEX_PATH.read_text(encoding="utf-8"))


def entry_for(slug: str, number: int, card: dict) -> Entry | None:
    """number 번째 카드(1부터)의 소리 정보. 없거나 자막과 안 맞으면 None."""
    if not all(settings.TOPIC_AUDIO_BUCKET.values()):
        return None
    entries = index().get(slug) or []
    entry = entries[number - 1] if number <= len(entries) else None
    if not entry or entry["digest"] != digest(entry["voice"], card):
        return None
    return entry


def card_audio(slug: str, number: int, card: dict) -> dict | None:
    """주제 상세의 카드마다 붙는 audio 칸."""
    entry = entry_for(slug, number, card)
    if entry is None:
        return None
    file = f"{number}-{entry['digest']}"
    return {
        "url": reverse("topic-audio", kwargs={"slug": slug, "file": file}),
        "scenes": entry["scenes"],
    }


class Bucket:
    """S3 꼴 저장소에 파일 하나를 올리고 받는다.

    서명(SigV4)을 직접 만든다. boto3 를 들이기에는 쓰는 곳이 받기와 올리기 둘뿐이다.
    Railway 버킷은 버킷 이름이 호스트 앞에 붙는 주소(virtual-host)를 쓰고 지역은 auto 다.
    """

    region = "auto"

    def __init__(self, endpoint: str, name: str, key_id: str, secret: str) -> None:
        self.host = f"{name}.{urlsplit(endpoint).netloc}"
        self.key_id = key_id
        self.secret = secret

    def get(self, key: str) -> bytes:
        with urllib.request.urlopen(self._request("GET", key), timeout=TIMEOUT) as response:
            return response.read()

    def put(self, key: str, body: bytes, content_type: str) -> None:
        request = self._request("PUT", key, body, {"content-type": content_type})
        urllib.request.urlopen(request, timeout=30).close()

    def _request(
        self, method: str, key: str, body: bytes = b"", extra: dict | None = None
    ) -> urllib.request.Request:
        now = datetime.now(UTC)
        stamp, day = now.strftime("%Y%m%dT%H%M%SZ"), now.strftime("%Y%m%d")
        path = "/" + quote(key, safe="/~")
        payload = hashlib.sha256(body).hexdigest()
        headers = {
            "host": self.host,
            "x-amz-content-sha256": payload,
            "x-amz-date": stamp,
            **(extra or {}),
        }
        names = ";".join(sorted(headers))
        canonical = "\n".join(
            [
                method,
                path,
                "",
                *(f"{name}:{headers[name]}" for name in sorted(headers)),
                "",
                names,
                payload,
            ]
        )
        scope = f"{day}/{self.region}/s3/aws4_request"
        to_sign = "\n".join(
            ["AWS4-HMAC-SHA256", stamp, scope, hashlib.sha256(canonical.encode()).hexdigest()]
        )
        signing = f"AWS4{self.secret}".encode()
        for part in (day, self.region, "s3", "aws4_request"):
            signing = hmac.new(signing, part.encode(), hashlib.sha256).digest()
        signature = hmac.new(signing, to_sign.encode(), hashlib.sha256).hexdigest()
        headers["authorization"] = (
            f"AWS4-HMAC-SHA256 Credential={self.key_id}/{scope}, "
            f"SignedHeaders={names}, Signature={signature}"
        )
        # Host 는 urllib 가 주소에서 붙인다. 서명한 값과 같다.
        del headers["host"]
        return urllib.request.Request(
            f"https://{self.host}{path}",
            data=body if method == "PUT" else None,
            headers=headers,
            method=method,
        )


_rest_until = 0.0
# 디스크에 못 쓴 것을 이 프로세스가 이미 기록했는지. 계속 못 쓰면 소리 요청마다 Sentry 오류가 쌓여
# 무료 한도를 다 쓰므로 처음 한 번만 남긴다.
_disk_failed = False
# 버킷에 없다고(404) 이미 기록한 열쇠. 그 카드를 누를 때마다 기록하면 Sentry 무료 한도를 다 쓰므로 열쇠마다
# 처음 한 번만 남긴다. 버킷은 계속 부르므로 파일을 다시 올리면 배포 없이 바로 나간다. 열쇠는
# TopicAudioView 가 audio.json 과 맞춰 본 것만 오므로 카드 수를 넘지 않는다.
_missing_logged: set[str] = set()


def fetch(key: str) -> bytes | None:
    """소리 파일 하나. 디스크에 있으면 거기서, 없으면 버킷에서 받아 디스크에 두고 준다.

    버킷에서 받는 동안(0.4~0.6초) 요청을 받는 스레드 하나가 묶인다. 스레드가 8개뿐이라 소리를 듣는
    사람이 많으면 다른 요청이 줄을 섰다. 디스크에 두면 카드마다 배포 뒤 한 번만 묶인다.
    버킷이 실패하면 None 이고, REST 초 동안 다시 부르지 않는다. 쉬는 동안에도 디스크에 있는 파일은 준다.
    파일 하나가 없는 것(404)은 쉬지 않고, 오류 기록은 열쇠마다 처음 한 번만 남긴다.
    """
    global _rest_until
    path = CACHE_DIR / key
    try:
        return path.read_bytes()
    except OSError:
        pass
    if time.monotonic() < _rest_until:
        return None
    try:
        data = Bucket(**settings.TOPIC_AUDIO_BUCKET).get(key)
    except (OSError, http.client.HTTPException) as exc:
        # urllib 의 HTTPError·URLError 와 시간 초과는 OSError, 받다 끊긴 것은 HTTPException 이다.
        if getattr(exc, "code", None) == 404:
            # 파일 하나가 없는 것은 버킷이 멈춘 것이 아니라 쉬지 않는다. 기록은 열쇠마다 한 번이다.
            if key in _missing_logged:
                return None
            _missing_logged.add(key)
        else:
            _rest_until = time.monotonic() + REST
        # 예외 메시지에는 열쇠가 없어 기록에 따로 넣는다.
        logger.exception("개념 소리를 버킷에서 받지 못함: %s", key)
        return None
    _keep(path, data)
    return data


def _keep(path: Path, data: bytes) -> None:
    """받은 소리를 디스크에 둔다. 못 두어도 이번 응답은 나가고, 다음 요청이 버킷에서 다시 받는다.

    다른 이름으로 다 쓴 뒤 바꿔 넣는다. 같은 파일을 동시에 받은 다른 스레드나 작업자가 반쯤 쓴
    파일을 읽지 않게 하려는 것이다. 이름에 지문이 들어 있어 누가 쓰든 내용은 같다.
    """
    global _disk_failed
    part = path.with_name(f"{path.name}.{os.getpid()}-{threading.get_ident()}")
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        part.write_bytes(data)
        os.replace(part, path)
    except OSError:
        with contextlib.suppress(OSError):
            part.unlink()
        # Windows 는 다른 스레드가 읽고 있는 파일 위로 바꿔 넣지 못한다. 이미 누가 둔 파일이라
        # 괜찮다. 운영(Linux)은 읽는 중에도 바꿔 넣을 수 있어 이 까닭으로는 여기 오지 않는다.
        if path.is_file() or _disk_failed:
            return
        _disk_failed = True
        logger.exception("개념 소리를 디스크에 두지 못함(이 작업자는 다시 기록하지 않음): %s", path)
