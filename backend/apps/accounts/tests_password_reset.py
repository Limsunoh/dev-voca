"""비밀번호 재설정(메일로 받은 숫자 6자리) 테스트. 설계는 password_reset.py 머리말."""

from __future__ import annotations

import re
from datetime import timedelta
from pathlib import Path
from unittest import mock

from django.conf import settings
from django.contrib.auth import get_user_model
from django.contrib.auth.hashers import make_password
from django.core.cache import cache
from django.test import TestCase
from django.utils import timezone
from rest_framework.throttling import SimpleRateThrottle

from .mail import MailNotConfigured
from .models import LoginToken, PasswordReset
from .password_reset import CODE_TTL, MAX_ATTEMPTS
from .tests import ME_URL, PASSWORD

User = get_user_model()

RESET_URL = "/api/accounts/password-reset/"
CONFIRM_URL = "/api/accounts/password-reset/confirm/"

EMAIL = "owner.name@example.com"
NEW_PASSWORD = PASSWORD + "-new"


class PasswordResetTestBase(TestCase):
    def setUp(self):
        cache.clear()
        self.user = User.objects.create_user(email=EMAIL, password=PASSWORD, display_name="주인")
        self.old_token = LoginToken.objects.create(user=self.user)

    def request_code(self, email=EMAIL):
        """숫자를 받는다. (응답, 보낸 메일 mock) 을 돌려준다."""
        with mock.patch("apps.accounts.views.send_account_mail") as sent:
            res = self.client.post(RESET_URL, {"email": email}, content_type="application/json")
        return res, sent

    def issued_code(self, email=EMAIL) -> str:
        res, sent = self.request_code(email)
        self.assertEqual(res.status_code, 202)
        found = re.findall(r"^(\d{6})$", sent.call_args.kwargs["body"], re.M)
        self.assertEqual(len(found), 1)
        return found[0]

    def confirm(self, code, password=NEW_PASSWORD, email=EMAIL):
        return self.client.post(
            CONFIRM_URL,
            {"email": email, "code": code, "new_password": password},
            content_type="application/json",
        )

    def wrong(self, code: str) -> str:
        """맞는 숫자와 다른 6자리."""
        return f"{(int(code) + 1) % 10**6:06d}"


class RequestTest(PasswordResetTestBase):
    def test_sends_code_to_account_address(self):
        res, sent = self.request_code("OWNER.Name@Example.com")
        self.assertEqual(res.status_code, 202)
        sent.assert_called_once()
        # 입력한 값이 아니라 계정에 적힌 주소로 보낸다.
        self.assertEqual(sent.call_args.kwargs["to"], EMAIL)
        code = re.findall(r"^(\d{6})$", sent.call_args.kwargs["body"], re.M)[0]
        reset = PasswordReset.objects.get(user=self.user)
        # 원문은 두지 않는다.
        self.assertNotIn(code, reset.digest)
        self.assertEqual(reset.attempts, 0)

    def test_unknown_email_gets_same_answer_without_mail(self):
        known, _ = self.request_code()
        unknown, sent = self.request_code("nobody@example.com")
        self.assertEqual(unknown.status_code, 202)
        self.assertEqual(unknown.json(), known.json())
        sent.assert_not_called()

    def test_google_only_account_gets_guide_not_code(self):
        self.user.set_unusable_password()
        self.user.save()
        res, sent = self.request_code()
        self.assertEqual(res.status_code, 202)
        body = sent.call_args.kwargs["body"]
        self.assertIn("구글로 계속하기", body)
        self.assertEqual(re.findall(r"^\d{6}$", body, re.M), [])
        self.assertFalse(PasswordReset.objects.filter(user=self.user).exists())

    def test_inactive_account_gets_nothing(self):
        self.user.is_active = False
        self.user.save()
        res, sent = self.request_code()
        self.assertEqual(res.status_code, 202)
        sent.assert_not_called()

    def test_mail_failure_is_reported(self):
        for error, expected in [(OSError, 502), (MailNotConfigured("x"), 503)]:
            with mock.patch("apps.accounts.views.send_account_mail", side_effect=error):
                res = self.client.post(RESET_URL, {"email": EMAIL}, content_type="application/json")
            self.assertEqual(res.status_code, expected)

    def test_admin_account_gets_nothing(self):
        for flags in [{"is_staff": True}, {"is_superuser": True}]:
            User.objects.filter(pk=self.user.pk).update(**{"is_staff": False, "is_superuser": False, **flags})
            res, sent = self.request_code()
            self.assertEqual(res.status_code, 202)
            sent.assert_not_called()
        self.assertFalse(PasswordReset.objects.exists())

    def test_total_cap_counts_only_mails_sent(self):
        """서비스 전체 상한은 메일을 보낼 때만 센다. 없는 이메일로는 남의 재설정을 못 막는다."""
        rates = {**SimpleRateThrottle.THROTTLE_RATES, "password_reset_total": "2/hour"}
        with mock.patch.dict(SimpleRateThrottle.THROTTLE_RATES, rates):
            for n in range(5):
                self.assertEqual(self.request_code(f"nobody{n}@example.com")[0].status_code, 202)
            User.objects.create_user(email="second@example.com", password=PASSWORD)
            self.issued_code()
            self.issued_code("second@example.com")
            res, sent = self.request_code()
        self.assertEqual(res.status_code, 429)
        sent.assert_not_called()

    def test_new_code_kills_old_one(self):
        first = self.issued_code()
        second = self.issued_code()
        if first == second:
            self.skipTest("두 숫자가 우연히 같다(100만 분의 1)")
        self.assertEqual(self.confirm(first).status_code, 400)
        self.assertEqual(self.confirm(second).status_code, 200)


class ConfirmTest(PasswordResetTestBase):
    def test_right_code_sets_password_and_logs_in(self):
        code = self.issued_code()
        res = self.confirm(code)
        self.assertEqual(res.status_code, 200)
        body = res.json()
        self.assertEqual(body["user"]["email"], EMAIL)

        self.user.refresh_from_db()
        self.assertTrue(self.user.check_password(NEW_PASSWORD))
        # 숫자는 한 번만 쓴다.
        self.assertFalse(PasswordReset.objects.filter(user=self.user).exists())
        # 다른 기기의 로그인은 끊기고, 새 토큰만 산다.
        self.assertEqual(
            self.client.get(ME_URL, HTTP_AUTHORIZATION=f"Token {self.old_token.key}").status_code, 401
        )
        self.assertEqual(
            self.client.get(ME_URL, HTTP_AUTHORIZATION=f"Token {body['token']}").status_code, 200
        )
        self.assertEqual(self.confirm(code, password=PASSWORD + "-other").status_code, 400)

    def test_wrong_code_counts_and_dies_after_limit(self):
        code = self.issued_code()
        for n in range(1, MAX_ATTEMPTS):
            self.assertEqual(self.confirm(self.wrong(code)).status_code, 400)
            # 틀린 횟수가 되돌려지지 않고 남는다.
            self.assertEqual(PasswordReset.objects.get(user=self.user).attempts, n)
        self.assertEqual(self.confirm(self.wrong(code)).status_code, 400)
        self.assertFalse(PasswordReset.objects.filter(user=self.user).exists())
        # 다 쓴 뒤에는 맞는 숫자도 안 된다.
        self.assertEqual(self.confirm(code).status_code, 400)
        self.user.refresh_from_db()
        self.assertTrue(self.user.check_password(PASSWORD))

    def test_wrong_then_right_still_works(self):
        code = self.issued_code()
        self.assertEqual(self.confirm(self.wrong(code)).status_code, 400)
        self.assertEqual(self.confirm(code).status_code, 200)

    def test_expired_code_fails(self):
        code = self.issued_code()
        PasswordReset.objects.filter(user=self.user).update(
            expires_at=timezone.now() - timedelta(seconds=1)
        )
        res = self.confirm(code)
        self.assertEqual(res.status_code, 400)
        self.assertIn("code", res.json())

    def test_weak_password_keeps_code(self):
        code = self.issued_code()
        res = self.confirm(code, password="1" * 4)
        self.assertEqual(res.status_code, 400)
        self.assertIn("new_password", res.json())
        # 숫자는 맞았으니 그대로 남아 다시 보낼 수 있다.
        self.assertEqual(PasswordReset.objects.get(user=self.user).attempts, 0)
        self.assertEqual(self.confirm(code).status_code, 200)

    def test_wrong_answers_look_the_same(self):
        code = self.issued_code()
        wrong = self.confirm(self.wrong(code)).json()
        never = self.confirm("123456", email="nobody@example.com").json()
        self.assertEqual(wrong, never)

    def test_admin_account_cannot_use_code(self):
        # 관리자가 되기 전에 받아 둔 맞는 숫자라도 안 된다.
        code = self.issued_code()
        User.objects.filter(pk=self.user.pk).update(is_staff=True)
        self.assertEqual(self.confirm(code).status_code, 400)
        self.user.refresh_from_db()
        self.assertTrue(self.user.check_password(PASSWORD))

    def test_changing_email_or_password_kills_code(self):
        code = self.issued_code()
        self.user.email = "moved@example.com"
        self.user.save(update_fields=["email"])
        self.assertFalse(PasswordReset.objects.exists())
        self.assertEqual(self.confirm(code, email="moved@example.com").status_code, 400)

        code = self.issued_code("moved@example.com")
        self.user.set_password(PASSWORD + "-changed")
        self.user.save(update_fields=["password"])
        self.assertEqual(self.confirm(code, email="moved@example.com").status_code, 400)

    def test_google_only_account_cannot_create_password(self):
        # 비밀번호가 있을 때 받아 둔 맞는 숫자라도, 그 사이 비밀번호가 없어졌으면 안 된다.
        # save 를 거치면 숫자가 함께 지워지므로(User.save), 거치지 않는 길(update)로 지운다.
        code = self.issued_code()
        User.objects.filter(pk=self.user.pk).update(password=make_password(None))
        res = self.confirm(code)
        self.assertEqual(res.status_code, 400)
        self.user.refresh_from_db()
        self.assertFalse(self.user.has_usable_password())

    def test_code_must_be_six_digits(self):
        self.issued_code()
        for bad in ["12345", "1234567", "12a456", "１２３４５６"]:
            self.assertEqual(self.confirm(bad).status_code, 400, bad)
        # 모양이 틀린 것은 횟수를 쓰지 않는다.
        self.assertEqual(PasswordReset.objects.get(user=self.user).attempts, 0)


class PolicyTest(TestCase):
    def test_numbers_match_the_privacy_policy(self):
        """처리방침 3절이 "10분", "5번 틀리거나" 를 약속한다. 값을 바꾸면 처리방침도 고친다."""
        page = Path(settings.BASE_DIR).parent / "frontend" / "src" / "app" / "privacy" / "page.tsx"
        text = page.read_text(encoding="utf-8")
        self.assertEqual(CODE_TTL, timedelta(minutes=10))
        self.assertEqual(MAX_ATTEMPTS, 5)
        self.assertIn("메일로 보낸 숫자는 10분 동안 쓸 수 있습니다", text)
        self.assertRegex(text, r"5번\s+틀리거나")
