"""요청 본문 파서. 받을 수 없는 본문을 처리되지 않은 500 대신 400 으로 돌려보낸다.

500 은 보낼 때마다 Sentry 에 한 건씩 쌓인다. 로그인 없이 부르는 곳에서 나면 누구나 Sentry 의
월 한도를 채울 수 있다.
"""

import json

from rest_framework.exceptions import ParseError
from rest_framework.parsers import FormParser, JSONParser, MultiPartParser


def _reject_lone_surrogates(values: object) -> None:
    """읽은 값 `values` 에 짝 없는 대리 문자가 들어 있으면 400 으로 돌려보낸다. 값은 바꾸지 않는다.

    대리 문자는 "\\ud800" 처럼 혼자서는 글자가 안 되는 반쪽이다. JSON 에 이렇게 적어 보낼 수 있다.
    이 글자는 UTF-8 로 못 바꿔서, 받은 값을 해시하거나(서명 토큰 확인, 이메일별 시도 제한) DB 에
    넣는 곳마다 UnicodeEncodeError 로 터졌다. 글자 칸은 DRF 가 400 으로 막지만, 토큰처럼 뷰가 바로
    꺼내 쓰는 값은 그 검사를 거치지 않는다. 여기서 한 번에 막는다. 짝이 맞는 것(이모지 따위)은 한
    글자로 읽혀 걸리지 않는다.
    """
    try:
        # ensure_ascii=False 라 글자를 그대로 둔 채 키와 값을 모두 훑는다. 반쪽이 있으면 encode 에서 걸린다.
        json.dumps(values, ensure_ascii=False).encode("utf-8")
    except UnicodeEncodeError:
        raise ParseError("Parse error - lone surrogate in body") from None
    except RecursionError:
        # 읽을 때는 지났는데 다시 쓰다 깊이 한도에 닿은 경우. 거의 없지만 500 이 되지 않게 한다.
        raise ParseError("Parse error - nested too deeply") from None


class SafeJSONParser(JSONParser):
    def parse(self, stream, media_type=None, parser_context=None):
        try:
            data = super().parse(stream, media_type, parser_context)
        except RecursionError:
            # 파이썬 json 은 괄호를 너무 깊게 겹친 본문에서 RecursionError 를 낸다(운영의 Linux 는
            # 약 1만 겹). DRF 는 ValueError 만 400 으로 바꿔서 이 오류는 500 이 됐다.
            raise ParseError("JSON parse error - nested too deeply") from None
        _reject_lone_surrogates(data)
        return data


class SafeFormParser(FormParser):
    """폼 본문도 Content-Type 에 charset=unicode_escape 처럼 적어 보내면 대리 문자가 들어온다.

    그런 요청은 앞의 charset 미들웨어(config/charset.py)가 utf-8 이 아니라서 먼저 막는다. 여기와
    아래 multipart 는 그 미들웨어가 빠지거나 다른 charset 을 받게 바뀌어도 버티도록 겹쳐 둔 것이다.
    """

    def parse(self, stream, media_type=None, parser_context=None):
        data = super().parse(stream, media_type, parser_context)
        # QueryDict 를 그대로 dumps 하면 칸마다 마지막 값만 본다.
        _reject_lone_surrogates(list(data.lists()))
        return data


class SafeMultiPartParser(MultiPartParser):
    """파일 올리기 형식도 폼과 같다. 칸 이름·값과 올린 파일 이름을 본다."""

    def parse(self, stream, media_type=None, parser_context=None):
        result = super().parse(stream, media_type, parser_context)
        files = [(name, [f.name for f in got]) for name, got in result.files.lists()]
        _reject_lone_surrogates([list(result.data.lists()), files])
        return result
