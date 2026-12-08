"""(임시) Railway 앞단이 접속 IP 머리를 어떻게 다루는지 재는 주소 /api/app/ip-probe/.

재고 나면 지운다. 지울 것: 이 파일, tests_ip_probe.py, tests_ip_probe_dynamic.py,
그리고 urls.py 의 import 한 줄·주석 한 줄·path 한 줄.

왜 필요한가: Android 앱은 Next 를 거치지 않고 이 백엔드를 직접 부른다. 지금 그런
요청은 접속 IP 를 보지 않고 전원을 한 통으로 센다(apps.accounts.throttles 의
client_ident). Railway 앞단이 붙이는 X-Real-IP 를 믿을 수 있는지 문서로 확인하지
못해서다. 사용자가 그 머리를 지어 보냈을 때 앞단이 덮어쓰는지, 뒤에 덧붙이는지,
그대로 두는지에 따라 믿을 자리가 달라진다. 문서에 없으니 운영에서 재 본다.

재는 법: 부르는 쪽이 claim 에 IP 하나를 적어 보낸다. 이 주소는 머리마다 값이 몇
개인지, claim 이 오른쪽에서 몇 번째에 있는지, 각 값이 IPv4·IPv6·그 밖 중 무엇인지를
운영 로그에 남기고 204 를 준다. 부른 쪽에는 아무것도 알려 주지 않는다.

로그에 적는 것은 숫자, 예/아니오, 정해진 글자(4, 6, x, -)와 해시 앞자리뿐이다. IP 와
claim 은 적지 않는다(처리방침이 IP 를 저장하지 않는다고 적는다). 받은 글자를 그대로
적지 않으므로 줄바꿈을 넣어 가짜 로그 줄을 만들 수도 없다.

이 로그로 어느 머리를 믿을지 정하므로 남이 줄을 섞지 못하게 둘을 둔다.
- 잰 사람만 자기 줄을 알아본다. 부를 때 nonce 에 아무 글자나 길게 실으면 로그에는
  그 해시의 앞 8자(tag)가 찍힌다. 남은 로그를 못 보니 내 tag 를 알 수 없고, 같은
  tag 가 나오는 nonce 를 맞힐 수도 없다. tag 는 nonce 를 UTF-8 로 sha256 한 16진수의
  앞 8자다. nonce 는 영문과 숫자만 쓴다(+ 나 % 는 주소에서 풀리며 글자가 바뀐다).
  부를 때마다 다른 nonce 를 써야 줄을 가릴 수 있고, 자기 IP 처럼 짐작할 수 있는 값은
  쓰지 않는다. tag=- 인 줄은 남의 것일 수 있으니 버린다.
- 작업자 하나가 남기는 줄 수에 상한이 있다(_LOG_LIMIT). 로그인 없이 열린 주소라
  없으면 누구나 운영 로그를 채울 수 있다. 상한을 넘은 요청도 같은 204 를 받는다.

WARNING 으로 적는 이유: 이 로거에는 따로 정한 처리기가 없어 WARNING 이상만 표준
오류(Railway 로그)로 나간다. INFO 로 낮추면 운영 로그에 안 보인다.
"""

from __future__ import annotations

import hashlib
import ipaddress
import logging

from rest_framework import status
from rest_framework.permissions import AllowAny
from rest_framework.request import Request
from rest_framework.response import Response
from rest_framework.views import APIView

logger = logging.getLogger(__name__)

# 작업자(프로세스) 하나가 남기는 줄 수의 상한. 재는 데는 열 줄 남짓이면 된다.
_LOG_LIMIT = 100
_lines_left = _LOG_LIMIT

# 로그 한 줄에 적는 값 종류의 최대 개수. 믿을 자리는 오른쪽(앞단이 붙이는 쪽)이라 끝에서 센다.
_KINDS_SHOWN = 8


def _may_log() -> bool:
    """남은 줄이 있으면 하나 쓴다.

    스레드 여럿이 동시에 지나가면 몇 줄 더 나갈 수 있다. 정확한 수가 아니라 끝없이
    늘지 않는 것이 목적이라 잠그지 않는다.
    """
    global _lines_left
    if _lines_left <= 0:
        return False
    _lines_left -= 1
    return True


def _parts(raw: str) -> list[str]:
    """쉼표로 이어진 머리 값을 나눈다. 같은 머리가 두 번 오면 gunicorn 이 쉼표로 잇는다."""
    return [part.strip() for part in raw.split(",") if part.strip()]


def _ip(text: str) -> ipaddress.IPv4Address | ipaddress.IPv6Address | None:
    """IP 로 읽히면 그 주소. IPv4 를 IPv6 꼴로 적은 것(::ffff:1.2.3.4)은 IPv4 로 본다."""
    try:
        ip = ipaddress.ip_address(text)
    except ValueError:
        return None
    if isinstance(ip, ipaddress.IPv6Address) and ip.ipv4_mapped is not None:
        return ip.ipv4_mapped
    return ip


def _kind(text: str) -> str:
    ip = _ip(text)
    if ip is None:
        return "x"
    return "4" if ip.version == 4 else "6"


def _describe(raw: str, claim: ipaddress.IPv4Address | ipaddress.IPv6Address | None):
    """머리 하나를 (값의 수, claim 이 오른쪽에서 몇 번째인지, 끝쪽 값들의 종류)로 줄인다.

    위치는 맨 오른쪽이 0 이고 없으면 -1 이다. 글자가 아니라 주소로 견준다. 대소문자나
    줄여 쓴 꼴이 달라도 같은 주소면 같다고 본다.
    """
    parts = _parts(raw)
    position = -1
    if claim is not None:
        for index, part in enumerate(reversed(parts)):
            if _ip(part) == claim:
                position = index
                break
    kinds = "".join(_kind(part) for part in parts[-_KINDS_SHOWN:]) or "-"
    return len(parts), position, kinds


def _tag(nonce: str) -> str:
    """nonce 의 해시 앞 8자. nonce 가 없으면 "-"."""
    if not nonce:
        return "-"
    return hashlib.sha256(nonce.encode("utf-8", "replace")).hexdigest()[:8]


class IpProbeView(APIView):
    authentication_classes: list = []
    permission_classes = [AllowAny]

    def get(self, request: Request) -> Response:
        if _may_log():
            claim = _ip(request.query_params.get("claim", "").strip())
            remote = request.META.get("REMOTE_ADDR", "")
            logger.warning(
                "ip-probe tag=%s real_ip parts=%d pos=%d kinds=%s"
                " xff parts=%d pos=%d kinds=%s remote kind=%s match=%s",
                _tag(request.query_params.get("nonce", "")),
                *_describe(request.META.get("HTTP_X_REAL_IP", ""), claim),
                *_describe(request.META.get("HTTP_X_FORWARDED_FOR", ""), claim),
                _kind(remote),
                claim is not None and _ip(remote) == claim,
            )
        return Response(status=status.HTTP_204_NO_CONTENT)
