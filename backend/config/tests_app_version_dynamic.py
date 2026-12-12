"""앱 버전 확인 주소(config/app_version.py)를 깨뜨려 본다.

tests_app_version 은 정상 요청과 토큰 하나를 본다. 여기서는
  - Authorization 머리가 어떤 꼴이든, 세션·CSRF 쿠키가 실려 와도 같은 답이 나간다.
    대조군으로 기본 인증을 태우면 같은 요청이 DB 에 토큰을 찾으러 간다.
  - 쿼리 문자열로 답을 바꿀 수 없다.
  - 운영 설정(https 강제, 허용 Host, JSON 만 내는 응답기)에서도 앱이 읽는 JSON 이 나간다.
  - 숫자 둘은 JSON 정수다.
  - 환경변수의 버전 값은 1~2100000000 의 ASCII 숫자만 받는다. 빈 값, "1_0", 전각 숫자,
    음수, 0, 범위 밖이면 기동이 실패하고, MIN 이 LATEST 보다 커도 실패한다. 같으면 뜬다.
  - 본문 상한 미들웨어, 쿼리 개수 상한과 만나도 500 이 아니다.

DB 를 쓰지 않는 주소라 SimpleTestCase 다. 어느 요청이든 DB 에 가면 그 자리에서 깨진다.
"""

from __future__ import annotations

import json
import os
import re
import subprocess
import sys
from unittest import mock

from django.conf import settings
from django.core.exceptions import ImproperlyConfigured
from django.test import Client, SimpleTestCase, override_settings
from django.test.testcases import DatabaseOperationForbidden
from rest_framework.renderers import JSONRenderer
from rest_framework.settings import api_settings

from config import settings as settings_module
from config.app_version import AppVersionView
from config.body_limit import MAX_BODY_BYTES

URL = "/api/app/version/"

# 오래된 앱·고장 난 앱이 실어 보낼 만한 Authorization 값. 토큰 자리는 뜻이 보이는 글자다.
ODD_AUTHORIZATIONS = [
    "Token made-up",
    "Token",
    "Token ",
    "Token made up twice",
    "token made-up",
    "Bearer made-up",
    "Basic not-base64",
    "",
    " ",
    "Token " + "x" * 100_000,
    "Token made\tup",
    "Token éÿ",
    "Token 한글",
]


class AppVersionAnyCallerTest(SimpleTestCase):
    """누가 어떤 꼴로 불러도 같은 답이다."""

    def setUp(self) -> None:
        self.expected = self.client.get(URL).json()

    def test_any_authorization_header_gets_the_same_answer(self):
        for value in ODD_AUTHORIZATIONS:
            with self.subTest(authorization=value[:30]):
                res = self.client.get(URL, HTTP_AUTHORIZATION=value)
                self.assertEqual(res.status_code, 200)
                self.assertEqual(res.json(), self.expected)

    def test_control_default_authentication_would_look_up_the_token(self):
        # 위 테스트가 무는지 보는 대조군. 다른 API 처럼 기본 인증을 태우면 같은 머리가
        # 토큰을 찾으러 DB 에 간다. 이 주소가 200 인 것은 인증을 비워 두었기 때문이다.
        with mock.patch.object(
            AppVersionView,
            "authentication_classes",
            api_settings.DEFAULT_AUTHENTICATION_CLASSES,
        ):
            # assertLogs 는 500 기록이 테스트 출력에 찍히지 않게 받아 두는 용도다.
            with self.assertLogs("django.request", "ERROR"):
                with self.assertRaises(DatabaseOperationForbidden):
                    self.client.get(URL, HTTP_AUTHORIZATION="Token made-up")

    def test_session_and_csrf_cookies_do_not_matter(self):
        # 세션 인증이 붙으면 세션을 읽으러 DB 에 가고, 쓰기 요청은 CSRF 로 403 이 된다.
        client = Client(enforce_csrf_checks=True)
        client.cookies["sessionid"] = "made-up-session"
        client.cookies["csrftoken"] = "made-up-csrf"
        res = client.get(URL)
        self.assertEqual(res.status_code, 200)
        self.assertEqual(res.json(), self.expected)
        self.assertEqual(client.post(URL, {"min_version_code": 1}).status_code, 405)

    def test_only_reading_methods_are_allowed(self):
        head = self.client.head(URL)
        self.assertEqual(head.status_code, 200)
        self.assertEqual(head.content, b"")
        for method in ("put", "patch", "delete", "trace"):
            with self.subTest(method=method):
                res = getattr(self.client, method)(URL)
                self.assertEqual(res.status_code, 405)
                self.assertEqual(res.headers["Allow"], "GET, HEAD, OPTIONS")

    def test_query_string_cannot_change_the_answer(self):
        for query in (
            "?min_version_code=999&latest_version_code=1&store_url=https://example.com/",
            # 앱이 싣기로 한 인자. 지금은 읽지 않는다.
            "?platform=android&version_code=3",
            "?platform=ios&version_code=-1",
            "?platform=&version_code=abc&platform=android",
            "?format=json",
            "?page=0&page_size=999999",
            "?" + "x" * 5000,
            "?a=%ff%00%0a",
        ):
            with self.subTest(query=query[:40]):
                res = self.client.get(URL + query)
                self.assertEqual(res.status_code, 200)
                self.assertEqual(res.json(), self.expected)

    def test_address_without_trailing_slash_redirects_to_the_real_one(self):
        res = self.client.get("/api/app/version?x=1")
        self.assertEqual(res.status_code, 301)
        self.assertEqual(res.headers["Location"], "/api/app/version/?x=1")


class AppVersionBodyTest(SimpleTestCase):
    """앱이 읽는 본문의 꼴."""

    def test_numbers_are_json_integers(self):
        # "3" 이나 3.0, true 로 나가면 앱의 정수 비교가 깨진다. isinstance 는 True 도 정수로 본다.
        res = self.client.get(URL)
        body = res.json()
        self.assertIs(type(body["min_version_code"]), int)
        self.assertIs(type(body["latest_version_code"]), int)
        self.assertRegex(res.content.decode(), r'"min_version_code":\d+,')
        self.assertRegex(res.content.decode(), r'"latest_version_code":\d+,')

    def test_committed_numbers_do_not_lock_everyone_out(self):
        # 최소 버전이 Play 에 올라간 버전보다 크면 받을 업데이트가 없는 채로 전원이 막힌다.
        self.assertGreaterEqual(settings.ANDROID_MIN_VERSION_CODE, 1)
        self.assertLessEqual(
            settings.ANDROID_MIN_VERSION_CODE, settings.ANDROID_LATEST_VERSION_CODE
        )


class AndroidVersionCodeSettingTest(SimpleTestCase):
    """환경변수의 버전 값 검사(settings._android_version_code 와 MIN <= LATEST)."""

    KEY = "ANDROID_MIN_VERSION_CODE"

    def read(self, raw: str | None) -> int:
        env = {} if raw is None else {self.KEY: raw}
        with mock.patch.dict(os.environ, env):
            if raw is None:
                os.environ.pop(self.KEY, None)
            return settings_module._android_version_code(self.KEY, 3)

    def test_accepts_only_what_play_accepts(self):
        accepted = {
            None: 3,  # 변수가 없으면 기본값
            "1": 1,
            "3": 3,
            "2100000000": 2_100_000_000,
            " 8 ": 8,
            "\t9\n": 9,
            "007": 7,
        }
        for raw, expected in accepted.items():
            with self.subTest(raw=raw):
                value = self.read(raw)
                self.assertIs(type(value), int)
                self.assertEqual(value, expected)

    def test_refuses_to_start_on_anything_else(self):
        # int() 가 읽어 주는 꼴들이다. 그대로 넘기면 오타가 조용히 다른 버전이 된다.
        refused = [
            "",
            "   ",
            "0",
            "00",
            "-1",
            "+4",
            "1_0",
            "3.0",
            "1e3",
            "0x10",
            "3 4",
            "3,4",
            "abc",
            "１２",  # 전각 12
            "٣",  # 아랍 숫자 3
            "³",  # 위 첨자 3
            "2100000001",
            "9" * 30,
        ]
        for raw in refused:
            with self.subTest(raw=raw):
                with self.assertRaises(ImproperlyConfigured) as caught:
                    self.read(raw)
                self.assertIn(self.KEY, str(caught.exception))

    def test_absurdly_long_number_still_refuses_to_start(self):
        # 4300 자리를 넘으면 int() 가 먼저 ValueError 를 낸다. 어느 쪽이든 뜨지는 않는다.
        with self.assertRaises((ImproperlyConfigured, ValueError)):
            self.read("9" * 5000)

    def test_minimum_above_latest_refuses_to_start(self):
        # 두 값의 관계는 설정 파일이 읽힐 때 보므로 하위 프로세스에서 다시 읽는다.
        # ("10", "9") 와 ("9", "10") 은 글자로 견주면 거꾸로 나오는 쌍이다.
        child = """
import importlib, json, os, sys
from django.core.exceptions import ImproperlyConfigured
import config.settings as module
seen = []
for low, high in json.loads(sys.argv[1]):
    os.environ["ANDROID_MIN_VERSION_CODE"] = low
    os.environ["ANDROID_LATEST_VERSION_CODE"] = high
    try:
        fresh = importlib.reload(module)
        seen.append([fresh.ANDROID_MIN_VERSION_CODE, fresh.ANDROID_LATEST_VERSION_CODE])
    except ImproperlyConfigured:
        seen.append("startup fails")
print("RESULT " + json.dumps(seen))
"""
        fails = "startup fails"
        cases = [
            (("3", "3"), [3, 3]),
            (("3", "4"), [3, 4]),
            (("9", "10"), [9, 10]),
            (("1", "2100000000"), [1, 2_100_000_000]),
            (("2100000000", "2100000000"), [2_100_000_000, 2_100_000_000]),
            (("4", "3"), fails),
            (("10", "9"), fails),
            (("2100000000", "1"), fails),
            (("5", ""), fails),
            (("", "5"), fails),
            (("3", "2100000001"), fails),
        ]
        proc = subprocess.run(
            [sys.executable, "-c", child, json.dumps([pair for pair, _ in cases])],
            cwd=settings.BASE_DIR,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=60,
            env={**os.environ, "PYTHONUTF8": "1", "SENTRY_DSN": ""},
        )
        lines = [line for line in proc.stdout.splitlines() if line.startswith("RESULT ")]
        self.assertTrue(lines, proc.stderr[-2000:])
        seen = json.loads(lines[0][len("RESULT "):])
        for (pair, expected), got in zip(cases, seen, strict=True):
            with self.subTest(minimum=pair[0], latest=pair[1]):
                self.assertEqual(got, expected)


class AppVersionProductionShapeTest(SimpleTestCase):
    """운영과 같은 조건에서도 앱이 읽을 수 있는 답이 나간다."""

    HOST = "api.example.test"
    PROD = dict(
        DEBUG=False,
        ALLOWED_HOSTS=[HOST],
        SECURE_SSL_REDIRECT=True,
        SECURE_PROXY_SSL_HEADER=("HTTP_X_FORWARDED_PROTO", "https"),
        SECURE_HSTS_SECONDS=31536000,
    )

    def test_behind_the_https_proxy(self):
        with override_settings(**self.PROD):
            # 미들웨어는 처음 불릴 때의 설정을 쥐고 있어 새 클라이언트로 부른다.
            client = Client()
            res = client.get(URL, HTTP_HOST=self.HOST, HTTP_X_FORWARDED_PROTO="https")
            self.assertEqual(res.status_code, 200)
            self.assertEqual(res.headers["Content-Type"], "application/json")
            self.assertEqual(
                set(res.json()),
                {"min_version_code", "latest_version_code", "store_url", "policy_notice"},
            )
            self.assertEqual(res.headers["Strict-Transport-Security"], "max-age=31536000")
            self.assertEqual(res.headers["X-Content-Type-Options"], "nosniff")

            plain = client.get(URL, HTTP_HOST=self.HOST)
            self.assertEqual(plain.status_code, 301)
            self.assertEqual(plain.headers["Location"], f"https://{self.HOST}{URL}")

            with self.assertLogs("django.security.DisallowedHost", "ERROR"):
                wrong_host = client.get(
                    URL, HTTP_HOST="other.example.test", HTTP_X_FORWARDED_PROTO="https"
                )
            self.assertEqual(wrong_host.status_code, 400)

    def test_json_for_the_accept_headers_an_app_sends(self):
        # 운영은 JSON 응답기 하나뿐이다. 로컬(DEBUG)은 HTML 화면이 더 있어 결과가 갈리므로
        # 운영 꼴로 고정한다.
        with mock.patch.object(AppVersionView, "renderer_classes", [JSONRenderer]):
            for accept in (
                None,
                "*/*",
                "application/json",
                "application/json; charset=utf-8",
                "application/json, text/plain, */*",
                "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
            ):
                with self.subTest(accept=accept):
                    headers = {} if accept is None else {"HTTP_ACCEPT": accept}
                    res = self.client.get(URL, **headers)
                    self.assertEqual(res.status_code, 200)
                    self.assertEqual(res.headers["Content-Type"], "application/json")
            # JSON 을 받지 않겠다는 요청은 406 이다. 500 이나 HTML 이 아니다.
            for accept in ("text/html", "application/xml", ";;;,,,"):
                with self.subTest(accept=accept):
                    with self.assertLogs("django.request", "WARNING"):
                        res = self.client.get(URL, HTTP_ACCEPT=accept)
                    self.assertEqual(res.status_code, 406)
                    self.assertEqual(res.headers["Content-Type"], "application/json")


class AppVersionMiddlewareTest(SimpleTestCase):
    """앞단 미들웨어와 만나는 자리."""

    def test_oversized_content_length_is_413_before_the_view(self):
        with self.assertLogs("django.request", "WARNING"):
            res = self.client.get(URL, CONTENT_LENGTH=str(MAX_BODY_BYTES + 1))
        self.assertEqual(res.status_code, 413)

    def test_content_length_at_the_limit_still_answers(self):
        res = self.client.get(URL, CONTENT_LENGTH=str(MAX_BODY_BYTES))
        self.assertEqual(res.status_code, 200)

    def test_too_many_query_fields_is_400_not_500(self):
        many = "&".join(f"a{i}=1" for i in range(settings.DATA_UPLOAD_MAX_NUMBER_FIELDS + 1))
        with self.assertLogs("django.security.TooManyFieldsSent", "ERROR"):
            res = self.client.get(f"{URL}?{many}")
        self.assertEqual(res.status_code, 400)
        self.assertIsNone(re.search(rb"Traceback", res.content))
