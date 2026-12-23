"""요청의 charset 은 utf-8 만 받는다. 다른 charset 이면 400 으로 돌려보낸다.

Django 는 Content-Type 에 적힌 charset 으로 주소 뒤의 값(쿼리 문자열)과 폼·multipart 칸 값을 글자로
푼다(HttpRequest.encoding). 파이썬이 아는 코덱이면 무엇이든 따른다. charset=unicode_escape 로 적으면
"\\ud800" 여섯 글자가 짝 없는 대리 문자(반쪽 문자) 하나로 풀린다. 이 글자는 UTF-8 로 못 바꿔서, DB 에
묻거나 해시하는 곳에서 UnicodeEncodeError 로 500 이 났다. 단어 목록의 ?shuffle= 과 Admin 로그인이
그랬다. utf-8 로 풀면 깨진 바이트는 대체 문자가 되고 반쪽 문자는 생기지 않는다.

본문은 config/parsers.py 가 따로 막는다. JSON 은 charset 과 상관없이 "\\ud800" 이스케이프로 반쪽 문자를
보낼 수 있어서다. 그쪽은 DRF 를 거치는 요청만 보고, 쿼리 문자열과 Admin 은 보지 못한다.

앱(OkHttp)은 JSON 에 charset=utf-8 을 붙이고, 웹(Next 중계)과 브라우저의 Admin 폼은 charset 을 적지
않는다(12-23 확인). charset 을 적지 않으면 Django 는 utf-8 로 푼다.

Content-Type 을 아예 읽을 수 없는 요청은 미들웨어까지 오지 못하고 Django 가 요청 객체를 만들다 터진다.
그것은 Django 앞의 WSGI 감싸개(reject_unreadable_content_type, config/wsgi.py)가 막는다.
"""

from __future__ import annotations

import codecs
from collections.abc import Callable, Iterable

from django.http import HttpRequest, HttpResponse, JsonResponse
from django.utils.http import parse_header_parameters

_UNREADABLE = b'{"detail": "Malformed Content-Type header"}'


def utf8_only_middleware(
    get_response: Callable[[HttpRequest], HttpResponse],
) -> Callable[[HttpRequest], HttpResponse]:
    def middleware(request: HttpRequest) -> HttpResponse:
        # Django 는 모르는 코덱 이름이면 charset 을 버리고 utf-8 로 푼다. 그때 encoding 은 None 이다.
        if request.encoding and codecs.lookup(request.encoding).name != "utf-8":
            # DRF 의 400 과 같은 모양이다. 앱은 detail 만 읽는다.
            return JsonResponse(
                {"detail": "Unsupported charset - only utf-8 is accepted"}, status=400
            )
        return get_response(request)

    return middleware


def reject_unreadable_content_type(app: Callable) -> Callable:
    """WSGI 감싸개. Django 가 읽다 터지는 Content-Type 이면 400 을 주고 Django 를 부르지 않는다.

    charset*= 같은 RFC 2231 꼴(값을 인코딩 이름과 함께 %XX 로 적는 꼴. 칸 이름은 상관없다)이면 Django 가 요청 객체를 만드는
    단계(WSGIRequest)에서 예외가 난다. 모르는 인코딩 이름이면 ValueError, 풀린 charset 이름에 반쪽
    문자가 들어 있으면 codecs.lookup 의 UnicodeEncodeError 다. 미들웨어보다 앞이라
    utf8_only_middleware 는 못 막고, /healthz 를 포함해 어느 주소든 로그인 없이 500 이 났다.

    Django 와 같은 순서로 같은 함수를 불러 본다. Django 가 잡는 LookupError(모르는 charset 이름)는
    그대로 넘기고, 잡지 않는 ValueError(UnicodeError 도 여기 든다)만 막는다.
    """

    def guarded(environ: dict, start_response: Callable) -> Iterable[bytes]:
        try:
            _, params = parse_header_parameters(environ.get("CONTENT_TYPE", ""))
            if "charset" in params:
                codecs.lookup(params["charset"])
        except LookupError:
            pass
        except ValueError:
            # SecurityMiddleware 앞이라 nosniff 를 직접 붙인다.
            start_response(
                "400 Bad Request",
                [
                    ("Content-Type", "application/json"),
                    ("Content-Length", str(len(_UNREADABLE))),
                    ("X-Content-Type-Options", "nosniff"),
                ],
            )
            return [_UNREADABLE]
        return app(environ, start_response)

    return guarded
