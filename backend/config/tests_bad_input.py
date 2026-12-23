"""받을 수 없는 요청이 500 대신 400 이 되는지.

본문은 config/parsers.py, charset 은 config/charset.py, Admin 로그인의 이메일별 시도 제한은
accounts.throttles.email_ident 가 막는다.
"""

import io
from wsgiref.util import setup_testing_defaults

from apps.accounts.tests import PASSWORD
from apps.accounts.throttles import email_ident
from django.conf import settings
from django.core.cache import cache
from django.core.handlers.wsgi import WSGIRequest
from django.test import SimpleTestCase, TestCase, override_settings
from django.utils.crypto import salted_hmac

from config.charset import reject_unreadable_content_type

LOGIN_URL = "/api/accounts/login/"
SIGNUP_URL = "/api/accounts/signup/"
GOOGLE_URL = "/api/accounts/google/"
# 로그인 없이 부르고 본문을 가장 많이 받는 곳. 서명 토큰을 바로 꺼내 쓴다.
ROUND_ANSWER_URL = "/api/learning/rounds/answer/"
WORD_GRADE_URL = "/api/vocab/words/grade/"
WORDS_URL = "/api/vocab/words/"
ADMIN_LOGIN_URL = "/admin/login/"
# charset 미들웨어를 끈다. 그 뒤의 파서가 혼자서도 막는지 볼 때 쓴다.
WITHOUT_CHARSET_CHECK = override_settings(
    MIDDLEWARE=[m for m in settings.MIDDLEWARE if m != "config.charset.utf8_only_middleware"]
)

# 괄호 10만 겹(200KB). 운영의 Linux 파이썬 3.13 은 약 1만 겹까지 받으므로 넉넉히 넘긴다.
DEEP = "[" * 100_000 + "]" * 100_000
# JSON 안의 \ud800 은 짝 없는 대리 문자 하나로 읽힌다.
SURROGATE_LOGIN = '{"email": "\\ud800@example.com", "password": "%s"}' % PASSWORD
SURROGATE_TOKEN = '{"token": "\\ud800:x", "choice_id": 1}'


class DeepJSONTest(TestCase):
    def setUp(self):
        cache.clear()

    def post(self, url: str, body: str):
        return self.client.post(url, body, content_type="application/json")

    def test_deep_body_is_400(self):
        for url in (ROUND_ANSWER_URL, LOGIN_URL, SIGNUP_URL):
            with self.subTest(url=url):
                res = self.post(url, DEEP)
                self.assertEqual(res.status_code, 400)
                self.assertIn("nested too deeply", res.json()["detail"])

    def test_deep_value_inside_an_object_is_400(self):
        res = self.post(LOGIN_URL, '{"email": ' + DEEP + ', "password": "x"}')
        self.assertEqual(res.status_code, 400)
        self.assertIn("nested too deeply", res.json()["detail"])

    def test_ordinary_body_still_reaches_the_view(self):
        body = '{"email": "nobody@example.com", "password": "%s"}' % PASSWORD
        res = self.post(LOGIN_URL, body)
        self.assertNotIn("parse error", str(res.json()).lower())
        self.assertIn(res.status_code, (400, 401))


class LoneSurrogateTest(TestCase):
    def setUp(self):
        cache.clear()

    def post(self, url: str, body: str, content_type: str = "application/json"):
        return self.client.post(url, body, content_type=content_type)

    def test_json_bodies_answer_400(self):
        cases = [
            (LOGIN_URL, SURROGATE_LOGIN),
            (SIGNUP_URL, SURROGATE_LOGIN),
            (ROUND_ANSWER_URL, SURROGATE_TOKEN),
            (WORD_GRADE_URL, SURROGATE_TOKEN),
            (GOOGLE_URL, '{"credential": "\\ud800"}'),
            # 키에 들어 있어도 같다.
            (ROUND_ANSWER_URL, '{"\\ud800": 1}'),
        ]
        for url, body in cases:
            with self.subTest(url=url, body=body):
                res = self.post(url, body)
                self.assertEqual(res.status_code, 400)
                self.assertIn("lone surrogate", res.json()["detail"])

    @WITHOUT_CHARSET_CHECK
    def test_form_body_with_escaping_charset_answers_400(self):
        """charset=unicode_escape 로 적으면 폼 본문의 \\ud800 도 반쪽 문자가 된다.

        charset 미들웨어가 먼저 막으므로, 그것을 끄고 파서만 본다.
        둘째는 같은 칸을 두 번 보내 앞 값에만 넣은 것이다. 칸마다 마지막 값만 보면 지나간다.
        """
        for body in ("token=%5Cud800%3Ax&choice_id=1", "token=%5Cud800&token=x&choice_id=1"):
            with self.subTest(body=body):
                res = self.post(
                    WORD_GRADE_URL,
                    body,
                    "application/x-www-form-urlencoded; charset=unicode_escape",
                )
                self.assertEqual(res.status_code, 400)
                self.assertIn("lone surrogate", res.json()["detail"])

    @WITHOUT_CHARSET_CHECK
    def test_multipart_body_with_escaping_charset_answers_400(self):
        """파일 올리기 형식도 같다. charset 미들웨어를 끄고 파서만 본다.

        Charset 을 대문자로 적은 것은 시험 클라이언트 때문이다. 소문자면 클라이언트가 본문을
        unicode_escape 로 한 번 더 바꿔 역슬래시가 둘이 되고, 서버에 반쪽 문자가 닿지 않는다.
        서버(Django)는 대소문자를 가리지 않는다.
        """
        body = '--B\r\nContent-Disposition: form-data; name="token"\r\n\r\n\\ud800:x\r\n--B--\r\n'
        res = self.post(
            WORD_GRADE_URL, body, "multipart/form-data; boundary=B; Charset=unicode_escape"
        )
        self.assertEqual(res.status_code, 400)
        self.assertIn("lone surrogate", res.json()["detail"])

    def test_paired_surrogates_are_ordinary_text(self):
        """이모지처럼 짝이 맞는 것은 한 글자다. 막으면 안 된다."""
        res = self.post(ROUND_ANSWER_URL, '{"token": "\\ud83d\\ude00", "choice_id": 1}')
        self.assertNotIn("lone surrogate", str(res.json()))


class CharsetTest(TestCase):
    """utf-8 이 아닌 charset 은 뷰에 닿기 전에 400 이다. 본문이 없는 GET 도 같다."""

    ESCAPING = "text/plain; charset=unicode_escape"

    def setUp(self):
        cache.clear()

    def test_query_string_with_escaping_charset_is_400(self):
        """쿼리 문자열도 charset 으로 풀린다. ?shuffle= 의 반쪽 문자가 DB 에 닿아 500 이 났다."""
        res = self.client.get(f"{WORDS_URL}?shuffle=%5Cud800", CONTENT_TYPE=self.ESCAPING)
        self.assertEqual(res.status_code, 400)
        self.assertEqual(res.json(), {"detail": "Unsupported charset - only utf-8 is accepted"})

    def test_admin_login_with_escaping_charset_is_400(self):
        """Admin 로그인은 DRF 를 거치지 않아 파서가 못 본다. 이메일 칸의 반쪽 문자가 DB 조회에서 터졌다."""
        body = (
            '--B\r\nContent-Disposition: form-data; name="username"\r\n\r\n\\ud800@x.com\r\n'
            '--B\r\nContent-Disposition: form-data; name="password"\r\n\r\npw\r\n--B--\r\n'
        )
        res = self.client.generic(
            "POST",
            ADMIN_LOGIN_URL,
            body.encode("latin-1"),
            content_type="multipart/form-data; boundary=B; charset=unicode_escape",
        )
        self.assertEqual(res.status_code, 400)

    def test_utf8_however_written_and_no_charset_pass(self):
        """utf-8 을 어떻게 적든 지나간다. charset 이 없거나 모르는 이름이면 Django 가 utf-8 로 푼다."""
        for content_type in (
            "",
            "application/json",
            "application/json; charset=utf-8",
            "application/json; charset=UTF-8",
            "text/plain; charset=utf8",
            "text/plain; charset=no-such-codec",
        ):
            with self.subTest(content_type=content_type):
                res = self.client.get(f"{WORDS_URL}?shuffle=a", CONTENT_TYPE=content_type)
                self.assertEqual(res.status_code, 200)

    def test_admin_login_page_still_works(self):
        """브라우저의 Admin 폼은 charset 을 적지 않는다. 틀린 비밀번호면 로그인 화면이 다시 나온다."""
        res = self.client.post(ADMIN_LOGIN_URL, {"username": "nobody@x.com", "password": "pw"})
        self.assertEqual(res.status_code, 200)


class UnreadableContentTypeTest(SimpleTestCase):
    """Content-Type 을 Django 가 읽다 터지면 Django 앞의 WSGI 감싸개가 400 을 준다(config/charset.py).

    시험 클라이언트는 config.wsgi 를 거치지 않아 감싸개 함수를 직접 부른다. config.wsgi 를 이 프로세스에서
    불러오면 DB 쿼리 10초 상한이 시험 프로세스에 걸려, 실제로 감쌌는지는 하위 프로세스에서 본다.
    """

    UNREADABLE = [
        # 모르는 인코딩 이름: parse_header_parameters 의 ValueError
        "text/plain; charset*=nosuch''x",
        # 풀린 charset 이름이 반쪽 문자: codecs.lookup 의 UnicodeEncodeError
        "text/plain; charset*=unicode_escape''%5Cud800",
    ]

    def environ(self, content_type: str) -> dict:
        environ = {
            "PATH_INFO": "/healthz",
            "CONTENT_TYPE": content_type,
            "wsgi.input": io.BytesIO(),
        }
        setup_testing_defaults(environ)
        return environ

    def call(self, content_type: str) -> tuple[list[str], bytes, bool]:
        reached: list[bool] = []
        started: list[str] = []

        def app(environ, start_response):
            reached.append(True)
            start_response("200 OK", [])
            return [b"ok"]

        body = reject_unreadable_content_type(app)(
            self.environ(content_type), lambda status, headers: started.append(status)
        )
        return started, b"".join(body), bool(reached)

    def test_django_itself_cannot_read_these(self):
        """감싸개가 없으면 Django 가 요청 객체를 만들다 터진다. 미들웨어로는 못 막는 자리다."""
        for content_type in self.UNREADABLE:
            with self.subTest(content_type=content_type), self.assertRaises(ValueError):
                WSGIRequest(self.environ(content_type))

    def test_unreadable_content_type_is_400_before_django(self):
        for content_type in self.UNREADABLE:
            with self.subTest(content_type=content_type):
                started, body, reached = self.call(content_type)
                self.assertEqual(started, ["400 Bad Request"])
                self.assertEqual(body, b'{"detail": "Malformed Content-Type header"}')
                self.assertFalse(reached)

    def test_web_server_entry_is_wrapped(self):
        """gunicorn 이 부르는 config.wsgi.application 이 감싸개를 거친다. 감싸기 한 줄이 빠지면 여기서 잡힌다."""
        from config.tests_db_timeout_dynamic import WEB_ENTRY, run_child

        got = run_child(
            """
started = []
body = b"".join(application({"CONTENT_TYPE": "text/plain; charset*=nosuch''x"}, lambda s, h: started.append(s)))
out(status=started[0], body=body.decode())
""",
            WEB_ENTRY,
        )
        self.assertEqual(got["status"], "400 Bad Request")
        self.assertIn("Malformed Content-Type", got["body"])

    def test_readable_content_types_reach_django(self):
        """모르는 charset 이름은 Django 가 버리고 utf-8 로 푼다. 그것까지 막지 않는다."""
        for content_type in (
            "",
            "application/json",
            "application/json; charset=utf-8",
            "text/plain; charset=no-such-codec",
            "text/plain; charset*=utf-8''utf-8",
            "multipart/form-data; boundary=B",
        ):
            with self.subTest(content_type=content_type):
                self.assertEqual(self.call(content_type), (["200 OK"], b"ok", True))


class EmailIdentTest(TestCase):
    """Admin 로그인 폼은 DRF 를 거치지 않아 반쪽 문자가 시도 제한까지 온다."""

    def test_plain_email_key_is_unchanged(self):
        """보통 이메일은 바꾸기 전과 같은 키다. 다르면 배포하는 순간 쌓인 횟수가 0 이 된다."""
        for email, folded in ((" a@b.com ", "A@B.COM"), ("ſam@x.com", "SAM@X.COM")):
            with self.subTest(email=email):
                before = salted_hmac("accounts.throttles.email", folded, algorithm="sha256")
                self.assertEqual(email_ident(email), before.hexdigest())

    def test_lone_surrogate_still_gets_its_own_key(self):
        self.assertEqual(email_ident("\ud800@x.com"), email_ident("\ud800@x.com"))
        self.assertNotEqual(email_ident("\ud800@x.com"), email_ident("\ud801@x.com"))
