"""charset 미들웨어와 WSGI 감싸개(config/charset.py)의 경계와 우회.

막을 것: utf-8 이 아닌 charset 으로 쿼리 문자열·폼 값을 풀게 해 반쪽 문자를 만드는 요청. 적는 법을
바꿔도(대문자, 따옴표, 같은 이름 두 번, RFC 2231 의 charset*=) Django 가 실제로 쓰는 charset 과
검사가 보는 charset 이 같아야 한다. 다르면 검사는 지나가고 Django 는 unicode_escape 로 푼다.

지나갈 것: 앱(OkHttp)의 JSON, 웹 중계의 JSON, 브라우저 fetch 의 text/plain, 사진 올리기, CSRF 를 켠
브라우저 Admin 로그인, 배포 확인(/healthz), CORS 사전 요청.
"""

from __future__ import annotations

import json
import re

from apps.accounts.tests import LOGIN_URL, PASSWORD, PHOTO_URL, _png, _upload
from django.contrib.auth import get_user_model
from django.core.handlers.wsgi import WSGIHandler
from django.core.signals import request_finished, request_started
from django.db import close_old_connections
from django.test import Client, RequestFactory, TestCase
from django.test.client import FakePayload

from config.charset import reject_unreadable_content_type

User = get_user_model()

WORDS_URL = "/api/vocab/words/"
ADMIN_LOGIN_URL = "/admin/login/"
REJECTED = {"detail": "Unsupported charset - only utf-8 is accepted"}

# Django 가 요청 객체를 만들다 터지는 Content-Type. 미들웨어보다 앞이라 WSGI 감싸개가 막는다.
UNREADABLE = (
    # 풀린 charset 이름에 반쪽 문자. codecs.lookup 이 UnicodeEncodeError 를 낸다.
    "text/plain; charset*=unicode_escape''%5Cud800",
    # 모르는 인코딩 이름. parse_header_parameters 가 ValueError 를 낸다.
    "text/plain; charset*=nosuch''x",
    # charset 이 아닌 칸이라도 RFC 2231 꼴이면 같다.
    "multipart/form-data; boundary*=nosuch''x",
)

# Django 가 쓰는 charset 이 utf-8 이 아닌 꼴들. 뒤의 셋은 적는 법을 바꾼 것이다.
NOT_UTF8 = (
    "text/plain; charset=unicode_escape",
    "text/plain; charset=UNICODE_ESCAPE",
    'text/plain; charset="unicode_escape"',
    "text/plain; charset=raw_unicode_escape",
    "text/plain; charset=utf-16",
    "text/plain; charset=utf-8-sig",
    "text/plain; charset=latin-1",
    "text/plain; charset=utf-7",
    "text/plain; charset=cp949",
    # 같은 이름이 둘이면 Django 는 뒤의 것을 쓴다. 검사도 뒤의 것을 봐야 한다.
    "text/plain; charset=utf-8; charset=unicode_escape",
    # RFC 2231 꼴. Django 는 이것을 charset 으로 읽는다.
    "text/plain; charset*=utf-8''unicode_escape",
)


def multipart(*parts: tuple[str, str], boundary: str = "B") -> bytes:
    """(Content-Disposition 뒤에 붙일 머리, 값) 목록으로 본문을 만든다. 바이트를 그대로 둔다."""
    body = "".join(
        f"--{boundary}\r\nContent-Disposition: form-data; {head}\r\n\r\n{value}\r\n"
        for head, value in parts
    )
    return f"{body}--{boundary}--\r\n".encode("latin-1")


class RejectTest(TestCase):
    """utf-8 이 아니면 뷰에 닿기 전에 400 이다."""

    def test_every_spelling_of_a_non_utf8_charset_is_400(self):
        for content_type in NOT_UTF8:
            with self.subTest(content_type=content_type):
                res = self.client.get(f"{WORDS_URL}?shuffle=%5Cud800", CONTENT_TYPE=content_type)
                self.assertEqual(res.status_code, 400)
                self.assertEqual(res.json(), REJECTED)
                # 보안 머리 뒤에 있어 400 에도 붙는다.
                self.assertEqual(res["X-Content-Type-Options"], "nosniff")

    def test_last_charset_wins_for_django_and_the_check_alike(self):
        """뒤가 utf-8 이면 Django 도 utf-8 로 푼다. 지나가도 반쪽 문자가 안 생겨 500 이 아니다."""
        res = self.client.get(
            f"{WORDS_URL}?shuffle=%5Cud800",
            CONTENT_TYPE="text/plain; charset=unicode_escape; charset=utf-8",
        )
        self.assertEqual(res.status_code, 200)

    def test_admin_login_urlencoded_with_escaping_charset_is_400(self):
        """브라우저 폼과 같은 꼴(urlencoded)로도 Admin 로그인에 반쪽 문자를 못 넣는다."""
        res = self.client.generic(
            "POST",
            ADMIN_LOGIN_URL,
            b"username=%5Cud800%40x.com&password=pw",
            content_type="application/x-www-form-urlencoded; charset=unicode_escape",
        )
        self.assertEqual(res.status_code, 400)
        self.assertEqual(res.json(), REJECTED)

    def test_drf_route_gets_the_same_answer(self):
        """DRF 를 거치는 곳도 같은 문구다. 앱은 detail 만 읽는다."""
        res = self.client.generic(
            "POST",
            LOGIN_URL,
            '{"email": "a@x.com", "password": "pw"}'.encode("utf-16"),
            content_type="application/json; charset=utf-16",
        )
        self.assertEqual((res.status_code, res.json()), (400, REJECTED))


class PartHeaderTest(TestCase):
    """multipart 의 칸 머리에 적은 charset 은 요청의 charset 이 아니다. 검사를 지나가도 500 이 아니어야 한다."""

    def test_part_content_type_charset_does_not_decode_the_value(self):
        """칸마다 Content-Type 을 붙여도 Django 는 요청의 charset(utf-8)으로 값을 푼다."""
        body = (
            b'--B\r\nContent-Disposition: form-data; name="username"\r\n'
            b"Content-Type: text/plain; charset=unicode_escape\r\n\r\n\\ud800@x.com\r\n"
            b'--B\r\nContent-Disposition: form-data; name="password"\r\n\r\npw\r\n--B--\r\n'
        )
        res = self.client.generic(
            "POST", ADMIN_LOGIN_URL, body, content_type="multipart/form-data; boundary=B"
        )
        self.assertEqual(res.status_code, 200)

    def test_rfc2231_field_name_is_not_500(self):
        """name*= 로 칸 이름에 반쪽 문자를 적어 본다. Django 는 그 칸을 버린다(5.2 확인).

        Admin 로그인(DRF 밖)은 로그인 화면이 다시 나오고, DRF 로그인은 틀린 비밀번호의 400 이다.
        """
        body = multipart(
            ("name*=unicode_escape''%5Cud800", "x"),
            ('name="username"', "nobody@x.com"),
            ('name="email"', "nobody@x.com"),
            ('name="password"', "pw"),
        )
        for url, expected in ((ADMIN_LOGIN_URL, 200), (LOGIN_URL, 400)):
            with self.subTest(url=url):
                res = self.client.generic(
                    "POST", url, body, content_type="multipart/form-data; boundary=B"
                )
                self.assertEqual(res.status_code, expected)


class NormalClientsTest(TestCase):
    """지금 쓰는 클라이언트들이 보내는 꼴은 그대로 지나간다."""

    def setUp(self):
        self.user = User.objects.create_user(email="c@example.com", password=PASSWORD)

    def login(self, content_type: str):
        body = f'{{"email": "c@example.com", "password": "{PASSWORD}"}}'.encode()
        return self.client.generic("POST", LOGIN_URL, body, content_type=content_type)

    def test_app_and_web_json_login(self):
        """앱은 charset=utf-8 을 붙이고 웹 중계는 안 붙인다. 둘 다 로그인된다."""
        for content_type in (
            "application/json; charset=utf-8",
            "application/json; charset=UTF-8",
            "application/json",
        ):
            with self.subTest(content_type=content_type):
                res = self.login(content_type)
                self.assertEqual(res.status_code, 200, res.content)
                self.assertIn("token", res.json())

    def test_browser_fetch_text_plain(self):
        """브라우저 fetch 가 문자열 본문에 붙이는 꼴(공백 없음, 대문자)."""
        res = self.client.get(WORDS_URL, CONTENT_TYPE="text/plain;charset=UTF-8")
        self.assertEqual(res.status_code, 200)

    def test_photo_upload_multipart(self):
        token = self.login("application/json").json()["token"]
        res = self.client.post(
            PHOTO_URL, {"photo": _upload(_png())}, HTTP_AUTHORIZATION=f"Token {token}"
        )
        self.assertEqual(res.status_code, 200, res.content)

    def test_browser_admin_login_with_csrf(self):
        """CSRF 를 켠 브라우저처럼 로그인 화면을 받고 폼을 보낸다. 관리자는 들어간다."""
        User.objects.create_user(email="s@example.com", password=PASSWORD, is_staff=True)
        browser = Client(enforce_csrf_checks=True)
        page = browser.get(ADMIN_LOGIN_URL)
        self.assertEqual(page.status_code, 200)
        csrf = re.search(rb'name="csrfmiddlewaretoken" value="([^"]+)"', page.content)[1]
        res = browser.post(
            ADMIN_LOGIN_URL,
            {
                "csrfmiddlewaretoken": csrf.decode(),
                "username": "s@example.com",
                "password": PASSWORD,
                "next": "/admin/",
            },
        )
        self.assertEqual((res.status_code, res["Location"]), (302, "/admin/"))

    def test_healthz_and_preflight(self):
        """배포 확인은 검사보다 앞이라 charset 이 이상해도 막히지 않는다. 사전 요청은 본문이 없다."""
        self.assertEqual(self.client.get("/healthz").status_code, 200)
        weird = self.client.get("/healthz", CONTENT_TYPE="text/plain; charset=unicode_escape")
        self.assertEqual(weird.status_code, 200)
        res = self.client.options(
            LOGIN_URL,
            HTTP_ORIGIN="http://localhost:3000",
            HTTP_ACCESS_CONTROL_REQUEST_METHOD="POST",
        )
        self.assertNotEqual(res.status_code, 400)


class WsgiEntranceTest(TestCase):
    """config.wsgi 가 Django 앞에 두는 WSGI 감싸개(reject_unreadable_content_type).

    시험 클라이언트는 wsgi.py 를 거치지 않아 WSGIHandler 를 직접 감싸 부른다. 시험 클라이언트처럼
    요청 시작·끝의 close_old_connections 를 떼어 둔다. 안 떼면 시험의 트랜잭션 안에서 연결을 닫는다.
    """

    def setUp(self):
        for signal in (request_started, request_finished):
            signal.disconnect(close_old_connections)
            self.addCleanup(signal.connect, close_old_connections)
        self.django = WSGIHandler()
        self.app = reject_unreadable_content_type(self.django)

    def call(self, app, path: str, content_type: str, body: bytes = b"", method: str = "GET"):
        environ = RequestFactory()._base_environ(
            PATH_INFO=path,
            REQUEST_METHOD=method,
            CONTENT_TYPE=content_type,
            CONTENT_LENGTH=str(len(body)),
            **{"wsgi.input": FakePayload(body)},
        )
        got = {}

        def start_response(status, headers, exc_info=None):
            got["status"], got["headers"] = status, dict(headers)

        result = app(environ, start_response)
        content = b"".join(result)
        if hasattr(result, "close"):
            result.close()
        return got["status"], got["headers"], content

    def test_django_alone_breaks_on_these(self):
        """감싸개가 없으면 Django 가 요청 객체를 만들다 예외를 낸다(운영에서는 500). 감싸개가 막을 이유다."""
        for content_type in UNREADABLE:
            with self.subTest(content_type=content_type), self.assertRaises(ValueError):
                self.call(self.django, "/healthz", content_type)

    def test_unreadable_content_type_is_400_on_every_path(self):
        for path in ("/healthz", WORDS_URL, ADMIN_LOGIN_URL, LOGIN_URL):
            for content_type in UNREADABLE:
                with self.subTest(path=path, content_type=content_type):
                    status, headers, body = self.call(self.app, path, content_type, method="POST")
                    self.assertEqual(status, "400 Bad Request")
                    self.assertEqual(headers["Content-Type"], "application/json")
                    self.assertEqual(headers["Content-Length"], str(len(body)))
                    self.assertEqual(json.loads(body), {"detail": "Malformed Content-Type header"})

    def test_readable_requests_reach_django(self):
        """Django 가 읽는 꼴은 그대로 넘긴다. 모르는 charset 이름은 Django 가 버리고 utf-8 로 푼다."""
        for content_type in (
            "",
            "application/json",
            "application/json; charset=utf-8",
            "text/plain; charset=no-such-codec",
            "text/plain; charset*=utf-8''utf-8",
        ):
            with self.subTest(content_type=content_type):
                status, _headers, _body = self.call(self.app, WORDS_URL, content_type)
                self.assertEqual(status, "200 OK")

    def test_escaping_charset_still_meets_the_middleware(self):
        """감싸개는 읽을 수 있는 것을 넘기고, utf-8 이 아닌 charset 은 그 뒤 미들웨어가 막는다."""
        status, _headers, body = self.call(
            self.app, WORDS_URL + "?shuffle=%5Cud800", "text/plain; charset*=utf-8''unicode_escape"
        )
        self.assertEqual(status, "400 Bad Request")
        self.assertEqual(json.loads(body), REJECTED)
