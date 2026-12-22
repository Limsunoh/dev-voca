"""받을 수 없는 본문이 500 대신 400 이 되는지(config/parsers.py, accounts.throttles.email_ident)."""

from apps.accounts.tests import PASSWORD
from apps.accounts.throttles import email_ident
from django.core.cache import cache
from django.test import TestCase
from django.utils.crypto import salted_hmac

LOGIN_URL = "/api/accounts/login/"
SIGNUP_URL = "/api/accounts/signup/"
GOOGLE_URL = "/api/accounts/google/"
# 로그인 없이 부르고 본문을 가장 많이 받는 곳. 서명 토큰을 바로 꺼내 쓴다.
ROUND_ANSWER_URL = "/api/learning/rounds/answer/"
WORD_GRADE_URL = "/api/vocab/words/grade/"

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

    def test_form_body_with_escaping_charset_answers_400(self):
        """charset=unicode_escape 로 적으면 폼 본문의 \\ud800 도 반쪽 문자가 된다.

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

    def test_multipart_body_with_escaping_charset_answers_400(self):
        """파일 올리기 형식도 같다.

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
