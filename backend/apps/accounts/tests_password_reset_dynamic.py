"""비밀번호 재설정(숫자 6자리)을 깨뜨려 보는 테스트. 설계는 password_reset.py 머리말.

tests_password_reset.py 가 정상 흐름을 본다면 여기서는 경계와 남용을 본다.

- 숫자는 늘 같은 값이 나오게 고정한다(secrets.randbelow). 무작위로 두면 두 숫자가 우연히
  같아 확인을 건너뛰는 테스트가 생긴다.
- 요청 제한은 테스트 실행 중 넉넉한 값(sys.argv 가 test)이라 그대로는 아무것도 안 막는다.
  THROTTLE_RATES 에 낮은 값을 걸고 센다(tests_security_hardening_dynamic 과 같다).
- 접속 IP 를 나눠야 하는 테스트는 EDGE_CLIENT_IP_TRUSTED 를 켜고 X-Real-IP 를 싣는다.
  끄면 모든 요청이 "direct" 한 통에 든다.
- 행 잠금 경합은 PostgreSQL 에서만 뜻이 있다.
"""

from __future__ import annotations

import itertools
import re
import threading
import unittest
from datetime import datetime, timedelta
from datetime import timezone as dt_timezone
from io import StringIO
from unittest import mock

from django.contrib.auth import get_user_model
from django.core.cache import cache
from django.core.management import call_command
from django.db import connection, connections
from django.test import Client, TestCase, TransactionTestCase, override_settings
from rest_framework.throttling import SimpleRateThrottle

from .models import LoginToken, PasswordReset
from .password_reset import CODE_TTL, MAX_ATTEMPTS, _digest
from .tests import LOGIN_URL, ME_URL, PASSWORD

User = get_user_model()

RESET_URL = "/api/accounts/password-reset/"
CONFIRM_URL = "/api/accounts/password-reset/confirm/"
SEND = "apps.accounts.views.send_account_mail"
RANDBELOW = "apps.accounts.password_reset.secrets.randbelow"

# "s" 와 "i" 가 들어간 주소. "ſ"(U+017F) 와 "ı"(U+0131) 변형을 만들 수 있다.
EMAIL = "sam.smith@example.com"
OTHER = "other.user@example.com"

# 비밀번호처럼 생긴 글자를 소스에 두지 않는다(REVIEW.md 테스트 절, GitGuardian).
NEW_PW = f"{PASSWORD}-reset"
OTHER_PW = f"{PASSWORD}-other"

TOO_MANY = r"^시도가 너무 많습니다\. "


def codes_from(start: int = 111111):
    """secrets.randbelow 대역. 부를 때마다 start, start+1, ... 을 낸다."""
    counter = itertools.count(start)
    return lambda _n: next(counter)


def mailed_code(sent: mock.Mock) -> str:
    """마지막으로 보낸 메일 본문의 숫자 6자리."""
    found = re.findall(r"^(\d{6})$", sent.call_args.kwargs["body"], re.M)
    assert len(found) == 1, found
    return found[0]


class ResetBase(TestCase):
    def setUp(self):
        cache.clear()
        self.user = User.objects.create_user(email=EMAIL, password=PASSWORD, display_name="주인")
        patcher = mock.patch(RANDBELOW, side_effect=codes_from())
        patcher.start()
        self.addCleanup(patcher.stop)

    def rates(self, **rates: str) -> None:
        """요청 제한을 낮춘다. 키는 scope 이름."""
        patcher = mock.patch.dict(SimpleRateThrottle.THROTTLE_RATES, rates)
        patcher.start()
        self.addCleanup(patcher.stop)

    def request(self, email=EMAIL, **extra):
        with mock.patch(SEND) as sent:
            res = self.client.post(RESET_URL, {"email": email}, content_type="application/json", **extra)
        return res, sent

    def issue(self, email=EMAIL) -> str:
        res, sent = self.request(email)
        self.assertEqual(res.status_code, 202)
        return mailed_code(sent)

    def confirm(self, code, pw=NEW_PW, email=EMAIL, **extra):
        return self.client.post(
            CONFIRM_URL,
            {"email": email, "code": code, "new_password": pw},
            content_type="application/json",
            **extra,
        )

    def password_is(self, user, raw) -> bool:
        user.refresh_from_db()
        return user.check_password(raw)


# ---- 입력 검증: 400 이지 500 이 아니다 ------------------------------------------


class RequestInputTest(ResetBase):
    def test_이메일_모양이_틀리면_400이고_메일도_숫자도_없다(self):
        bad = ["", "   ", "not-an-email", 123, None, ["sam.smith@example.com"], {"a": 1},
               "a" * 250 + "@example.com", "sam.smith@example.com\x00"]
        for value in bad:
            with mock.patch(SEND) as sent:
                res = self.client.post(RESET_URL, {"email": value}, content_type="application/json")
            self.assertEqual(res.status_code, 400, repr(value))
            self.assertIn("email", res.json(), repr(value))
            sent.assert_not_called()
        self.assertFalse(PasswordReset.objects.exists())

    def test_본문이_dict가_아니거나_비었으면_400(self):
        for body in ['["sam.smith@example.com"]', '"sam.smith@example.com"', "{}", "null"]:
            res = self.client.post(RESET_URL, body, content_type="application/json")
            self.assertEqual(res.status_code, 400, body)
        res = self.client.post(RESET_URL, "{not json", content_type="application/json")
        self.assertEqual(res.status_code, 400)

    def test_GET은_405(self):
        self.assertEqual(self.client.get(RESET_URL).status_code, 405)
        self.assertEqual(self.client.get(CONFIRM_URL).status_code, 405)

    def test_앞뒤_공백과_대문자는_같은_계정으로_가고_메일은_저장된_주소로(self):
        res, sent = self.request("  SAM.Smith@EXAMPLE.COM \n")
        self.assertEqual(res.status_code, 202)
        self.assertEqual(sent.call_args.kwargs["to"], EMAIL)

    def test_전각_이메일은_다른_계정으로_취급되어_메일이_없다(self):
        """NFKC 로 바꾸면 같은 주소지만 조회는 그렇게 하지 않는다. 남의 계정에 닿지 않는다."""
        res, sent = self.request("sam.smith@ｅxample.com")
        self.assertIn(res.status_code, (202, 400))
        sent.assert_not_called()


class ConfirmInputTest(ResetBase):
    def test_빠진_칸과_타입이_틀린_칸은_400이고_횟수를_쓰지_않는다(self):
        self.issue()
        bodies = [
            {},
            {"email": EMAIL},
            {"email": EMAIL, "code": "111111"},
            {"email": EMAIL, "new_password": NEW_PW},
            {"email": EMAIL, "code": None, "new_password": NEW_PW},
            {"email": EMAIL, "code": ["111111"], "new_password": NEW_PW},
            {"email": EMAIL, "code": "111111", "new_password": None},
            {"email": EMAIL, "code": "111111", "new_password": {"a": 1}},
            {"email": EMAIL, "code": "111111", "new_password": "   "},
            {"email": EMAIL, "code": "111111", "new_password": "ab\x00cdefgh12"},
            {"email": EMAIL, "code": "-11111", "new_password": NEW_PW},
            {"email": EMAIL, "code": "١١١١١١", "new_password": NEW_PW},
            {"email": EMAIL, "code": "111111\x00", "new_password": NEW_PW},
            {"email": 7, "code": "111111", "new_password": NEW_PW},
        ]
        for body in bodies:
            res = self.client.post(CONFIRM_URL, body, content_type="application/json")
            self.assertEqual(res.status_code, 400, repr(body))
        self.assertEqual(PasswordReset.objects.get(user=self.user).attempts, 0)
        self.assertTrue(self.password_is(self.user, PASSWORD))

    def test_본문이_dict가_아니면_400(self):
        for body in ["[]", '"x"', "null", "{bad"]:
            self.assertEqual(
                self.client.post(CONFIRM_URL, body, content_type="application/json").status_code,
                400,
                body,
            )

    def test_숫자_앞뒤_공백은_지워서_맞춘다(self):
        """CharField 가 공백을 지운다. 앱이 공백을 못 지워 보내도 맞는 숫자면 된다."""
        code = self.issue()
        self.assertEqual(self.confirm(f" {code} ").status_code, 200)

    def test_엄청_긴_비밀번호도_500이_아니다(self):
        code = self.issue()
        res = self.confirm(code, pw="Zq9" * 20000)
        self.assertIn(res.status_code, (200, 400))


# ---- 숫자의 수명과 횟수 -----------------------------------------------------------


class CodeLifetimeTest(ResetBase):
    T0 = datetime(2026, 12, 22, 3, 0, tzinfo=dt_timezone.utc)

    def at(self, moment):
        return mock.patch("django.utils.timezone.now", return_value=moment)

    def test_10분_되는_순간_죽고_그_직전까지는_산다(self):
        with self.at(self.T0):
            code = self.issue()
        with self.at(self.T0 + CODE_TTL):
            self.assertEqual(self.confirm(code).status_code, 400)
            # 죽은 숫자로 틀려도 횟수가 오르지 않는다(대볼 행이 없다).
            self.assertEqual(PasswordReset.objects.get(user=self.user).attempts, 0)
        with self.at(self.T0 + CODE_TTL - timedelta(microseconds=1)):
            self.assertEqual(self.confirm(code).status_code, 200)

    def test_죽은_숫자의_정리_기준과_대조_기준이_같다(self):
        """정리가 아직 산 숫자를 지우거나, 대조가 정리 대상 숫자를 받아 주면 안 된다."""
        with self.at(self.T0):
            self.issue()
        with self.at(self.T0 + CODE_TTL - timedelta(microseconds=1)):
            self.assertEqual(PasswordReset.expired().count(), 0)
        with self.at(self.T0 + CODE_TTL):
            self.assertEqual(PasswordReset.expired().count(), 1)

    def test_다시_받으면_앞_숫자는_죽고_틀린_횟수는_0부터(self):
        first = self.issue()
        for _ in range(MAX_ATTEMPTS - 1):
            self.assertEqual(self.confirm("000000").status_code, 400)
        second = self.issue()
        self.assertNotEqual(first, second)
        self.assertEqual(PasswordReset.objects.get(user=self.user).attempts, 0)
        self.assertEqual(self.confirm(first).status_code, 400)
        self.assertEqual(self.confirm(second).status_code, 200)

    def test_다섯번째_틀림에서_맞는_숫자도_죽는다(self):
        code = self.issue()
        for n in range(MAX_ATTEMPTS):
            self.assertEqual(self.confirm("000000").status_code, 400)
        self.assertEqual(self.confirm(code).status_code, 400)
        self.assertTrue(self.password_is(self.user, PASSWORD))

    def test_네번_틀린_뒤_맞는_숫자는_된다(self):
        code = self.issue()
        for _ in range(MAX_ATTEMPTS - 1):
            self.confirm("000000")
        self.assertEqual(self.confirm(code).status_code, 200)

    def test_약한_비밀번호는_숫자를_쓰지_않고_횟수도_올리지_않는다(self):
        code = self.issue()
        for _ in range(MAX_ATTEMPTS + 2):
            res = self.confirm(code, pw="1" * 4)
            self.assertEqual(res.status_code, 400)
            self.assertIn("new_password", res.json())
            self.assertNotIn("code", res.json())
        self.assertEqual(PasswordReset.objects.get(user=self.user).attempts, 0)
        self.assertEqual(self.confirm(code).status_code, 200)

    def test_틀린_숫자에_약한_비밀번호면_숫자_에러만_나고_횟수가_오른다(self):
        """비밀번호 검사가 숫자보다 먼저면 '숫자가 맞았는지' 와 무관하게 정보가 샌다."""
        self.issue()
        res = self.confirm("000000", pw="1" * 4)
        self.assertEqual(res.status_code, 400)
        self.assertEqual(list(res.json()), ["code"])
        self.assertEqual(PasswordReset.objects.get(user=self.user).attempts, 1)

    def test_이메일과_비슷한_비밀번호는_막고_지금_비밀번호와_같은_값은_받는다(self):
        code = self.issue()
        res = self.confirm(code, pw="sam.smith.example")
        self.assertEqual(res.status_code, 400)
        self.assertIn("new_password", res.json())
        self.assertEqual(self.confirm(code, pw=PASSWORD).status_code, 200)


# ---- 계정 경계 --------------------------------------------------------------------


class AccountBoundaryTest(ResetBase):
    def setUp(self):
        super().setUp()
        self.other = User.objects.create_user(email=OTHER, password=PASSWORD, display_name="남")

    def test_남의_숫자로는_내_계정이_안_바뀌고_내_횟수만_오른다(self):
        mine = self.issue(EMAIL)  # 111111
        theirs = self.issue(OTHER)  # 111112
        self.assertEqual(self.confirm(mine, email=OTHER).status_code, 400)
        self.assertEqual(PasswordReset.objects.get(user=self.other).attempts, 1)
        self.assertEqual(PasswordReset.objects.get(user=self.user).attempts, 0)
        self.assertTrue(self.password_is(self.other, PASSWORD))
        self.assertEqual(self.confirm(theirs, email=OTHER).status_code, 200)

    def test_성공하면_내_다른_기기만_끊기고_남의_로그인은_산다(self):
        mine_old = LoginToken.objects.create(user=self.user)
        theirs = LoginToken.objects.create(user=self.other)
        res = self.confirm(self.issue())
        self.assertEqual(res.status_code, 200)
        self.assertEqual(self.client.get(ME_URL, HTTP_AUTHORIZATION=f"Token {mine_old.key}").status_code, 401)
        self.assertEqual(self.client.get(ME_URL, HTTP_AUTHORIZATION=f"Token {theirs.key}").status_code, 200)
        self.assertEqual(LoginToken.objects.filter(user=self.user).count(), 1)

    def test_성공_뒤_새_비밀번호로_로그인되고_옛_비밀번호는_안_된다(self):
        self.assertEqual(self.confirm(self.issue()).status_code, 200)
        login = lambda pw: self.client.post(  # noqa: E731
            LOGIN_URL, {"email": EMAIL, "password": pw}, content_type="application/json"
        )
        self.assertEqual(login(NEW_PW).status_code, 200)
        self.assertEqual(login(PASSWORD).status_code, 400)

    def test_틀림_받은적없음_없는계정_비활성_구글전용의_답이_모두_같다(self):
        """어느 하나라도 다르면 confirm 으로 가입 여부나 숫자를 받았는지를 알아낸다."""
        self.issue(EMAIL)
        google = User.objects.create_user(email="g.only@example.com", password=None, display_name="구")
        google.set_unusable_password()
        google.save()
        inactive = User.objects.create_user(email="gone@example.com", password=PASSWORD, display_name="정")
        inactive.is_active = False
        inactive.save()

        answers = [
            self.confirm("000000", email=EMAIL),
            self.confirm("000000", email=OTHER),  # 숫자를 받은 적 없음
            self.confirm("000000", email="nobody@example.com"),
            self.confirm("000000", email="gone@example.com"),
            self.confirm("000000", email="g.only@example.com"),
        ]
        self.assertEqual({r.status_code for r in answers}, {400})
        self.assertEqual(len({r.content for r in answers}), 1)

    def test_비활성_계정은_받아_둔_숫자로도_바뀌지_않는다(self):
        code = self.issue()
        User.objects.filter(pk=self.user.pk).update(is_active=False)
        self.assertEqual(self.confirm(code).status_code, 400)
        self.assertTrue(self.password_is(self.user, PASSWORD))

    def test_지워진_계정의_숫자는_같은_이메일로_새로_가입한_계정에_안_통한다(self):
        code = self.issue()
        self.user.delete()
        self.assertFalse(PasswordReset.objects.exists())
        newcomer = User.objects.create_user(email=EMAIL, password=OTHER_PW, display_name="새")
        self.assertEqual(self.confirm(code).status_code, 400)
        self.assertTrue(self.password_is(newcomer, OTHER_PW))

    def test_로그인된_다른_계정의_토큰을_실어도_이메일의_계정이_바뀐다(self):
        """인증 머리는 대상과 무관하다. 로그인한 남이 내 숫자 없이 내 계정을 바꾸지는 못한다."""
        theirs = LoginToken.objects.create(user=self.other)
        self.issue()
        res = self.confirm("000000", HTTP_AUTHORIZATION=f"Token {theirs.key}")
        self.assertEqual(res.status_code, 400)
        self.assertTrue(self.password_is(self.user, PASSWORD))
        self.assertTrue(self.password_is(self.other, PASSWORD))


class NoPasswordAccountTest(ResetBase):
    """구글로만 가입한 계정이 어떤 순서로도 첫 비밀번호를 만들지 못하는가."""

    def setUp(self):
        super().setUp()
        self.user.set_unusable_password()
        self.user.save()

    def test_받기_넣기_순서로는_숫자가_없다(self):
        res, sent = self.request()
        self.assertEqual(res.status_code, 202)
        self.assertEqual(re.findall(r"\d{6}", sent.call_args.kwargs["body"]), [])
        self.assertFalse(PasswordReset.objects.exists())
        # 고정한 첫 숫자를 대 봐도 안 된다.
        self.assertEqual(self.confirm("111111").status_code, 400)
        self.user.refresh_from_db()
        self.assertFalse(self.user.has_usable_password())

    def test_대소문자_변형으로_받아도_숫자가_없다(self):
        res, sent = self.request(EMAIL.upper())
        self.assertEqual(res.status_code, 202)
        self.assertNotRegex(sent.call_args.kwargs["body"], r"\d{6}")
        self.assertFalse(PasswordReset.objects.exists())

    def test_비밀번호가_있을_때_받은_숫자는_비밀번호를_지운_뒤_안_통한다(self):
        self.user.set_password(PASSWORD)
        self.user.save()
        code = self.issue()
        self.user.set_unusable_password()
        self.user.save()
        self.assertEqual(self.confirm(code).status_code, 400)
        self.user.refresh_from_db()
        self.assertFalse(self.user.has_usable_password())


@unittest.skipUnless(connection.vendor == "postgresql", "iexact 가 UPPER 일 때만 ſ 가 s 로 찾힌다")
class UnicodeEmailTest(ResetBase):
    def test_ſ_변형은_같은_계정을_찾고_메일은_저장된_주소로(self):
        res, sent = self.request("ſam.ſmith@example.com")
        self.assertEqual(res.status_code, 202)
        sent.assert_called_once()
        self.assertEqual(sent.call_args.kwargs["to"], EMAIL)

    def test_ſ_변형으로_받은_숫자는_원래_주소로_넣어도_된다(self):
        code = self.issue("ſam.smith@example.com")
        self.assertEqual(self.confirm(code, email=EMAIL).status_code, 200)


# ---- 요청 제한 --------------------------------------------------------------------


class RequestThrottleTest(ResetBase):
    def test_이메일당_한도를_대소문자_공백_ſ_변형으로_피하지_못한다(self):
        self.rates(password_reset_email="3/hour")
        variants = [EMAIL, EMAIL.upper(), f"  {EMAIL}  ", "ſam.ſmith@example.com", "SAM.smith@example.com"]
        statuses = [self.request(v)[0].status_code for v in variants]
        self.assertEqual(statuses, [202, 202, 202, 429, 429])

    def test_429_본문은_다른_제한과_같은_detail_한_칸(self):
        self.rates(password_reset_email="1/hour")
        self.request()
        res, sent = self.request()
        self.assertEqual(res.status_code, 429)
        self.assertEqual(list(res.json()), ["detail"])
        self.assertRegex(res.json()["detail"], TOO_MANY)
        self.assertIn("Retry-After", res.headers)
        sent.assert_not_called()

    def test_이메일_한도에_막힌_요청은_전체_통을_채우지_않는다(self):
        self.rates(password_reset_email="3/hour", password_reset_total="4/hour")
        # 전체 통은 메일을 보낼 때만 센다. 그래서 가입된 계정으로 채운다.
        for other in (OTHER, "third@example.com"):
            User.objects.create_user(email=other, password=PASSWORD)
        for _ in range(6):
            self.request(EMAIL)
        # 앞의 3번만 전체 통에 들었으면 한 번 더 들어간다.
        self.assertEqual(self.request(OTHER)[0].status_code, 202)
        self.assertEqual(self.request("third@example.com")[0].status_code, 429)

    def test_전체_한도가_차면_처음_보내는_이메일도_429이고_메일이_없다(self):
        self.rates(password_reset_total="2/hour")
        for other in ("a@example.com", "b@example.com"):
            User.objects.create_user(email=other, password=PASSWORD)
        self.request("a@example.com")
        self.request("b@example.com")
        res, sent = self.request(EMAIL)
        self.assertEqual(res.status_code, 429)
        sent.assert_not_called()
        self.assertFalse(PasswordReset.objects.filter(user=self.user).exists())

    @override_settings(EDGE_CLIENT_IP_TRUSTED=True)
    def test_IP_한도에_막힌_요청은_피해자_이메일_통을_채우지_않는다(self):
        self.rates(password_reset_ip="2/hour", password_reset_email="3/hour")
        attacker = {"HTTP_X_REAL_IP": "203.0.113.7"}
        self.request("a@example.com", **attacker)
        self.request("b@example.com", **attacker)
        for _ in range(5):
            self.assertEqual(self.request(EMAIL, **attacker)[0].status_code, 429)
        owner = {"HTTP_X_REAL_IP": "198.51.100.9"}
        self.assertEqual(self.request(EMAIL, **owner)[0].status_code, 202)

    def test_이메일이_없는_요청은_이메일_통과_전체_통을_세지_않는다(self):
        self.rates(password_reset_email="1/hour", password_reset_total="1/hour")
        for _ in range(3):
            self.client.post(RESET_URL, {}, content_type="application/json")
            self.client.post(RESET_URL, {"email": "   "}, content_type="application/json")
        self.assertEqual(self.request()[0].status_code, 202)


class ConfirmThrottleTest(ResetBase):
    def test_이메일당_넣기_한도는_맞는_숫자도_막고_횟수를_쓰지_않는다(self):
        self.rates(password_reset_confirm_email="3/hour")
        code = self.issue()
        for _ in range(3):
            self.assertEqual(self.confirm("000000").status_code, 400)
        res = self.confirm(code, email=EMAIL.upper())
        self.assertEqual(res.status_code, 429)
        self.assertRegex(res.json()["detail"], TOO_MANY)
        self.assertEqual(PasswordReset.objects.get(user=self.user).attempts, 3)
        self.assertTrue(self.password_is(self.user, PASSWORD))

    @override_settings(EDGE_CLIENT_IP_TRUSTED=True)
    def test_IP_넣기_한도는_이메일을_바꿔도_막고_피해자_통을_채우지_않는다(self):
        self.rates(password_reset_confirm_ip="2/hour", password_reset_confirm_email="3/hour")
        code = self.issue()
        attacker = {"HTTP_X_REAL_IP": "203.0.113.7"}
        self.confirm("000000", email="a@example.com", **attacker)
        self.confirm("000000", email="b@example.com", **attacker)
        for _ in range(4):
            self.assertEqual(self.confirm("000000", **attacker).status_code, 429)
        # IP 에 막힌 시도는 숫자의 횟수도, 이메일 통도 쓰지 않았다.
        self.assertEqual(PasswordReset.objects.get(user=self.user).attempts, 0)
        owner = {"HTTP_X_REAL_IP": "198.51.100.9"}
        self.assertEqual(self.confirm(code, **owner).status_code, 200)


# ---- 다른 변경과 겹칠 때 ----------------------------------------------------------


class InterleavingTest(ResetBase):
    def test_숫자를_받은_뒤_이메일이_바뀌면_옛_주소로는_안_된다(self):
        code = self.issue()
        self.user.email = "moved@example.com"
        self.user.save()
        self.assertEqual(self.confirm(code, email=EMAIL).status_code, 400)
        self.assertTrue(self.password_is(self.user, PASSWORD))


# ---- 정리 명령 ---------------------------------------------------------------------


class CleanupTest(ResetBase):
    def setUp(self):
        super().setUp()
        for target in ("apps.accounts.purge._really_sends", "apps.accounts.mail._really_sends"):
            patcher = mock.patch(target, return_value=True)
            patcher.start()
            self.addCleanup(patcher.stop)
        self.other = User.objects.create_user(email=OTHER, password=PASSWORD, display_name="남")
        self.issue(EMAIL)
        self.issue(OTHER)
        # 하나는 지금 막 죽었고(경계), 하나는 1초 남았다.
        from django.utils import timezone

        now = timezone.now()
        PasswordReset.objects.filter(user=self.user).update(expires_at=now - timedelta(microseconds=1))
        PasswordReset.objects.filter(user=self.other).update(expires_at=now + timedelta(minutes=1))

    def run_cleanup(self, *args) -> str:
        out = StringIO()
        call_command("daily_cleanup", *args, stdout=out)
        return out.getvalue()

    def test_미리보기는_세기만_한다(self):
        out = self.run_cleanup()
        self.assertIn("재설정 숫자 1개", out)
        self.assertEqual(PasswordReset.objects.count(), 2)

    def test_적용하면_죽은_숫자만_지운다(self):
        out = self.run_cleanup("--apply")
        self.assertIn("재설정 숫자 1개", out)
        self.assertEqual(list(PasswordReset.objects.values_list("user_id", flat=True)), [self.other.pk])
        # 살아남은 숫자는 그대로 쓸 수 있다.
        self.assertEqual(self.confirm("111112", email=OTHER).status_code, 200)


# ---- 경합 (PostgreSQL) -------------------------------------------------------------


@unittest.skipUnless(connection.vendor == "postgresql", "행 잠금이 있어야 뜻이 있다")
class ResetRaceTest(TransactionTestCase):
    """같은 숫자를 동시에 넣거나, 틀린 숫자를 동시에 여럿 넣었을 때."""

    def setUp(self):
        cache.clear()
        self.user = User.objects.create_user(email=EMAIL, password=PASSWORD, display_name="주인")
        patcher = mock.patch(RANDBELOW, side_effect=codes_from())
        patcher.start()
        self.addCleanup(patcher.stop)

    def together(self, url, bodies):
        """bodies 를 한꺼번에 보낸다. (body, status) 목록을 돌려준다."""
        barrier = threading.Barrier(len(bodies))
        results = []
        lock = threading.Lock()

        def send(body):
            try:
                barrier.wait(timeout=10)
                res = Client(raise_request_exception=False).post(url, body, content_type="application/json")
                with lock:
                    results.append((body, res.status_code))
            finally:
                connections.close_all()

        threads = [threading.Thread(target=send, args=(b,)) for b in bodies]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join(timeout=30)
        self.assertEqual(len(results), len(bodies), "응답이 다 오지 않았다")
        return results

    def issue(self) -> str:
        with mock.patch(SEND) as sent:
            res = Client().post(RESET_URL, {"email": EMAIL}, content_type="application/json")
        self.assertEqual(res.status_code, 202)
        return mailed_code(sent)

    def body(self, code, pw=NEW_PW):
        return {"email": EMAIL, "code": code, "new_password": pw}

    def test_같은_숫자를_동시에_두번_넣어도_성공은_하나뿐(self):
        code = self.issue()
        results = self.together(CONFIRM_URL, [self.body(code, NEW_PW), self.body(code, OTHER_PW)])
        self.assertEqual(sorted(s for _, s in results), [200, 400])
        winner = next(b["new_password"] for b, s in results if s == 200)
        self.user.refresh_from_db()
        self.assertTrue(self.user.check_password(winner))
        self.assertFalse(PasswordReset.objects.exists())
        # 진 쪽은 토큰을 받지 않았다. 남은 토큰은 이긴 쪽 하나다.
        self.assertEqual(LoginToken.objects.filter(user=self.user).count(), 1)

    def test_틀린_숫자를_동시에_넣으면_횟수가_빠짐없이_쌓인다(self):
        self.issue()
        n = MAX_ATTEMPTS - 1
        results = self.together(CONFIRM_URL, [self.body(f"00000{i}") for i in range(n)])
        self.assertEqual({s for _, s in results}, {400})
        self.assertEqual(PasswordReset.objects.get(user=self.user).attempts, n)

    def test_한도보다_많이_동시에_틀리면_숫자가_죽고_맞는_숫자도_안_된다(self):
        code = self.issue()
        results = self.together(CONFIRM_URL, [self.body(f"00000{i}") for i in range(MAX_ATTEMPTS + 3)])
        self.assertEqual({s for _, s in results}, {400})
        self.assertFalse(PasswordReset.objects.exists())
        res = Client().post(CONFIRM_URL, self.body(code), content_type="application/json")
        self.assertEqual(res.status_code, 400)

    def test_맞는_숫자와_틀린_숫자가_동시에_와도_맞는_쪽은_된다(self):
        code = self.issue()
        bodies = [self.body(code)] + [self.body(f"00000{i}") for i in range(MAX_ATTEMPTS - 1)]
        results = self.together(CONFIRM_URL, bodies)
        self.assertEqual(sorted(s for _, s in results), [200] + [400] * (MAX_ATTEMPTS - 1))
        self.assertTrue(User.objects.get(pk=self.user.pk).check_password(NEW_PW))

    def test_처음_받기를_동시에_두번_해도_500이_없고_뒤_숫자_하나만_산다(self):
        with mock.patch(SEND) as sent:
            results = self.together(RESET_URL, [{"email": EMAIL}, {"email": EMAIL}])
        self.assertEqual([s for _, s in results], [202, 202])
        self.assertEqual(PasswordReset.objects.count(), 1)
        codes = [re.search(r"^(\d{6})$", c.kwargs["body"], re.M).group(1) for c in sent.call_args_list]
        self.assertEqual(len(set(codes)), 2)
        # 남은 행의 대조값에 맞는 숫자는 둘 중 하나뿐이다. 어느 쪽이 이겼는지는 정하지 않는다.
        row = PasswordReset.objects.get(user=self.user)
        live = [c for c in codes if _digest(self.user.pk, c) == row.digest]
        self.assertEqual(len(live), 1)
        res = Client().post(CONFIRM_URL, self.body(live[0]), content_type="application/json")
        self.assertEqual(res.status_code, 200)


# ==== 2026-12-23 바뀐 규칙: 전체 통은 보낼 때만, 관리자 제외, 바뀌면 숫자 지움, 넣기 scope ====

PASSWORD_URL = "/api/accounts/password/"
ADMIN_EMAIL = "boss.sam@example.com"
NOBODY = "nobody.sam@example.com"


def prod_rates() -> dict[str, str]:
    """운영 조건(sys.argv 가 test 가 아님)으로 settings 를 다시 읽은 요청 제한 표(tests.py 와 같은 방법)."""
    import importlib
    import sys

    real_argv = sys.argv
    sys.argv = ["gunicorn"]
    try:
        return dict(importlib.reload(importlib.import_module("config.settings")).REST_FRAMEWORK["DEFAULT_THROTTLE_RATES"])
    finally:
        sys.argv = real_argv
        importlib.reload(importlib.import_module("config.settings"))


class TotalBucketOnlyWhenMailedTest(ResetBase):
    """서비스 전체 통(password_reset_total)은 메일이 실제로 나갈 때만 찬다."""

    def setUp(self):
        super().setUp()
        self.staff = User.objects.create_user(email=ADMIN_EMAIL, password=PASSWORD, display_name="관리")
        User.objects.filter(pk=self.staff.pk).update(is_staff=True)
        self.root = User.objects.create_superuser(email="root.sam@example.com", password=PASSWORD)
        self.other = User.objects.create_user(email=OTHER, password=PASSWORD, display_name="남")
        self.rates(password_reset_total="1/hour")

    def test_없는_이메일_틀린_형식_관리자_비활성은_몇_번을_넣어도_통을_채우지_않는다(self):
        gone = User.objects.create_user(email="gone.sam@example.com", password=PASSWORD, display_name="정지")
        User.objects.filter(pk=gone.pk).update(is_active=False)
        for _ in range(4):
            for email in (NOBODY, ADMIN_EMAIL, ADMIN_EMAIL.upper(), "root.sam@example.com", "gone.sam@example.com"):
                res, sent = self.request(email)
                self.assertEqual(res.status_code, 202, email)
                sent.assert_not_called()
            self.assertEqual(self.request("not-an-email")[0].status_code, 400)
        # 한 칸뿐인 통이 아직 비어 있다.
        res, sent = self.request(EMAIL)
        self.assertEqual(res.status_code, 202)
        sent.assert_called_once()

    def test_통이_차면_가입된_이메일만_429이고_없는_이메일과_관리자는_202(self):
        self.assertEqual(self.request(EMAIL)[1].call_count, 1)
        for email in (NOBODY, ADMIN_EMAIL, "root.sam@example.com"):
            res, sent = self.request(email)
            self.assertEqual(res.status_code, 202, email)
            sent.assert_not_called()
        res, sent = self.request(OTHER)
        self.assertEqual(res.status_code, 429)
        self.assertEqual(list(res.json()), ["detail"])
        self.assertRegex(res.json()["detail"], TOO_MANY)
        self.assertIn("Retry-After", res.headers)
        sent.assert_not_called()
        self.assertFalse(PasswordReset.objects.filter(user=self.other).exists())

    def test_구글_전용_계정의_안내_메일도_통에_든다(self):
        """숫자는 없어도 메일은 나간다. Gmail 한도를 쓰므로 센다."""
        self.other.set_unusable_password()
        self.other.save()
        res, sent = self.request(OTHER)
        self.assertEqual(res.status_code, 202)
        sent.assert_called_once()
        self.assertEqual(self.request(EMAIL)[0].status_code, 429)

    def test_통에_막힌_가입_이메일은_앞서_받은_숫자를_덮지_않는다(self):
        code = self.issue(EMAIL)
        self.assertEqual(self.request(EMAIL)[0].status_code, 429)
        self.assertEqual(self.confirm(code).status_code, 200)

class AdminAccountResetTest(ResetBase):
    """관리자 계정은 받기에서 메일이 없고, 넣기는 맞는 숫자여도 400. 답은 없는 계정과 같다."""

    def make_admin(self, *, staff: bool, superuser: bool):
        user = User.objects.create_user(email=ADMIN_EMAIL, password=PASSWORD, display_name="관리")
        User.objects.filter(pk=user.pk).update(is_staff=staff, is_superuser=superuser)
        return user

    def test_세_가지_관리자_모두_받기에서_메일도_숫자도_없고_답이_없는_계정과_같다(self):
        nobody_res, _ = self.request(NOBODY)
        for staff, superuser in ((True, False), (False, True), (True, True)):
            with self.subTest(staff=staff, superuser=superuser):
                admin = self.make_admin(staff=staff, superuser=superuser)
                for email in (ADMIN_EMAIL, ADMIN_EMAIL.upper(), f"  {ADMIN_EMAIL} "):
                    res, sent = self.request(email)
                    self.assertEqual(res.status_code, nobody_res.status_code)
                    self.assertEqual(res.content, nobody_res.content)
                    sent.assert_not_called()
                self.assertFalse(PasswordReset.objects.filter(user=admin).exists())
                admin.delete()

    def test_일반일_때_받은_숫자는_관리자가_된_뒤_맞아도_400이고_답이_같다(self):
        for staff, superuser in ((True, False), (False, True)):
            with self.subTest(staff=staff, superuser=superuser):
                user = User.objects.create_user(email=ADMIN_EMAIL, password=PASSWORD, display_name="승격")
                code = self.issue(ADMIN_EMAIL)
                User.objects.filter(pk=user.pk).update(is_staff=staff, is_superuser=superuser)
                res = self.confirm(code, email=ADMIN_EMAIL)
                nobody = self.confirm(code, email=NOBODY)
                self.assertEqual(res.status_code, 400)
                self.assertEqual(res.content, nobody.content)
                self.assertTrue(self.password_is(user, PASSWORD))
                self.assertFalse(LoginToken.objects.filter(user=user).exists())
                user.delete()

    def test_표에_숫자를_직접_심어도_관리자는_400(self):
        """받기를 거치지 않고 행이 생겨도(옛 코드, 손으로 넣은 행) 넣기가 따로 막는다."""
        from django.utils import timezone

        admin = User.objects.create_superuser(email=ADMIN_EMAIL, password=PASSWORD)
        PasswordReset.objects.create(
            user=admin, digest=_digest(admin.pk, "424242"), expires_at=timezone.now() + CODE_TTL
        )
        self.assertEqual(self.confirm("424242", email=ADMIN_EMAIL).status_code, 400)
        self.assertTrue(self.password_is(admin, PASSWORD))

class CodeClearedOnCredentialChangeTest(ResetBase):
    """비밀번호나 이메일이 바뀌면(User.save) 받아 둔 숫자가 지워진다. 다른 저장은 숫자를 남긴다."""

    def setUp(self):
        super().setUp()
        self.code = self.issue()
        self.login = LoginToken.objects.create(user=self.user)

    def has_code(self) -> bool:
        return PasswordReset.objects.filter(user=self.user).exists()

    def admin_client(self) -> Client:
        admin = User.objects.create_superuser(email="root.sam@example.com", password=PASSWORD)
        browser = Client()
        browser.force_login(admin)
        return browser

    # -- 지워져야 하는 길 --

    def test_이메일_변경_확인을_누르면_숫자가_지워지고_새_주소로도_안_통한다(self):
        from .email_change import make_token
        from .tests import EMAIL_CHANGE_CONFIRM_URL

        link = make_token(user_id=self.user.pk, current_email=EMAIL, new_email="moved.sam@example.com",
                          device=self.login.device)
        res = self.client.post(EMAIL_CHANGE_CONFIRM_URL, {"token": link}, content_type="application/json",
                               HTTP_AUTHORIZATION=f"Token {self.login.key}")
        self.assertEqual(res.status_code, 200)
        self.assertFalse(self.has_code())
        self.assertEqual(self.confirm(self.code, email="moved.sam@example.com").status_code, 400)
        self.assertEqual(self.confirm(self.code, email=EMAIL).status_code, 400)
        self.assertTrue(self.password_is(self.user, PASSWORD))
        # 확인 흐름은 그대로다. 새 토큰으로 새 주소가 보인다.
        me = self.client.get(ME_URL, HTTP_AUTHORIZATION=f"Token {res.json()['token']}")
        self.assertEqual(me.json()["email"], "moved.sam@example.com")
        # 새 주소로 새로 받은 숫자는 된다.
        self.assertEqual(self.confirm(self.issue("moved.sam@example.com"), email="moved.sam@example.com").status_code, 200)

    def test_비밀번호_변경_API로_바꾸면_숫자가_지워진다(self):
        res = self.client.post(PASSWORD_URL, {"current_password": PASSWORD, "new_password": OTHER_PW},
                               content_type="application/json", HTTP_AUTHORIZATION=f"Token {self.login.key}")
        self.assertEqual(res.status_code, 200)
        self.assertFalse(self.has_code())
        self.assertEqual(self.confirm(self.code).status_code, 400)
        self.assertTrue(self.password_is(self.user, OTHER_PW))

    def test_비밀번호_변경이_틀린_현재_비밀번호로_실패하면_숫자는_남는다(self):
        res = self.client.post(PASSWORD_URL, {"current_password": OTHER_PW, "new_password": NEW_PW},
                               content_type="application/json", HTTP_AUTHORIZATION=f"Token {self.login.key}")
        self.assertEqual(res.status_code, 400)
        self.assertTrue(self.has_code())

    def test_Admin_비밀번호_화면에서_바꾸거나_끄면_숫자가_지워진다(self):
        browser = self.admin_client()
        url = f"/admin/accounts/user/{self.user.pk}/password/"
        given = {"usable_password": "true", "password1": OTHER_PW, "password2": OTHER_PW}
        self.assertEqual(browser.post(url, given).status_code, 302)
        self.assertFalse(self.has_code())
        self.assertEqual(self.confirm(self.code).status_code, 400)
        # 다시 받고 이번엔 비밀번호 로그인을 끈다.
        code = self.issue()
        self.assertEqual(browser.post(url, {"usable_password": "false", "unset-password": "1"}).status_code, 302)
        self.assertFalse(self.has_code())
        self.assertEqual(self.confirm(code).status_code, 400)

    def test_Admin_변경_화면에서_이메일을_바꾸면_숫자가_지워진다(self):
        browser = self.admin_client()
        data = {"email": "moved.sam@example.com", "display_name": self.user.display_name,
                "avatar": "", "google_picture": "", "is_active": "on"}
        res = browser.post(f"/admin/accounts/user/{self.user.pk}/change/", data)
        self.assertEqual(res.status_code, 302, getattr(res, "context", None) and res.context["adminform"].form.errors)
        self.assertFalse(self.has_code())

    # -- 남아야 하는 길 --

    def test_Admin_에서_이름만_바꾸면_숫자는_남는다(self):
        browser = self.admin_client()
        data = {"email": EMAIL, "display_name": "새이름", "avatar": "", "google_picture": "", "is_active": "on"}
        self.assertEqual(browser.post(f"/admin/accounts/user/{self.user.pk}/change/", data).status_code, 302)
        self.assertTrue(self.has_code())
        self.assertEqual(self.confirm(self.code).status_code, 200)

    def test_이름을_바꾸거나_로그인해도_숫자는_남는다(self):
        res = self.client.patch(ME_URL, {"display_name": "바뀐이름"}, content_type="application/json",
                                HTTP_AUTHORIZATION=f"Token {self.login.key}")
        self.assertEqual(res.status_code, 200)
        login = self.client.post(LOGIN_URL, {"email": EMAIL, "password": PASSWORD}, content_type="application/json")
        self.assertEqual(login.status_code, 200)
        self.user.refresh_from_db()
        self.user.save()  # 아무것도 안 바꾼 전체 저장
        self.assertTrue(self.has_code())
        self.assertEqual(self.confirm(self.code).status_code, 200)

    def test_로그인하며_해시를_새로_저장해도_숫자는_남는다(self):
        """Django 를 올려 해시 방식이 바뀐 날의 로그인. 비밀번호는 그대로라 숫자를 지우면 안 된다."""
        before = User.objects.get(pk=self.user.pk).password
        md5_first = ["django.contrib.auth.hashers.MD5PasswordHasher",
                     "django.contrib.auth.hashers.PBKDF2PasswordHasher"]
        with override_settings(PASSWORD_HASHERS=md5_first):
            login = self.client.post(LOGIN_URL, {"email": EMAIL, "password": PASSWORD},
                                     content_type="application/json")
        self.assertEqual(login.status_code, 200)
        self.assertNotEqual(User.objects.get(pk=self.user.pk).password, before, "해시가 다시 저장되지 않아 이 길을 안 탔다")
        self.assertTrue(self.has_code())

    def test_queryset_update_로_바꾼_이메일은_숫자를_못_지우지만_옛_주소로는_안_통한다(self):
        """save 를 거치지 않는 길. 숫자는 남지만 넣기는 이메일로 계정을 다시 찾으므로 옛 주소는 막힌다."""
        User.objects.filter(pk=self.user.pk).update(email="moved.sam@example.com")
        self.assertEqual(self.confirm(self.code, email=EMAIL).status_code, 400)

    # -- 재설정 확인 자신 --

    def test_재설정_성공은_자기_save_가_숫자를_먼저_지워도_200이고_토큰이_쓸만하다(self):
        res = self.confirm(self.code)
        self.assertEqual(res.status_code, 200)
        self.assertFalse(self.has_code())
        me = self.client.get(ME_URL, HTTP_AUTHORIZATION=f"Token {res.json()['token']}")
        self.assertEqual(me.status_code, 200)
        self.assertEqual(self.client.get(ME_URL, HTTP_AUTHORIZATION=f"Token {self.login.key}").status_code, 401)
        # 같은 숫자를 다시 넣으면 400.
        self.assertEqual(self.confirm(self.code, pw=OTHER_PW).status_code, 400)
        self.assertTrue(self.password_is(self.user, NEW_PW))

    def test_새_비밀번호가_검사에서_떨어지면_숫자는_남는다(self):
        self.assertEqual(self.confirm(self.code, pw="1234").status_code, 400)
        self.assertTrue(self.has_code())

class ConfirmEmailScopeTest(ResetBase):
    def test_넣기_이메일_제한의_scope_이름과_운영_값(self):
        from .throttles import PasswordResetConfirmEmailThrottle
        from .views import PasswordResetConfirmView

        self.assertEqual(PasswordResetConfirmEmailThrottle.scope, "password_reset_confirm_email")
        self.assertIn(PasswordResetConfirmEmailThrottle, PasswordResetConfirmView.throttle_classes)
        self.assertEqual(prod_rates()["password_reset_confirm_email"], "5/hour")

    def test_재설정의_모든_scope_가_운영_표에_있다(self):
        """하나라도 빠지면 운영에서만 ImproperlyConfigured 로 500 이 된다(테스트 값은 다 있다)."""
        from . import throttles

        rates = prod_rates()
        scopes = [cls.scope for name, cls in vars(throttles).items()
                  if name.startswith("PasswordReset") and isinstance(cls, type)]
        self.assertGreaterEqual(len(scopes), 5)
        for scope in scopes:
            self.assertIn(scope, rates)

    def test_넣기_6번째에서_429이고_받기_이메일_통과_따로_센다(self):
        self.rates(password_reset_confirm_email="5/hour", password_reset_email="1/hour")
        code = self.issue()  # 받기 통(1/hour)이 찼다
        for _ in range(4):
            self.assertEqual(self.confirm("000000").status_code, 400)
        self.assertEqual(self.confirm(code, pw="1234").status_code, 400)  # 5번째, 비밀번호 탈락
        res = self.confirm(code)
        self.assertEqual(res.status_code, 429)
        self.assertTrue(self.password_is(self.user, PASSWORD))
        # 넣기 통이 찬 것이 받기에 번지지 않고, 받기 통이 찬 것이 넣기에 번지지 않았다(위 4번).
        self.assertEqual(self.request(OTHER)[0].status_code, 202)

# ---- 경합: 숫자 넣기와 계정 저장(User.save 가 숫자를 지운다)이 겹칠 때 (PostgreSQL) ----


def lock_waiters() -> int:
    """이 DB 에서 잠금을 기다리며 멈춰 있는 연결 수."""
    with connection.cursor() as cur:
        cur.execute(
            "SELECT count(*) FROM pg_stat_activity "
            "WHERE datname = current_database() AND wait_event_type = 'Lock'"
        )
        return cur.fetchone()[0]


@unittest.skipUnless(connection.vendor == "postgresql", "행 잠금이 있어야 뜻이 있다")
class CredentialChangeRaceTest(TransactionTestCase):
    """숫자 넣기(A)가 잠금을 쥔 채 check_new_password 에서 멈추고, 그 사이 같은 회원의 계정 저장(B)이
    A 의 잠금에 걸려 멈춘 것을 pg_stat_activity 로 확인한 뒤 A 를 푼다.

    이메일 변경 확인·Admin 저장은 회원 행 -> 숫자 행 순서로 잠근다(User.save 가 숫자를 지운다).
    A 가 숫자 행만 쥐고 있으면 B 는 숫자 행에서 멈추고, 풀린 A 가 회원 행에서 멈춰 교착이 된다.
    A 가 회원 행부터 잠그면(LoginToken.lock_member) B 는 회원 행에서 멈추고 A 가 끝난 뒤 이어 간다.
    "B 가 멈췄다" 를 직접 보고 풀므로 스레드 타이밍에 맡기지 않는다.
    """

    def setUp(self):
        cache.clear()
        self.user = User.objects.create_user(email=EMAIL, password=PASSWORD, display_name="주인")
        self.login = LoginToken.objects.create(user=self.user)
        patcher = mock.patch(RANDBELOW, side_effect=codes_from())
        patcher.start()
        self.addCleanup(patcher.stop)
        with mock.patch(SEND) as sent:
            Client().post(RESET_URL, {"email": EMAIL}, content_type="application/json")
        self.code = mailed_code(sent)

    def race(self, other_call) -> dict[str, object]:
        """{"reset": 상태, "other": 상태} 를 돌려준다. 예외는 repr 로 담는다."""
        from .serializers import check_new_password as real_check

        paused = threading.Event()
        release = threading.Event()

        def check_then_wait(user, pw):
            paused.set()
            release.wait(15)
            return real_check(user, pw)

        results: dict[str, object] = {}

        def run(name, call):
            try:
                results[name] = call().status_code
            except Exception as exc:  # noqa: BLE001
                results[name] = repr(exc)
            finally:
                connections.close_all()

        def reset_call():
            return Client(raise_request_exception=False).post(
                CONFIRM_URL, {"email": EMAIL, "code": self.code, "new_password": NEW_PW},
                content_type="application/json")

        with mock.patch("apps.accounts.views.check_new_password", side_effect=check_then_wait):
            a = threading.Thread(target=run, args=("reset", reset_call))
            a.start()
            self.assertTrue(paused.wait(10), "넣기가 비밀번호 검사까지 오지 못했다")
            b = threading.Thread(target=run, args=("other", other_call))
            b.start()
            for _ in range(200):
                if lock_waiters() or not b.is_alive():
                    break
                threading.Event().wait(0.05)
            blocked = lock_waiters() > 0
            release.set()
            a.join(30)
            b.join(30)
        self.assertTrue(blocked, f"B 가 A 의 잠금에 걸리지 않아 겹침을 만들지 못했다: {results}")
        self.assertEqual(set(results), {"reset", "other"}, results)
        return results

    def email_call(self):
        from .email_change import make_token
        from .tests import EMAIL_CHANGE_CONFIRM_URL

        link = make_token(user_id=self.user.pk, current_email=EMAIL, new_email="moved.sam@example.com",
                          device=self.login.device)
        return lambda: Client(raise_request_exception=False).post(
            EMAIL_CHANGE_CONFIRM_URL, {"token": link}, content_type="application/json")

    def test_이메일_변경_확인과_숫자_넣기가_겹쳐도_둘_다_500이_없다(self):
        results = self.race(self.email_call())
        self.assertEqual(results["reset"], 200, results)
        # 재설정이 그 기기의 로그인을 끊어 링크가 낡았다. 주소는 그대로다.
        self.assertEqual(results["other"], 400, results)
        self.user.refresh_from_db()
        self.assertEqual(self.user.email, EMAIL)
        self.assertTrue(self.user.check_password(NEW_PW))
        self.assertFalse(PasswordReset.objects.exists())

    def test_lock_member_를_빼면_같은_겹침이_교착으로_500이_된다(self):
        """가드 검증. 위 테스트가 반대 순서 잠금을 실제로 만들어 내는지 본다."""
        with mock.patch.object(LoginToken, "lock_member", return_value=None):
            results = self.race(self.email_call())
        self.assertIn(500, results.values(), results)

    def test_Admin_이메일_변경과_숫자_넣기가_겹쳐도_500이_없다(self):
        admin = User.objects.create_superuser(email="root.sam@example.com", password=PASSWORD)
        browser = Client(raise_request_exception=False)
        browser.force_login(admin)
        data = {"email": "moved.sam@example.com", "display_name": "주인", "avatar": "",
                "google_picture": "", "is_active": "on"}
        results = self.race(lambda: browser.post(f"/admin/accounts/user/{self.user.pk}/change/", data))
        self.assertEqual(results, {"reset": 200, "other": 302}, results)
        # Admin 이 나중에 저장했다. 바뀐 주소가 남고, 숫자는 이미 쓰였다.
        self.user.refresh_from_db()
        self.assertEqual(self.user.email, "moved.sam@example.com")
        self.assertFalse(PasswordReset.objects.exists())

    def test_비밀번호_변경_API와_숫자_넣기가_겹쳐도_500이_없다(self):
        call = lambda: Client(raise_request_exception=False).post(  # noqa: E731
            PASSWORD_URL, {"current_password": PASSWORD, "new_password": OTHER_PW},
            content_type="application/json", HTTP_AUTHORIZATION=f"Token {self.login.key}")
        results = self.race(call)
        self.assertNotIn(500, results.values(), results)
        self.assertEqual(results["reset"], 200, results)
        self.assertFalse(PasswordReset.objects.exists())
