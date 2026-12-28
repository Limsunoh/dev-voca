"""공부 알림의 경계와 남용을 따로 본다.

tests.py 가 "이렇게 쓰면 이렇게 된다" 를 본다면, 여기는 다른 계정의 줄을 건드리거나 날짜
경계·로그인 종료·FCM 응답이 어긋날 때 무너지지 않는지를 본다. 시각은 모두 고정한다
(send_due 에 now 를 넘긴다). 구글로는 아무것도 보내지 않는다. FCM 은 httpx.MockTransport,
토큰 교환은 urllib3 PoolManager 를 흉내 낸다.
"""

from __future__ import annotations

import json
import uuid
from collections.abc import Callable
from datetime import UTC, date, datetime, timedelta
from io import StringIO
from types import SimpleNamespace
from unittest import mock

import httpx
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import rsa
from django.core.management import CommandError, call_command
from django.test import TestCase

from apps.accounts.models import LoginToken
from apps.learning.models import DailyScore, DailyStudy, ReviewState
from apps.vocab.models import Word

from . import fcm, reminders
from .models import PushDevice
from .tests import AT_20, AT_22, TODAY, TOKEN_URL, URL, FakeSender, finish_daily, make_user, scored

# KST 2026-12-28 23:00 / 2026-12-29 00:00 / 2026-12-29 06:00
AT_23 = datetime(2026, 12, 28, 14, 0, tzinfo=UTC)
AT_MIDNIGHT = datetime(2026, 12, 28, 15, 0, tzinfo=UTC)
AT_6_NEXT = datetime(2026, 12, 28, 21, 0, tzinfo=UTC)
TOMORROW = date(2026, 12, 29)


def mark(what: str) -> str:
    """비밀값 자리에 넣는 무작위 글자. 소스에 비밀값처럼 생긴 글자를 두지 않는다(GitGuardian)."""
    return f"{what}-{uuid.uuid4().hex}"


def auth(login: LoginToken) -> dict:
    return {"HTTP_AUTHORIZATION": f"Token {login.key}"}


class ApiAbuseTest(TestCase):
    """한 로그인이 자기 줄만 다루는가, 잘못된 값이 400 으로 끝나는가."""

    def setUp(self):
        self.alice = make_user("alice")
        self.alice_phone = LoginToken.objects.create(user=self.alice)
        self.bob = make_user("bob")
        self.bob_phone = LoginToken.objects.create(user=self.bob)

    def put(self, login, body, url=URL):
        return self.client.put(url, body, content_type="application/json", **auth(login))

    def test_anonymous_gets_401_on_every_method(self):
        """로그인 없이 부르면 GET·PUT·DELETE·토큰 PUT 모두 401 이고 줄이 안 생긴다."""
        body = {"token": "fcm-a", "hour": 20}
        for res in (
            self.client.get(URL),
            self.client.put(URL, body, content_type="application/json"),
            self.client.delete(URL),
            self.client.put(TOKEN_URL, {"token": "fcm-a"}, content_type="application/json"),
        ):
            self.assertEqual(res.status_code, 401)
        self.assertFalse(PushDevice.objects.exists())

    def test_bad_login_token_is_401(self):
        res = self.client.get(URL, HTTP_AUTHORIZATION=f"Token {mark('nope')}")
        self.assertEqual(res.status_code, 401)

    def test_session_login_is_403_on_every_method(self):
        """관리자든 일반 회원이든 세션 로그인에는 폰(device)이 없다. 어떤 메서드도 줄을 못 만든다."""
        admin = make_user("admin")
        admin.is_staff = admin.is_superuser = True
        admin.save()
        for who in (admin, self.alice):
            self.client.force_login(who)
            self.assertEqual(self.client.get(URL).status_code, 403)
            res = self.client.put(
                URL, {"token": "fcm-s", "hour": 20}, content_type="application/json"
            )
            self.assertEqual(res.status_code, 403)
            res = self.client.put(TOKEN_URL, {"token": "fcm-s"}, content_type="application/json")
            self.assertEqual(res.status_code, 403)
            self.assertEqual(self.client.delete(URL).status_code, 403)
            self.client.logout()
        self.assertFalse(PushDevice.objects.exists())

    def test_session_403_does_not_delete_existing_row(self):
        """세션으로 DELETE 해도 그 계정 폰의 줄은 남는다."""
        self.put(self.alice_phone, {"token": "fcm-a", "hour": 20})
        self.client.force_login(self.alice)
        self.assertEqual(self.client.delete(URL).status_code, 403)
        self.assertTrue(PushDevice.objects.filter(user=self.alice).exists())

    def test_delete_and_get_touch_only_own_login(self):
        """bob 의 DELETE·GET 은 alice 의 줄을 보지도 지우지도 않는다. 같은 계정 다른 폰도 마찬가지."""
        self.put(self.alice_phone, {"token": "fcm-a", "hour": 20})
        self.assertEqual(self.client.get(URL, **auth(self.bob_phone)).json(), {"hour": None})
        self.assertEqual(self.client.delete(URL, **auth(self.bob_phone)).status_code, 204)

        alice_tablet = LoginToken.objects.create(user=self.alice)
        self.assertEqual(self.client.delete(URL, **auth(alice_tablet)).status_code, 204)
        self.assertEqual(PushDevice.objects.get().device, self.alice_phone.device)

    def test_token_refresh_without_own_row_cannot_remove_others(self):
        """알림을 안 켠 bob 이 alice 의 FCM 토큰을 토큰 갱신으로 보내도 alice 의 줄은 그대로다."""
        self.put(self.alice_phone, {"token": "fcm-a", "hour": 20})
        res = self.put(self.bob_phone, {"token": "fcm-a"}, url=TOKEN_URL)
        self.assertEqual((res.status_code, res.json()), (200, {"hour": None}))
        row = PushDevice.objects.get()
        self.assertEqual((row.user_id, row.token), (self.alice.pk, "fcm-a"))

    def test_token_refresh_takes_over_same_token_without_500(self):
        """bob 이 알림을 켠 뒤 같은 폰 토큰으로 갱신하면 unique 에 걸리지 않고 앞 줄이 지워진다."""
        self.put(self.alice_phone, {"token": "fcm-a", "hour": 20})
        self.put(self.bob_phone, {"token": "fcm-b", "hour": 9})
        res = self.put(self.bob_phone, {"token": "fcm-a"}, url=TOKEN_URL)
        self.assertEqual((res.status_code, res.json()), (200, {"hour": 9}))
        self.assertEqual(
            list(PushDevice.objects.values_list("user", "token", "hour")),
            [(self.bob.pk, "fcm-a", 9)],
        )

    def test_same_account_relogin_on_same_phone_moves_row(self):
        """같은 폰에서 다시 로그인(새 device)해 같은 토큰으로 켜면 줄이 하나로 남는다."""
        self.put(self.alice_phone, {"token": "fcm-a", "hour": 20})
        relogin = LoginToken.objects.create(user=self.alice)
        self.assertEqual(self.put(relogin, {"token": "fcm-a", "hour": 7}).status_code, 200)
        row = PushDevice.objects.get()
        self.assertEqual((row.device, row.hour), (relogin.device, 7))

    def test_invalid_values_are_400_and_write_nothing(self):
        too_long = "t" * 513
        cases = [
            {"token": "fcm-a", "hour": 5},
            {"token": "fcm-a", "hour": 24},
            {"token": "fcm-a", "hour": -1},
            {"token": "fcm-a", "hour": 0},
            {"token": "fcm-a", "hour": "abc"},
            {"token": "fcm-a", "hour": 20.5},
            {"token": "fcm-a", "hour": True},
            {"token": "fcm-a", "hour": 10**30},
            {"token": "fcm-a", "hour": [20]},
            {"token": "fcm-a"},
            {"hour": 20},
            {"token": "", "hour": 20},
            {"token": "   ", "hour": 20},
            {"token": None, "hour": 20},
            {"token": too_long, "hour": 20},
            {"token": "fcm\x00a", "hour": 20},
            {"token": {"a": 1}, "hour": 20},
        ]
        for body in cases:
            with self.subTest(body=str(body)[:60]):
                self.assertEqual(self.put(self.alice_phone, body).status_code, 400)
        for body in ({"token": ""}, {"token": "  "}, {"token": too_long}, {}, {"token": "a\x00"}):
            with self.subTest(token_url=str(body)[:60]):
                self.assertEqual(self.put(self.alice_phone, body, url=TOKEN_URL).status_code, 400)
        self.assertFalse(PushDevice.objects.exists())

    def test_non_object_body_is_400(self):
        for raw in ("[1, 2]", '"x"', "null", "{bad json"):
            with self.subTest(raw=raw):
                res = self.client.put(
                    URL, raw, content_type="application/json", **auth(self.alice_phone)
                )
                self.assertEqual(res.status_code, 400)

    def test_edge_values_accepted(self):
        """6시·23시, 512자 토큰, 숫자 문자열 시각은 받는다. 응답 hour 는 정수다."""
        self.assertEqual(
            self.put(self.alice_phone, {"token": "t" * 512, "hour": 6}).json(), {"hour": 6}
        )
        self.assertEqual(
            self.put(self.alice_phone, {"token": "t" * 512, "hour": "23"}).json(), {"hour": 23}
        )
        self.assertEqual(PushDevice.objects.get().hour, 23)

    def test_invalid_refresh_keeps_old_token(self):
        self.put(self.alice_phone, {"token": "fcm-a", "hour": 20})
        self.assertEqual(self.put(self.alice_phone, {"token": ""}, url=TOKEN_URL).status_code, 400)
        self.assertEqual(PushDevice.objects.get().token, "fcm-a")

    def test_post_is_405(self):
        res = self.client.post(
            URL,
            {"token": "x", "hour": 20},
            content_type="application/json",
            **auth(self.alice_phone),
        )
        self.assertEqual(res.status_code, 405)

    def test_expired_login_cannot_call_api(self):
        LoginToken.objects.filter(pk=self.alice_phone.pk).update(
            created=self.alice_phone.created - LoginToken.LIFETIME - timedelta(minutes=1)
        )
        self.assertEqual(
            self.put(self.alice_phone, {"token": "fcm-a", "hour": 20}).status_code, 401
        )

    def test_changing_hour_after_reminder_does_not_resend_today(self):
        """20시에 받고 21시로 바꿔도 그날은 다시 안 온다(reminded_on 이 PUT 에 지워지지 않는다)."""
        self.put(self.alice_phone, {"token": "fcm-a", "hour": 20})
        # API 로그인 토큰은 실제 지금 시각에 만들어져 AT_20 기준으로도 살아 있다.
        sender = FakeSender()
        reminders.send_due(sender, AT_20)
        self.assertEqual(len(sender.sent), 1)
        self.put(self.alice_phone, {"token": "fcm-a", "hour": 21})
        reminders.send_due(sender, AT_20 + timedelta(hours=1))
        self.assertEqual(len(sender.sent), 1)
        self.assertEqual(PushDevice.objects.get().reminded_on, TODAY)


class SendDueBoundaryTest(TestCase):
    """KST 날짜 경계, 시각 경계, 두 번 돌기, 로그인 종료."""

    def setUp(self):
        self.user = make_user("a")
        self.login = LoginToken.objects.create(user=self.user)
        # 시각을 AT_* 로 고정하므로 로그인 발급 시각도 그쪽에 맞춘다.
        LoginToken.objects.filter(pk=self.login.pk).update(created=AT_20 - timedelta(days=1))

    def device(
        self, hour: int, token: str = "fcm-1", login: LoginToken | None = None
    ) -> PushDevice:
        login = login or self.login
        return PushDevice.objects.create(
            user=login.user, device=login.device, token=token, hour=hour
        )

    def new_login(self) -> LoginToken:
        login = LoginToken.objects.create(user=self.user)
        LoginToken.objects.filter(pk=login.pk).update(created=AT_20 - timedelta(days=1))
        return login

    def test_utc_1500_is_kst_midnight_and_sends_nothing(self):
        for hour in range(6, 24):
            self.device(hour, token=f"fcm-{hour}", login=self.new_login())
        sender = FakeSender()
        reminders.send_due(sender, AT_MIDNIGHT)
        self.assertEqual(sender.sent, [])
        self.assertEqual(reminders.sweep(AT_MIDNIGHT), 0)
        self.assertFalse(PushDevice.objects.exclude(reminded_on=None).exists())

    def test_6_and_23_fire_at_their_kst_hour(self):
        self.device(6, token="fcm-6")
        self.device(23, token="fcm-23", login=self.new_login())
        sender = FakeSender()
        reminders.send_due(sender, AT_23)
        reminders.send_due(sender, AT_6_NEXT)
        self.assertEqual([t for t, _, _ in sender.sent], ["fcm-23", "fcm-6"])
        rows = dict(PushDevice.objects.values_list("token", "reminded_on"))
        self.assertEqual(rows, {"fcm-23": TODAY, "fcm-6": TOMORROW})

    def test_streak_uses_kst_date_after_utc_midnight_rollover(self):
        """KST 29일 6시(UTC 는 아직 28일)에는 28일이 '어제' 다. UTC 날짜로 세면 오늘 한 것으로 본다."""
        scored(self.user, 0, 1)  # 12-28, 12-27
        self.device(6)
        sender = FakeSender()
        reminders.send_due(sender, AT_6_NEXT)
        self.assertIn("2일 연속", sender.sent[0][1])

    def test_23_next_day_sends_again(self):
        self.device(23)
        sender = FakeSender()
        reminders.send_due(sender, AT_23)
        reminders.send_due(sender, AT_23 + timedelta(minutes=59))
        reminders.send_due(sender, AT_23 + timedelta(days=1))
        self.assertEqual(len(sender.sent), 2)

    def test_22_device_gets_one_note_not_rescue_too(self):
        scored(self.user, 1, 2)
        self.device(22)
        sender = FakeSender()
        reminders.send_due(sender, AT_22)
        reminders.send_due(sender, AT_22 + timedelta(minutes=30))
        self.assertEqual(len(sender.sent), 1)
        self.assertIn("2일 연속", sender.sent[0][2])
        self.assertIsNone(PushDevice.objects.get().rescued_on)

    def test_23_device_gets_no_rescue_at_22(self):
        scored(self.user, 1, 2)
        self.device(23)
        sender = FakeSender()
        reminders.send_due(sender, AT_22)
        self.assertEqual(sender.sent, [])

    def test_rescue_twice_at_22_sends_once(self):
        scored(self.user, 1, 2)
        self.device(20)
        sender = FakeSender()
        reminders.send_due(sender, AT_20)
        reminders.send_due(sender, AT_22)
        reminders.send_due(sender, AT_22 + timedelta(minutes=1))
        # 문구는 바뀔 수 있어 고르는 함수가 낸 제목과 맞춘다.
        expected = [
            reminders.note_for(self.user.pk, TODAY, 20).title,
            reminders.evening_for(self.user.pk, TODAY).title,
        ]
        self.assertEqual([title for _, title, _ in sender.sent], expected)

    def test_rescue_skipped_after_scoring_today(self):
        scored(self.user, 1, 2)
        self.device(20)
        sender = FakeSender()
        reminders.send_due(sender, AT_20)
        scored(self.user, 0)
        counts = reminders.send_due(sender, AT_22)
        self.assertEqual((len(sender.sent), counts["skipped"]), (1, 1))

    def test_overlapping_runs_send_each_row_once(self):
        """첫 실행이 보내는 도중 같은 시각의 두 번째 실행이 끼어들어도 기기마다 한 번만 간다."""
        for n in range(4):
            self.device(20, token=f"fcm-{n}", login=self.new_login())
        inner = FakeSender()

        class Interrupting(FakeSender):
            def send(self, token, title, body):
                if not self.sent:
                    reminders.send_due(inner, AT_20 + timedelta(seconds=1))
                return super().send(token, title, body)

        outer = Interrupting()
        reminders.send_due(outer, AT_20)
        tokens = [t for t, _, _ in outer.sent + inner.sent]
        self.assertEqual(sorted(tokens), ["fcm-0", "fcm-1", "fcm-2", "fcm-3"])

    def test_failed_send_is_not_retried_same_day(self):
        """실패해도 그날 처리한 것으로 적힌다. 다시 돌려도 같은 날 두 번 시도하지 않는다."""
        self.device(20)
        reminders.send_due(FakeSender(fcm.FAILED), AT_20)
        sender = FakeSender()
        reminders.send_due(sender, AT_20 + timedelta(minutes=10))
        self.assertEqual(sender.sent, [])

    def test_logout_end_login_sweeps_only_that_login(self):
        other = self.new_login()
        self.device(20)
        self.device(20, token="fcm-other", login=other)
        LoginToken.end_login(self.user.pk, self.login.device)
        sender = FakeSender()
        reminders.send_due(sender, AT_20)
        self.assertEqual([t for t, _, _ in sender.sent], ["fcm-other"])
        self.assertEqual(reminders.sweep(AT_20), 1)
        self.assertEqual(PushDevice.objects.get().token, "fcm-other")

    def test_password_change_end_all_sweeps_every_login(self):
        self.device(20)
        other = LoginToken.objects.create(user=self.user)
        self.device(20, token="fcm-other", login=other)
        self.user.set_password(mark("pw"))
        self.user.save()
        self.assertFalse(LoginToken.objects.filter(user=self.user).exists())
        sender = FakeSender()
        reminders.send_due(sender, AT_20)
        self.assertEqual(sender.sent, [])
        self.assertEqual(reminders.sweep(AT_20), 2)

    def test_lifetime_boundary(self):
        """발급 정확히 30일은 살아 있고(인증과 같은 규칙), 1마이크로초 더 지나면 지운다."""
        self.device(20)
        LoginToken.objects.filter(pk=self.login.pk).update(created=AT_20 - LoginToken.LIFETIME)
        self.assertEqual(reminders.sweep(AT_20), 0)
        sender = FakeSender()
        reminders.send_due(sender, AT_20)
        self.assertEqual(len(sender.sent), 1)

        PushDevice.objects.update(reminded_on=None)
        LoginToken.objects.filter(pk=self.login.pk).update(
            created=AT_20 - LoginToken.LIFETIME - timedelta(microseconds=1)
        )
        sender = FakeSender()
        reminders.send_due(sender, AT_20)
        self.assertEqual(sender.sent, [])
        self.assertEqual(reminders.sweep(AT_20), 1)

    def test_renewed_login_keeps_device_alive(self):
        """renew 로 토큰이 바뀐 로그인: 처음 토큰이 30일을 넘겨도 같은 device 의 새 토큰이 있으면 산다."""
        old = LoginToken.objects.create(user=self.user)
        # renew 는 원문(key)으로 다음 토큰을 계산한다. create 가 돌려준 객체에 원문이 있다.
        old.created -= timedelta(days=2)
        LoginToken.objects.filter(pk=old.pk).update(created=old.created)
        new = old.renew()
        self.assertNotEqual(new.pk, old.pk)
        self.assertEqual(new.device, old.device)

        # 시각을 AT_20 에 맞춘다. 처음 토큰은 만료, 이어 받은 토큰은 하루 전.
        LoginToken.objects.filter(pk=old.pk).update(
            created=AT_20 - LoginToken.LIFETIME - timedelta(days=1)
        )
        LoginToken.objects.filter(pk=new.pk).update(created=AT_20 - timedelta(days=1))
        self.device(20, token="fcm-renewed", login=new)
        self.assertEqual(reminders.sweep(AT_20), 0)
        sender = FakeSender()
        reminders.send_due(sender, AT_20)
        self.assertEqual([t for t, _, _ in sender.sent], ["fcm-renewed"])

    def test_inactive_account_gets_nothing_and_is_swept(self):
        self.device(20)
        type(self.user).objects.filter(pk=self.user.pk).update(is_active=False)
        sender = FakeSender()
        reminders.send_due(sender, AT_20)
        self.assertEqual(sender.sent, [])
        self.assertEqual(reminders.sweep(AT_20), 1)

    def test_gone_keeps_row_if_app_wrote_new_token_meanwhile(self):
        """보내는 사이 앱이 새 토큰을 적었으면 GONE 이 와도 그 줄은 남는다."""
        self.device(20)

        class SwapThenGone(FakeSender):
            def send(self, token, title, body):
                PushDevice.objects.update(token="fcm-fresh")
                return super().send(token, title, body)

        reminders.send_due(SwapThenGone(fcm.GONE), AT_20)
        self.assertEqual(PushDevice.objects.get().token, "fcm-fresh")

    def test_account_delete_cascades(self):
        self.device(20)
        self.user.delete()
        self.assertFalse(PushDevice.objects.exists())
        self.assertEqual(reminders.send_due(FakeSender(), AT_20)["sent"], 0)

    def test_gone_on_rescue_deletes_row(self):
        scored(self.user, 1, 2)
        self.device(20)
        reminders.send_due(FakeSender(), AT_20)
        counts = reminders.send_due(FakeSender(fcm.GONE), AT_22)
        self.assertEqual(counts["gone"], 1)
        self.assertFalse(PushDevice.objects.exists())


class StreakTest(TestCase):
    def setUp(self):
        self.user = make_user("a")

    def day(self, days_ago: int, best: int | None, daily: int = 0) -> None:
        DailyScore.objects.create(
            user=self.user,
            day=TODAY - timedelta(days=days_ago),
            best_free_score=best,
            daily_study_score=daily,
        )

    def test_zero_or_negative_total_breaks_streak(self):
        self.day(1, 5)
        self.day(2, None, 0)  # 행만 있고 점수 없음
        self.day(3, 5)
        self.assertEqual(reminders._streak(self.user.pk, TODAY), (False, 1))

    def test_negative_free_plus_daily_above_zero_counts(self):
        self.day(1, -5, 10)
        self.day(2, -5, 6)
        self.assertEqual(reminders._streak(self.user.pk, TODAY), (False, 2))
        self.assertIn("2일 연속", reminders.note_for(self.user.pk, TODAY, 8).title)

    def test_exactly_zero_total_is_not_scored(self):
        self.day(0, -10, 10)
        self.day(1, 3)
        self.day(2, 3)
        self.assertEqual(reminders._streak(self.user.pk, TODAY), (False, 2))
        self.assertIsNotNone(reminders.evening_for(self.user.pk, TODAY))

    def test_negative_today_does_not_count_as_scored(self):
        self.day(0, -3)
        self.day(1, 3)
        self.day(2, 3)
        self.assertIn("2일 연속", reminders.evening_for(self.user.pk, TODAY).body)

    def test_scored_today_suppresses_streak_and_rescue(self):
        self.day(0, 1)
        self.day(1, 3)
        self.day(2, 3)
        self.assertEqual(reminders._streak(self.user.pk, TODAY), (True, 2))
        self.assertIsNone(reminders.evening_for(self.user.pk, TODAY))
        self.assertNotIn("연속", reminders.note_for(self.user.pk, TODAY, 8).title)

    def test_future_rows_ignored(self):
        self.day(-1, 5)
        self.day(1, 5)
        self.day(2, 5)
        self.assertEqual(reminders._streak(self.user.pk, TODAY), (False, 2))

    def test_streak_over_400_days_stops_at_400(self):
        DailyScore.objects.bulk_create(
            DailyScore(user=self.user, day=TODAY - timedelta(days=n), best_free_score=1)
            for n in range(1, 451)
        )
        self.assertEqual(reminders._streak(self.user.pk, TODAY), (False, 400))
        self.assertIn("400일 연속", reminders.note_for(self.user.pk, TODAY, 8).title)

    def test_other_users_scores_do_not_count(self):
        other = make_user("b")
        scored(other, 1, 2, 3)
        self.assertEqual(reminders._streak(self.user.pk, TODAY), (False, 0))

    def test_review_note_counts_only_reviewed_items(self):
        """복습 알림의 개수는 검수된 단어만 센다. 검수 안 된 단어 25개는 '복습 25개' 가 되면 안 된다."""
        finish_daily(self.user)
        hidden = [Word(term=f"hidden{i}", meaning="m", category="git") for i in range(25)]
        Word.objects.bulk_create(hidden)
        ReviewState.objects.bulk_create(
            ReviewState(user=self.user, target_type="word", target_id=w.pk, is_wrong=True)
            for w in Word.objects.filter(term__startswith="hidden")
        )
        self.assertIsNone(reminders.evening_for(self.user.pk, TODAY))

        Word.objects.filter(term__startswith="hidden").update(is_reviewed=True)
        self.assertIn("25개", reminders.evening_for(self.user.pk, TODAY).body)


# ---------------------------------------------------------------------------
# fcm.Sender: 구글 대신 흉내 낸 응답
# ---------------------------------------------------------------------------

_RSA_PEM: str | None = None


def service_account_json(**override) -> str:
    """시험용 RSA 키로 서비스 계정 JSON 을 꾸민다. 키는 실행할 때 만든다."""
    global _RSA_PEM
    if _RSA_PEM is None:
        key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
        _RSA_PEM = key.private_bytes(
            serialization.Encoding.PEM,
            serialization.PrivateFormat.PKCS8,
            serialization.NoEncryption(),
        ).decode()
    info = {
        "type": "service_account",
        "project_id": "devvoca-test",
        "private_key_id": mark("kid"),
        "private_key": _RSA_PEM,
        "client_email": "push@devvoca-test.iam.gserviceaccount.com",
        "client_id": "1",
        "token_uri": "https://oauth2.example.invalid/token",
    }
    info.update(override)
    return json.dumps(info)


class FakePool:
    """google-auth 가 토큰을 받으러 부르는 urllib3 PoolManager 흉내."""

    def __init__(self, status=200, data=None, error: Exception | None = None):
        self.status = status
        self.data = data
        self.error = error
        self.calls: list[tuple[str, str]] = []

    def __call__(self, *args, **kwargs):
        return self

    def request(self, method, url, body=None, headers=None, **kwargs):
        self.calls.append((method, url))
        if self.error:
            raise self.error
        return SimpleNamespace(status=self.status, headers={}, data=self.data)


class SenderTest(TestCase):
    def setUp(self):
        self.access = mark("access")
        self.pool = FakePool(
            data=json.dumps({"access_token": self.access, "expires_in": 3600}).encode()
        )
        self.requests: list[httpx.Request] = []
        self.reply = lambda request: httpx.Response(200, json={"name": "projects/x/messages/1"})
        real_client = httpx.Client

        def handler(request):
            self.requests.append(request)
            return self.reply(request)

        def client(**kwargs):
            return real_client(transport=httpx.MockTransport(handler), **kwargs)

        for patcher in (
            mock.patch.object(fcm.urllib3, "PoolManager", self.pool),
            mock.patch.object(fcm.httpx, "Client", side_effect=client),
            self.settings(FCM_SERVICE_ACCOUNT_JSON=service_account_json()),
        ):
            patcher.enable() if hasattr(patcher, "enable") else patcher.start()
            self.addCleanup(patcher.disable if hasattr(patcher, "disable") else patcher.stop)

    def send(self, reply) -> str:
        self.reply = reply
        with fcm.Sender() as sender:
            return sender.send("fcm-device", "제목", "본문")

    @staticmethod
    def error(
        status: int, code: str = "", status_name: str = ""
    ) -> Callable[[httpx.Request], httpx.Response]:
        detail = (
            [{"@type": "type.googleapis.com/google.firebase.fcm.v1.FcmError", "errorCode": code}]
            if code
            else []
        )
        body = {"error": {"code": status, "status": status_name, "details": detail}}
        return lambda request: httpx.Response(status, json=body)

    def test_200_is_sent_and_request_is_well_formed(self):
        self.assertEqual(self.send(lambda r: httpx.Response(200, json={})), fcm.SENT)
        self.assertEqual(len(self.pool.calls), 1)  # 토큰 교환 한 번
        req = self.requests[0]
        self.assertEqual(
            str(req.url), "https://fcm.googleapis.com/v1/projects/devvoca-test/messages:send"
        )
        self.assertEqual(req.headers["authorization"], f"Bearer {self.access}")
        message = json.loads(req.content)["message"]
        self.assertEqual(message["token"], "fcm-device")
        self.assertEqual(message["notification"], {"title": "제목", "body": "본문"})
        self.assertEqual(message["android"]["ttl"], fcm.TTL)
        self.assertEqual(message["android"]["notification"]["channel_id"], fcm.CHANNEL_ID)

    def test_404_unregistered_is_gone(self):
        self.assertEqual(self.send(self.error(404, "UNREGISTERED", "NOT_FOUND")), fcm.GONE)

    def test_403_sender_id_mismatch_is_failed_not_gone(self):
        """다른 프로젝트의 토큰 하나. 지우지도, 발송 전체를 멈추지도 않는다.

        회원 누구나 넣을 수 있는 토큰이라 Sentry 로 가는 ERROR 를 남기지 않는다.
        """
        with self.assertLogs("apps.push.fcm", "WARNING") as logs:
            self.assertEqual(
                self.send(self.error(403, "SENDER_ID_MISMATCH", "PERMISSION_DENIED")), fcm.FAILED
            )
        self.assertEqual({r.levelname for r in logs.records}, {"WARNING"})

    def test_401_and_403_fail_alone(self):
        for reply in (
            self.error(401, "", "UNAUTHENTICATED"),
            self.error(403, "", "PERMISSION_DENIED"),
        ):
            # 토큰 탓일 수 없는 거절이라 Sentry 로 가는 ERROR 를 남긴다.
            with self.subTest(), self.assertLogs("apps.push.fcm", "ERROR"):
                self.assertEqual(self.send(reply), fcm.FAILED)

    def test_403_without_json_body_fails_alone(self):
        self.assertEqual(
            self.send(lambda r: httpx.Response(403, text="<html>forbidden</html>")), fcm.FAILED
        )

    def test_400_500_429_and_404_without_code_are_failed_not_gone(self):
        for reply in (
            self.error(400, "INVALID_ARGUMENT", "INVALID_ARGUMENT"),
            self.error(500, "INTERNAL", "INTERNAL"),
            self.error(429, "QUOTA_EXCEEDED", "RESOURCE_EXHAUSTED"),
            self.error(404, "", "NOT_FOUND"),
            lambda r: httpx.Response(502, text="bad gateway"),
            lambda r: httpx.Response(503, content=b"\xff\xfe"),
        ):
            with self.subTest(), self.assertLogs("apps.push.fcm", "WARNING"):
                self.assertEqual(self.send(reply), fcm.FAILED)

    def test_network_errors_are_failed(self):
        def boom(exc_type):
            def reply(request):
                raise exc_type("down", request=request)

            return reply

        for exc_type in (httpx.ConnectError, httpx.ReadTimeout, httpx.RemoteProtocolError):
            with self.subTest(exc=exc_type.__name__), self.assertLogs("apps.push.fcm", "WARNING"):
                self.assertEqual(self.send(boom(exc_type)), fcm.FAILED)

    def test_logs_never_contain_device_token(self):
        with self.assertLogs("apps.push.fcm", "WARNING") as logs:
            self.send(self.error(500, "INTERNAL", "INTERNAL"))
            self.send(
                lambda r: (_ for _ in ()).throw(httpx.ConnectError("x fcm-device", request=r))
            )
        self.assertNotIn("fcm-device", "\n".join(logs.output))

    def test_token_exchange_rejected_is_auth_error(self):
        self.pool.status = 400
        self.pool.data = json.dumps(
            {"error": "invalid_grant", "error_description": "Invalid JWT"}
        ).encode()
        with self.assertRaises(fcm.FcmAuthError):
            fcm.Sender()
        self.assertEqual(self.requests, [])

    def test_token_exchange_network_error_is_unavailable(self):
        import urllib3

        self.pool.error = urllib3.exceptions.NewConnectionError(None, "down")
        with self.assertRaises(fcm.FcmUnavailable):
            fcm.Sender()

    def test_broken_key_is_not_configured(self):
        for override in ({"private_key": "not a pem"}, {"private_key": None}):
            with self.subTest(override=list(override)):
                with self.settings(FCM_SERVICE_ACCOUNT_JSON=service_account_json(**override)):
                    with self.assertRaises(fcm.FcmNotConfigured) as ctx:
                        fcm.Sender()
                self.assertNotIn("PRIVATE KEY", str(ctx.exception))
        info = json.loads(service_account_json())
        del info["project_id"]
        with (
            self.settings(FCM_SERVICE_ACCOUNT_JSON=json.dumps(info)),
            self.assertRaises(fcm.FcmNotConfigured),
        ):
            fcm.Sender()

    def test_error_messages_do_not_carry_key(self):
        self.pool.status = 400
        self.pool.data = b'{"error": "invalid_grant"}'
        with self.assertRaises(fcm.FcmAuthError) as ctx:
            fcm.Sender()
        self.assertNotIn("PRIVATE KEY", str(ctx.exception))
        self.assertNotIn(_RSA_PEM[40:80], str(ctx.exception))


class CommandTest(TestCase):
    def setUp(self):
        self.user = make_user("a")
        self.login = LoginToken.objects.create(user=self.user)
        LoginToken.objects.filter(pk=self.login.pk).update(created=AT_20 - timedelta(days=1))
        PushDevice.objects.create(user=self.user, device=self.login.device, token="fcm-1", hour=20)
        # 로그아웃한 로그인의 줄. 미리 보기는 이것도 지우지 않아야 한다.
        gone = LoginToken.objects.create(user=self.user)
        PushDevice.objects.create(user=self.user, device=gone.device, token="fcm-2", hour=20)
        LoginToken.end_login(self.user.pk, gone.device)

    def run_command(self, *args) -> str:
        out = StringIO()
        with mock.patch("django.utils.timezone.now", return_value=AT_20):
            call_command("send_reminders", *args, stdout=out)
        return out.getvalue()

    def test_without_apply_sends_and_changes_nothing(self):
        with mock.patch.object(
            fcm, "Sender", side_effect=AssertionError("Sender 를 만들면 안 된다")
        ):
            out = self.run_command()
        self.assertIn("[미리 보기] 20시 후보 1대", out)
        self.assertEqual(PushDevice.objects.count(), 2)
        self.assertFalse(PushDevice.objects.exclude(reminded_on=None).exists())

    def test_missing_or_broken_config_is_command_error(self):
        for raw in ("", "{", '{"project_id": "p"}'):
            with self.subTest(raw=raw), self.settings(FCM_SERVICE_ACCOUNT_JSON=raw):
                with self.assertLogs("apps.push.management.commands.send_reminders", "ERROR"):
                    with self.assertRaises(CommandError):
                        self.run_command("--apply")
        # 보내지 못해도 로그아웃한 줄은 지운다(처리방침의 1시간). 살아 있는 줄은 처리한 것으로 안 적힌다.
        self.assertEqual(
            list(PushDevice.objects.values_list("token", "reminded_on")), [("fcm-1", None)]
        )

    def test_auth_error_is_command_error(self):
        with mock.patch.object(fcm, "Sender", side_effect=fcm.FcmAuthError("rejected")):
            with self.assertLogs("apps.push.management.commands.send_reminders", "ERROR"):
                with self.assertRaises(CommandError):
                    self.run_command("--apply")

    def test_unavailable_is_command_error(self):
        with mock.patch.object(fcm, "Sender", side_effect=fcm.FcmUnavailable("down")):
            with self.assertLogs("apps.push.management.commands.send_reminders", "ERROR"):
                with self.assertRaises(CommandError):
                    self.run_command("--apply")

    def test_all_failed_is_command_error(self):
        other = LoginToken.objects.create(user=self.user)
        LoginToken.objects.filter(pk=other.pk).update(created=AT_20 - timedelta(days=1))
        PushDevice.objects.create(user=self.user, device=other.device, token="fcm-3", hour=20)
        fake = mock.MagicMock()
        fake.__enter__.return_value = FakeSender(fcm.FAILED)
        with mock.patch.object(fcm, "Sender", return_value=fake):
            with self.assertLogs("apps.push.management.commands.send_reminders", "ERROR"):
                with self.assertRaises(CommandError):
                    self.run_command("--apply")

    def test_apply_sends_and_sweeps(self):
        sender = FakeSender()
        fake = mock.MagicMock()
        fake.__enter__.return_value = sender
        with mock.patch.object(fcm, "Sender", return_value=fake):
            out = self.run_command("--apply")
        self.assertEqual([t for t, _, _ in sender.sent], ["fcm-1"])
        self.assertIn("보냄 1", out)
        self.assertIn("로그인 끝난 기기 1", out)
        fake.__exit__.assert_called_once()


# ---------------------------------------------------------------------------
# 하루 시나리오: 아침 알림과 22시 저녁 알림이 하루 동안 어떻게 이어지나
# ---------------------------------------------------------------------------

# KST 2026-12-28 08:00 / 2026-12-29 08:00 / 2026-12-29 22:00
AT_8 = datetime(2026, 12, 27, 23, 0, tzinfo=UTC)
AT_8_NEXT = AT_8 + timedelta(days=1)
AT_22_NEXT = AT_22 + timedelta(days=1)

# 사용자가 정한 문구를 글자 그대로 옮긴다. 코드의 문구를 읽어 와 비교하지 않는다.
MORNING = ("오늘의 공부", "오늘도 잊지 말고 일일공부를 해 주세요.")


def morning_streak(n: int) -> tuple[str, str]:
    return (f"{n}일 연속 공부 중", f"오늘도 일일공부나 한 판을 하면 {n + 1}일 연속이 됩니다.")


def evening_streak(n: int) -> tuple[str, str]:
    return (
        "연속 기록이 곧 끊깁니다",
        f"{n}일 연속 기록입니다. 자정 전에 일일공부나 한 판을 하면 이어집니다.",
    )


def evening_review(m: int) -> tuple[str, str]:
    return ("복습할 것이 쌓였습니다", f"복습할 단어·문장이 {m}개 쌓였습니다.")


class DayScenarioTest(TestCase):
    """한 사람의 하루를 시각 순서대로 돌려 받는 알림을 본다. 복습은 흉내 내지 않고 실제 줄로 쌓는다."""

    def setUp(self):
        self.user = make_user("a")
        self.login = LoginToken.objects.create(user=self.user)
        LoginToken.objects.filter(pk=self.login.pk).update(created=AT_8 - timedelta(days=1))
        self.sender = FakeSender()

    def device(self, hour: int) -> PushDevice:
        return PushDevice.objects.create(
            user=self.user, device=self.login.device, token="fcm-1", hour=hour
        )

    def pile_review(self, n: int) -> None:
        """검수된 단어 n 개를 틀린 것으로 쌓는다."""
        Word.objects.bulk_create(
            Word(term=f"rv{i}", meaning="m", category="git", is_reviewed=True) for i in range(n)
        )
        ReviewState.objects.bulk_create(
            ReviewState(user=self.user, target_type="word", target_id=w.pk, is_wrong=True)
            for w in Word.objects.filter(term__startswith="rv")
        )

    def run_at(self, *moments: datetime) -> list[tuple[str, str]]:
        for moment in moments:
            reminders.send_due(self.sender, moment)
        return [(title, body) for _, title, body in self.sender.sent]

    def run_whole_day(self, day_start: datetime) -> list[tuple[str, str]]:
        """6시부터 23시까지 매시 정각에 두 번씩(겹친 크론) 돌린다."""
        for hour in range(0, 18):
            moment = day_start + timedelta(hours=hour)
            reminders.send_due(self.sender, moment)
            reminders.send_due(self.sender, moment + timedelta(minutes=1))
        return [(title, body) for _, title, body in self.sender.sent]

    def test_morning_then_daily_done_then_review_at_22(self):
        self.device(8)
        self.pile_review(20)
        self.run_at(AT_8)
        finish_daily(self.user)  # 낮(18시)에 끝냄
        scored(self.user, 0)
        self.assertEqual(self.run_at(AT_20, AT_22), [MORNING, evening_review(20)])

    def test_review_below_round_size_sends_nothing_at_22(self):
        self.device(8)
        self.pile_review(19)
        finish_daily(self.user)
        scored(self.user, 0)
        self.assertEqual(self.run_at(AT_8, AT_22), [])

    def test_skipped_morning_streak_then_rescue_at_22(self):
        scored(self.user, 1, 2, 3)
        self.device(8)
        self.assertEqual(self.run_at(AT_8, AT_22), [morning_streak(3), evening_streak(3)])

    def test_streak_beats_review_at_22(self):
        """연속이 끊길 참이면 복습이 쌓여 있어도 연속 알림이다(일일공부는 안 끝냈다)."""
        scored(self.user, 1, 2)
        self.pile_review(30)
        self.device(8)
        self.assertEqual(self.run_at(AT_22), [evening_streak(2)])

    def test_one_day_streak_is_plain_morning_and_no_rescue(self):
        scored(self.user, 1)
        self.device(8)
        self.assertEqual(self.run_at(AT_8, AT_22), [MORNING])

    def test_played_round_but_not_daily(self):
        """한 판으로 점수만 냈으면 아침은 '오늘의 공부', 22시는 연속도 복습도 아니다."""
        scored(self.user, 0, 1, 2)
        self.pile_review(25)
        self.device(8)
        self.assertEqual(self.run_at(AT_8, AT_22), [MORNING])

    def test_hour_22_gets_one_note_evening_first(self):
        cases = {
            "streak": (lambda: scored(self.user, 1, 2), [evening_streak(2)]),
            "review": (
                lambda: (finish_daily(self.user), scored(self.user, 0), self.pile_review(20)),
                [evening_review(20)],
            ),
            "plain": (lambda: None, [MORNING]),
            "done": (lambda: (finish_daily(self.user), scored(self.user, 0)), []),
        }
        for name, (arrange, expected) in cases.items():
            with self.subTest(name):
                DailyScore.objects.all().delete()
                ReviewState.objects.all().delete()
                Word.objects.all().delete()
                DailyStudy.objects.all().delete()
                PushDevice.objects.all().delete()
                self.sender = FakeSender()
                self.device(22)
                arrange()
                self.assertEqual(self.run_whole_day(AT_8 - timedelta(hours=2)), expected)

    def test_hour_23_is_not_evening_target_and_gets_evening_note_at_23(self):
        scored(self.user, 1, 2, 3, 4)
        self.device(23)
        self.assertEqual(self.run_at(AT_22), [])
        self.assertEqual(self.run_at(AT_23), [evening_streak(4)])

    def test_at_most_two_per_phone_over_whole_day(self):
        """매시 두 번씩 돌려도, 무엇이 걸려 있어도 하루 두 번을 넘지 않는다."""
        scored(self.user, 1, 2)
        self.pile_review(40)
        for hour in (6, 8, 21):
            with self.subTest(hour=hour):
                PushDevice.objects.all().delete()
                self.sender = FakeSender()
                self.device(hour)
                self.assertEqual(
                    self.run_whole_day(AT_8 - timedelta(hours=2)),
                    [morning_streak(2), evening_streak(2)],
                )

    def test_changing_hour_to_22_after_morning_does_not_add_third(self):
        scored(self.user, 1, 2)
        row = self.device(8)
        self.run_at(AT_8)
        PushDevice.objects.filter(pk=row.pk).update(hour=22)
        self.assertEqual(self.run_at(AT_22, AT_23), [morning_streak(2)])

    def test_changing_hour_late_after_evening_does_not_add_third(self):
        scored(self.user, 1, 2)
        row = self.device(8)
        self.run_at(AT_8, AT_22)
        PushDevice.objects.filter(pk=row.pk).update(hour=23)
        self.assertEqual(len(self.run_at(AT_23)), 2)

    def test_next_day_starts_fresh_and_counts_yesterday(self):
        """자정을 넘기면 다시 두 번까지다. 어제 한 날이 연속에 들어가고 어제 끝낸 일일공부는 오늘 것이 아니다."""
        scored(self.user, 1, 2)
        self.device(8)
        self.pile_review(20)
        self.run_at(AT_8)
        finish_daily(self.user)
        scored(self.user, 0)
        self.run_at(AT_22, AT_MIDNIGHT)
        sent = self.run_at(AT_8_NEXT, AT_22_NEXT)
        self.assertEqual(
            sent,
            [morning_streak(2), evening_review(20), morning_streak(3), evening_streak(3)],
        )
        row = PushDevice.objects.get()
        self.assertEqual((row.reminded_on, row.rescued_on), (TOMORROW, TOMORROW))

    def test_same_hour_twice_sends_once_each(self):
        scored(self.user, 1, 2)
        self.device(8)
        sent = self.run_at(AT_8, AT_8 + timedelta(minutes=30), AT_22, AT_22 + timedelta(minutes=59))
        self.assertEqual(sent, [morning_streak(2), evening_streak(2)])


class DayCommandTest(TestCase):
    """send_reminders 명령의 미리 보기와 --apply 를 아침·저녁 시각에 돌린다."""

    def setUp(self):
        self.user = make_user("a")
        for hour, token in ((8, "fcm-8"), (22, "fcm-22"), (23, "fcm-23")):
            login = LoginToken.objects.create(user=self.user)
            LoginToken.objects.filter(pk=login.pk).update(created=AT_8 - timedelta(days=1))
            PushDevice.objects.create(user=self.user, device=login.device, token=token, hour=hour)
        scored(self.user, 1, 2)

    def run_command(self, now: datetime, *args) -> tuple[str, FakeSender]:
        sender = FakeSender()
        fake = mock.MagicMock()
        fake.__enter__.return_value = sender
        out = StringIO()
        with (
            mock.patch("django.utils.timezone.now", return_value=now),
            mock.patch.object(fcm, "Sender", return_value=fake),
        ):
            call_command("send_reminders", *args, stdout=out)
        return out.getvalue(), sender

    def test_preview_at_22_counts_and_changes_nothing(self):
        out, sender = self.run_command(AT_22)
        self.assertIn("22시 후보 1대", out)
        # 22시 저녁 알림 후보는 22시보다 이른 시각을 고른 폰(8시)뿐이다.
        self.assertRegex(out, r"후보 1대, 22시 .*알림 후보 1대")
        self.assertEqual(sender.sent, [])
        self.assertFalse(PushDevice.objects.exclude(reminded_on=None, rescued_on=None).exists())

    def test_apply_morning_then_evening(self):
        out, sender = self.run_command(AT_8, "--apply")
        self.assertEqual([(t, a, b) for t, a, b in sender.sent], [("fcm-8", *morning_streak(2))])
        self.assertIn("보냄 1", out)
        out, sender = self.run_command(AT_22, "--apply")
        self.assertEqual(
            sorted(sender.sent), [("fcm-22", *evening_streak(2)), ("fcm-8", *evening_streak(2))]
        )
        self.assertIn("보냄 2", out)
        out, sender = self.run_command(AT_22 + timedelta(minutes=5), "--apply")
        self.assertEqual(sender.sent, [])
        out, sender = self.run_command(AT_23, "--apply")
        self.assertEqual(sender.sent, [("fcm-23", *evening_streak(2))])
