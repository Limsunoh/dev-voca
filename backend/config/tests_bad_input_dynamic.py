"""받을 수 없는 본문이 어느 경로에서도 500 이 되지 않는지(config/parsers.py).

tests_bad_input 과 따로 쓴 시험이다. 경로를 모두 돌고, 반쪽 문자(짝 없는 대리 문자)를 값·키·중첩·배열·
맨 위 값에 숨기고, charset 을 바꿔 보낸다. 정상 본문이 400 으로 잘못 막히지 않는지도 본다.

본문은 client.generic 에 바이트로 넘긴다. client.post 는 charset 이 적힌 본문을 그 charset 으로 한 번 더
바꿔 서버에 반쪽 문자가 닿지 않는다.
"""

import json
from unittest import mock

from apps.accounts.models import LoginToken
from apps.accounts.tests import PASSWORD
from apps.accounts.throttles import email_ident
from django.contrib.auth import get_user_model
from django.core.cache import cache
from django.test import SimpleTestCase, TestCase
from rest_framework.exceptions import ParseError

from config.parsers import _reject_lone_surrogates
from config.tests_bad_input import WITHOUT_CHARSET_CHECK

User = get_user_model()

# 로그인 없이 부르고 본문을 읽는 곳. 한 판 시작(rounds/)은 본문을 읽지 않아 뺐다.
ANON_URLS = [
    "/api/learning/rounds/answer/",
    "/api/learning/rounds/finish/",
    "/api/vocab/words/grade/",
    "/api/vocab/sentences/grade/",
    "/api/vocab/talk/grade/",
    "/api/accounts/google/",
    "/api/accounts/signup/",
    "/api/accounts/login/",
    "/api/accounts/email-change/confirm/",
]
# 로그인해야 부르는 곳.
AUTH_ROUTES = [
    ("POST", "/api/learning/daily/"),
    ("POST", "/api/learning/daily/answer/"),
    ("POST", "/api/learning/review/answer/"),
    ("PATCH", "/api/accounts/me/"),
    ("POST", "/api/accounts/password/"),
    ("POST", "/api/accounts/email-change/"),
]

JSON = "application/json"
# 10만 겹. 운영 Linux 3.13 은 약 1만 겹, 이 PC 3.11 은 약 1천 겹에서 깊이 한도에 닿는다.
N = 100_000
DEEP_BODIES = {
    "배열": "[" * N + "]" * N,
    "객체": '{"a":' * N + "1" + "}" * N,
    "토큰 값 안": '{"token": ' + "[" * N + "]" * N + "}",
}
# JSON 의 "\\ud800" 은 짝 없는 대리 문자 하나로 읽힌다.
SURROGATE_BODIES = {
    "값": b'{"token": "\\udc00x", "email": "\\ud800@x.com", "password": "p"}',
    "키": b'{"\\udfff": 1}',
    "중첩 객체 안": b'{"token": "t", "a": {"b": {"c": "\\ud800"}}}',
    "배열 안": b'{"token": "t", "a": [1, [2, "\\ud800"]]}',
    "중첩 키": b'{"a": [{"\\ud800": 1}]}',
    "맨 위 문자열": b'"\\ud800"',
    "맨 위 배열": b'["\\ud800"]',
    # 짝이 맞는 두 반쪽을 거꾸로 적으면 둘 다 짝이 없다.
    "거꾸로 된 쌍": b'{"token": "\\ude00\\ud83d"}',
    # 이스케이프가 아니라 대리 문자를 UTF-8 꼴 바이트로 직접 넣은 것.
    "날 바이트": b'{"token": "\xed\xa0\x80"}',
}
FORM = "application/x-www-form-urlencoded"
CHARSET_BODIES = {
    "폼 unicode_escape 키": (f"{FORM}; charset=unicode_escape", b"%5Cud800=1"),
    "폼 unicode_escape 날 값": (f"{FORM}; charset=unicode_escape", b"token=\\ud800"),
    "폼 raw_unicode_escape": (f"{FORM}; charset=raw_unicode_escape", b"token=%5Cud800"),
    "폼 utf-7": (f"{FORM}; charset=utf-7", b"token=%2B2AA-&email=%2B2AA-%40x.com"),
    "JSON unicode_escape": (f"{JSON}; charset=unicode_escape", b'{"token": "\\ud800"}'),
    "JSON utf-7": (f"{JSON}; charset=utf-7", b'{"token": "+2AA-"}'),
}


def multipart(disposition: str, value: str, charset: str) -> tuple[str, bytes]:
    body = f"--B\r\nContent-Disposition: form-data; {disposition}\r\n\r\n{value}\r\n--B--\r\n"
    return f"multipart/form-data; boundary=B; charset={charset}", body.encode("latin-1")


MULTIPART_BODIES = {
    "unicode_escape 값": multipart('name="token"', "\\ud800", "unicode_escape"),
    "unicode_escape 칸 이름": multipart('name="\\ud800"', "x", "unicode_escape"),
    "utf-7 값": multipart('name="token"', "+2AA-", "utf-7"),
}
# 글자 코덱이 아닌 charset. charset 미들웨어(config/charset.py)가 "Unsupported charset" 으로 막는다.
NON_TEXT_CHARSETS = {
    "폼 base64": (f"{FORM}; charset=base64", b"dG9rZW49eA=="),
    "폼 rot13": (f"{FORM}; charset=rot13", b"token=x"),
    "JSON base64": (f"{JSON}; charset=base64", b"eyJ0b2tlbiI6ICJ4In0="),
    "multipart base64": multipart('name="token"', "x", "base64"),
}


class BadBodyCase(TestCase):
    """경로마다 본문을 보내 상태와 detail 을 모은다. 500 이면 시험 클라이언트가 예외를 낸다."""

    @classmethod
    def setUpTestData(cls):
        cls.user = User.objects.create_user(email="dyn@example.com", password=PASSWORD)
        cls.token = LoginToken.objects.create(user=cls.user)

    def send(self, method: str, url: str, body: bytes | str, content_type: str, auth: bool = False):
        # 시도 제한에 걸리면 본문을 읽기 전에 429 로 끝나 시험이 아무것도 보지 못한다.
        cache.clear()
        extra = {"HTTP_AUTHORIZATION": f"Token {self.token.key}"} if auth else {}
        return self.client.generic(method, url, body, content_type=content_type, **extra)

    def every_route(self, body, content_type):
        for url in ANON_URLS:
            yield url, self.send("POST", url, body, content_type)
        for method, url in AUTH_ROUTES:
            yield url, self.send(method, url, body, content_type, auth=True)

    def assert_parse_error(self, res, needle: str):
        self.assertEqual(res.status_code, 400)
        self.assertEqual(set(res.json()), {"detail"})
        self.assertIn(needle, res.json()["detail"])


class DeepBodyEveryRouteTest(BadBodyCase):
    def test_deep_json_is_400_on_every_route(self):
        """배열·객체·값 안 어디를 깊게 겹쳐도 모든 경로가 400 이다."""
        for name, body in DEEP_BODIES.items():
            for url, res in self.every_route(body, JSON):
                with self.subTest(body=name, url=url):
                    self.assert_parse_error(res, "nested too deeply")

    def test_moderate_nesting_still_reaches_the_view(self):
        """50 겹 정도는 정상 JSON 이다. 파서가 막지 않고 뷰의 검사로 간다."""
        body = '{"email": "dyn@example.com", "password": "x", "extra": ' + "[" * 50 + "]" * 50 + "}"
        res = self.send("POST", "/api/accounts/login/", body, JSON)
        self.assertEqual(res.status_code, 400)
        self.assertNotIn("detail", res.json())

    def test_every_depth_up_to_the_limit_is_never_500(self):
        """깊이 한도 바로 앞뒤를 한 겹씩 다 보낸다. 읽기는 지났는데 그 뒤(반쪽 검사의 dumps, 직렬화)에서
        깊이 한도에 닿는 겹 수가 있으면 거기서 500 이 난다. 어느 겹에서든 400 이고 둘 중 하나여야 한다.

        한도는 실제로 보내 찾는다. json 이 끊는 깊이는 sys.getrecursionlimit() 와 다르고(Python 3.13
        은 그 값이 1천인데 약 1만 겹에서 끊는다) 버전과 OS 마다 다르다.
        """

        def grade(depth: int):
            body = '{"token": ' + "[" * depth + "]" * depth + "}"
            res = self.send("POST", "/api/vocab/words/grade/", body, JSON)
            self.assertEqual(res.status_code, 400, f"{depth}겹")
            return res.json().get("detail", "")

        def rejected(depth: int) -> bool:
            return "nested too deeply" in grade(depth)

        # 두 배씩 늘려 처음 막히는 깊이를 넘긴 뒤, 그 사이를 반씩 좁힌다.
        low, high = 100, 200
        while not rejected(high):
            low, high = high, high * 2
            self.assertLess(high, 1_000_000, "100만 겹까지 막지 않았다")
        while high - low > 1:
            mid = (low + high) // 2
            low, high = (low, mid) if rejected(mid) else (mid, high)

        for depth in range(high - 50, high + 50):
            with self.subTest(depth=depth):
                detail = grade(depth)
                if "nested too deeply" not in detail:
                    self.assertNotIn("parse error", detail.lower())


class RejectHelperTest(SimpleTestCase):
    """_reject_lone_surrogates 를 바로 부른다. 다시 쓰다 깊이 한도에 닿는 갈래는 HTTP 로는 거의 안 닿는다."""

    @staticmethod
    def nested(depth: int) -> list:
        # 재귀 없이 만든다. 리터럴로 쓰면 만드는 쪽이 먼저 깊이 한도에 닿는다.
        value: list = []
        for _ in range(depth):
            value = [value]
        return value

    def test_too_deep_to_write_back_is_parse_error(self):
        with self.assertRaises(ParseError) as ctx:
            _reject_lone_surrogates(self.nested(100_000))
        self.assertIn("nested too deeply", str(ctx.exception.detail))

    def test_ordinary_values_pass_and_are_not_changed(self):
        value = {"a": ["\U0001f600", "한글", 1, None, 1.5], "b": {"c": True}}
        snapshot = json.dumps(value)
        self.assertIsNone(_reject_lone_surrogates(value))
        self.assertEqual(json.dumps(value), snapshot)

    def test_lone_surrogate_in_key_or_value_is_parse_error(self):
        for value in ({"\ud800": 1}, ["x", ["\udfff"]], "\ud83d"):
            with self.subTest(value=ascii(value)):
                with self.assertRaises(ParseError) as ctx:
                    _reject_lone_surrogates(value)
                self.assertIn("lone surrogate", str(ctx.exception.detail))


class LoneSurrogateEveryRouteTest(BadBodyCase):
    def test_json_surrogates_anywhere_are_400(self):
        for name, body in SURROGATE_BODIES.items():
            for url, res in self.every_route(body, JSON):
                with self.subTest(body=name, url=url):
                    self.assertEqual(res.status_code, 400)
                    self.assertEqual(set(res.json()), {"detail"})
                    # 날 바이트는 UTF-8 해독에서 먼저 걸려 문구가 다르다. 어느 쪽이든 파서가 막은 것이다.
                    self.assertRegex(res.json()["detail"], "lone surrogate|JSON parse error")

    def test_charset_tricks_are_400(self):
        """charset 미들웨어(config/charset.py)가 먼저 막는다."""
        for name, (content_type, body) in {**CHARSET_BODIES, **MULTIPART_BODIES}.items():
            for url, res in self.every_route(body, content_type):
                with self.subTest(body=name, url=url):
                    self.assert_parse_error(res, "Unsupported charset")

    # 시험 클라이언트는 첫 요청 때 미들웨어를 읽어 둔다. 요청을 보낸 뒤 설정을 바꾸면 반영되지 않아
    # 검사를 끈 경우는 메서드를 따로 둔다.
    @WITHOUT_CHARSET_CHECK
    def test_parsers_alone_still_catch_charset_tricks(self):
        """charset 미들웨어를 꺼도 파서가 반쪽 문자를 막는다."""
        for name, (content_type, body) in {**CHARSET_BODIES, **MULTIPART_BODIES}.items():
            for url, res in self.every_route(body, content_type):
                with self.subTest(body=name, url=url):
                    self.assert_parse_error(res, "lone surrogate")

    def test_non_text_charsets_stay_400(self):
        for name, (content_type, body) in NON_TEXT_CHARSETS.items():
            for url, res in self.every_route(body, content_type):
                with self.subTest(body=name, url=url):
                    self.assert_parse_error(res, "Unsupported charset")

    @WITHOUT_CHARSET_CHECK
    def test_parsers_alone_still_reject_non_text_charsets(self):
        """charset 미들웨어가 빠져도 새 파서가 DRF 의 Unsupported charset 길을 깨지 않았다."""
        for name, (content_type, body) in NON_TEXT_CHARSETS.items():
            for url, res in self.every_route(body, content_type):
                with self.subTest(body=name, url=url):
                    self.assert_parse_error(res, "Unsupported charset")

    def test_rejected_body_changes_nothing(self):
        """막힌 본문은 뷰에 닿지 않는다. 이름이 바뀌지 않는다."""
        before = User.objects.get(pk=self.user.pk).display_name
        res = self.send(
            "PATCH", "/api/accounts/me/", b'{"display_name": "a\\ud800"}', JSON, auth=True
        )
        self.assert_parse_error(res, "lone surrogate")
        self.assertEqual(User.objects.get(pk=self.user.pk).display_name, before)

    def test_photo_route_with_its_own_parsers_does_not_500(self):
        """사진 올리기는 parser_classes 를 따로 지정해 새 파서를 타지 않는다. 그래도 500 은 아니다."""
        for name, (content_type, body) in MULTIPART_BODIES.items():
            with self.subTest(body=name):
                res = self.send("POST", "/api/accounts/photo/", body, content_type, auth=True)
                self.assertEqual(res.status_code, 400)


class ParseErrorShapeTest(BadBodyCase):
    def test_same_shape_as_broken_json(self):
        """새 400 은 DRF 가 원래 내던 깨진 JSON 의 400 과 모양이 같다. 앱은 detail 만 읽는다."""
        broken = self.send("POST", "/api/accounts/login/", '{"email":', JSON)
        deep = self.send("POST", "/api/accounts/login/", DEEP_BODIES["배열"], JSON)
        lone = self.send("POST", "/api/accounts/login/", SURROGATE_BODIES["값"], JSON)
        for res in (deep, lone):
            self.assertEqual(res.status_code, broken.status_code)
            self.assertEqual(res["Content-Type"], broken["Content-Type"])
            self.assertEqual(set(res.json()), set(broken.json()))


class OrdinaryBodyTest(BadBodyCase):
    NORMAL_BODIES = {
        "이모지": '{"token": "\U0001f600", "email": "\U0001f600@x.com", "heard": "\U0001f600"}'.encode(),
        "한글": '{"token": "한글", "email": "가@x.com", "heard": "안녕"}'.encode(),
        "이스케이프한 짝": b'{"token": "\\ud83d\\ude00", "heard": "\\ud83d\\ude00"}',
        "큰 숫자": b'{"token": "x", "choice_id": 100000000000000000000000000000, "picked": 1e400}',
        "빈 본문": b"",
        "빈 객체": b"{}",
    }

    def test_normal_bodies_are_not_parse_errors(self):
        """정상 본문은 파서를 지나 뷰가 판단한다. 파서의 400 문구가 나오면 잘못 막은 것이다."""
        for name, body in self.NORMAL_BODIES.items():
            for url, res in self.every_route(body, JSON):
                with self.subTest(body=name, url=url):
                    self.assertLess(res.status_code, 500)
                    text = json.dumps(res.json())
                    self.assertNotIn("surrogate", text)
                    self.assertNotIn("parse error", text.lower())

    def test_login_with_emoji_and_escaped_pair_succeeds(self):
        """반쪽 검사가 본문 전체를 훑어도 짝 맞는 글자가 섞인 로그인은 그대로 된다."""
        body = '{"email": "dyn@example.com", "password": "%s", "memo": "\\ud83d\\ude00 \U0001f600 한글"}'
        res = self.send("POST", "/api/accounts/login/", body % PASSWORD, JSON)
        self.assertEqual(res.status_code, 200)
        self.assertIn("token", res.json())

    def test_korean_display_name_via_form_body(self):
        """폼 본문(utf-8)의 한글도 그대로 저장된다."""
        res = self.send(
            "PATCH",
            "/api/accounts/me/",
            "display_name=%EC%83%88%EC%9D%B4%EB%A6%84",
            FORM,
            auth=True,
        )
        self.assertEqual(res.status_code, 200)
        self.assertEqual(User.objects.get(pk=self.user.pk).display_name, "새이름")

    def test_two_megabyte_body_reaches_the_view(self):
        """2MB 정상 본문도 파서를 지나 뷰가 토큰을 보고 거절한다.

        Django 의 DATA_UPLOAD_MAX_MEMORY_SIZE(기본 2.5MB)를 넘기면 파서에 닿기 전에 막히므로 그 아래로 잡는다.
        """
        body = json.dumps(
            {"token": "x", "pad": [{"k": "한글 \U0001f600", "n": 1}] * 50_000}
        ).encode()
        self.assertGreater(len(body), 2_000_000)
        self.assertLess(len(body), 2_621_440)
        res = self.send("POST", "/api/vocab/words/grade/", body, JSON)
        self.assertEqual(res.status_code, 400)
        self.assertNotIn("parse error", res.json()["detail"].lower())


class SafeParsersAreWiredTest(BadBodyCase):
    def test_lone_surrogate_check_is_what_answers(self):
        """검사를 끄면 같은 본문이 서버 오류가 된다. 위 시험들이 이 검사를 보고 있다는 증거다."""
        body = b'{"token": "\\ud800:x", "choice_id": 1}'
        with mock.patch("config.parsers._reject_lone_surrogates"):
            with self.assertRaises(UnicodeEncodeError):
                self.send("POST", "/api/vocab/words/grade/", body, JSON)
        self.assert_parse_error(
            self.send("POST", "/api/vocab/words/grade/", body, JSON), "lone surrogate"
        )


class EmailIdentKeyTest(TestCase):
    """email_ident 가 바이트를 surrogatepass 로 만든다. 반쪽 문자를 다른 글자로 뭉개면 안 된다."""

    def test_folding_still_matches(self):
        """앞뒤 공백·대소문자·전각 글자는 여전히 같은 키다."""
        self.assertEqual(email_ident(" Ａ@B.com "), email_ident("a@b.com"))

    def test_surrogate_is_not_collapsed_into_a_replacement(self):
        """replace·ignore 로 바꿨다면 반쪽이 '?'·U+FFFD·빈칸과 같은 통에 들어가 남의 횟수를 채운다."""
        lone = email_ident("\ud800@x.com")
        for other in ("?@x.com", "\ufffd@x.com", "@x.com"):
            with self.subTest(other=other):
                self.assertNotEqual(lone, email_ident(other))
