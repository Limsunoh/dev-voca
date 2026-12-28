from __future__ import annotations

from datetime import UTC, date, datetime, timedelta
from unittest import mock

import httpx
from django.contrib.auth import get_user_model
from django.core.management import call_command
from django.test import TestCase

from apps.accounts.models import LoginToken
from apps.accounts.tests import PASSWORD
from apps.learning.models import DailyScore, DailyStudy, StudyLength

from . import fcm, reminders
from .models import PushDevice

User = get_user_model()

URL = "/api/push/"
TOKEN_URL = "/api/push/token/"

# 2026-12-28 20:00 KST
AT_20 = datetime(2026, 12, 28, 11, 0, tzinfo=UTC)
AT_22 = datetime(2026, 12, 28, 13, 0, tzinfo=UTC)
TODAY = date(2026, 12, 28)


def make_user(name: str) -> User:
    return User.objects.create_user(email=f"{name}@example.com", password=PASSWORD)


def scored(user, *days_ago: int, score: int = 10) -> None:
    for n in days_ago:
        DailyScore.objects.create(user=user, day=TODAY - timedelta(days=n), best_free_score=score)


def finish_daily(user) -> None:
    DailyStudy.objects.create(
        user=user,
        day=TODAY,
        length=StudyLength.SHORT,
        total_questions=10,
        finished_at=AT_20 - timedelta(hours=2),
    )


class FakeSender:
    def __init__(self, result: str = fcm.SENT) -> None:
        self.result = result
        self.sent: list[tuple[str, str, str]] = []

    def send(self, token: str, title: str, body: str) -> str:
        self.sent.append((token, title, body))
        return self.result


class PushApiTest(TestCase):
    def setUp(self):
        self.user = make_user("a")
        self.login = LoginToken.objects.create(user=self.user)
        self.auth = {"HTTP_AUTHORIZATION": f"Token {self.login.key}"}

    def test_off_by_default(self):
        res = self.client.get(URL, **self.auth)
        self.assertEqual(res.status_code, 200)
        self.assertEqual(res.json(), {"hour": None})

    def test_turn_on_change_and_off(self):
        res = self.client.put(
            URL, {"token": "fcm-1", "hour": 20}, content_type="application/json", **self.auth
        )
        self.assertEqual(res.json(), {"hour": 20})
        self.client.put(
            URL, {"token": "fcm-1", "hour": 7}, content_type="application/json", **self.auth
        )
        self.assertEqual(self.client.get(URL, **self.auth).json(), {"hour": 7})
        row = PushDevice.objects.get()
        self.assertEqual((row.device, row.token), (self.login.device, "fcm-1"))

        self.assertEqual(self.client.delete(URL, **self.auth).status_code, 204)
        self.assertFalse(PushDevice.objects.exists())

    def test_hour_range(self):
        for hour in (5, 24, None):
            res = self.client.put(
                URL, {"token": "fcm-1", "hour": hour}, content_type="application/json", **self.auth
            )
            self.assertEqual(res.status_code, 400, hour)
        self.assertFalse(PushDevice.objects.exists())

    def test_setting_is_per_login(self):
        other_phone = LoginToken.objects.create(user=self.user)
        self.client.put(
            URL, {"token": "fcm-1", "hour": 20}, content_type="application/json", **self.auth
        )
        res = self.client.get(URL, HTTP_AUTHORIZATION=f"Token {other_phone.key}")
        self.assertEqual(res.json(), {"hour": None})

    def test_token_moves_to_new_account_on_same_phone(self):
        self.client.put(
            URL, {"token": "fcm-1", "hour": 20}, content_type="application/json", **self.auth
        )
        other = make_user("b")
        other_login = LoginToken.objects.create(user=other)
        res = self.client.put(
            URL,
            {"token": "fcm-1", "hour": 9},
            content_type="application/json",
            HTTP_AUTHORIZATION=f"Token {other_login.key}",
        )
        self.assertEqual(res.status_code, 200)
        self.assertEqual(list(PushDevice.objects.values_list("user", "hour")), [(other.pk, 9)])

    def test_token_refresh_only_when_on(self):
        res = self.client.put(
            TOKEN_URL, {"token": "fcm-new"}, content_type="application/json", **self.auth
        )
        self.assertEqual(res.json(), {"hour": None})
        self.assertFalse(PushDevice.objects.exists())

        self.client.put(
            URL, {"token": "fcm-1", "hour": 20}, content_type="application/json", **self.auth
        )
        res = self.client.put(
            TOKEN_URL, {"token": "fcm-new"}, content_type="application/json", **self.auth
        )
        self.assertEqual(res.json(), {"hour": 20})
        self.assertEqual(PushDevice.objects.get().token, "fcm-new")

    def test_needs_login_token(self):
        self.assertEqual(self.client.get(URL).status_code, 401)
        admin = User.objects.create_superuser(email="admin@example.com", password=PASSWORD)
        self.client.force_login(admin)
        self.assertEqual(self.client.get(URL).status_code, 403)


class NoteTest(TestCase):
    def setUp(self):
        self.user = make_user("a")

    def test_streak_first(self):
        scored(self.user, 1, 2, 3)
        note = reminders.note_for(self.user.pk, TODAY, 8)
        self.assertEqual(
            note,
            reminders.Note("3일 연속 공부 중", "오늘도 일일공부나 한 판을 하면 4일 연속이 됩니다."),
        )

    def test_streak_counts_only_days_with_score(self):
        scored(self.user, 1)
        scored(self.user, 2, score=-5)  # 마이너스만 낸 날은 점수가 남지 않았다
        scored(self.user, 3)
        self.assertEqual(reminders._streak(self.user.pk, TODAY), (False, 1))

    def test_daily_when_not_finished(self):
        scored(self.user, 1)  # 하루는 연속이 아니다
        note = reminders.note_for(self.user.pk, TODAY, 8)
        self.assertEqual(
            note, reminders.Note("오늘의 공부", "오늘도 잊지 말고 일일공부를 해 주세요.")
        )

    def test_daily_when_scored_today_but_not_finished(self):
        scored(self.user, 0, 1, 2)
        note = reminders.note_for(self.user.pk, TODAY, 8)
        self.assertEqual(note.title, "오늘의 공부")

    def test_review_in_evening_after_daily(self):
        finish_daily(self.user)
        with mock.patch.object(reminders.review, "count_due", return_value=25):
            # 아침 알림은 일일공부를 끝냈으면 없다. 복습은 저녁에 간다.
            self.assertIsNone(reminders.note_for(self.user.pk, TODAY, 8))
            note = reminders.evening_for(self.user.pk, TODAY)
        self.assertEqual(
            note, reminders.Note("복습할 것이 쌓였습니다", "복습할 단어·문장이 25개 쌓였습니다.")
        )
        with mock.patch.object(reminders.review, "count_due", return_value=19):
            self.assertIsNone(reminders.evening_for(self.user.pk, TODAY))

    def test_no_review_note_before_daily(self):
        with mock.patch.object(reminders.review, "count_due", return_value=25):
            self.assertIsNone(reminders.evening_for(self.user.pk, TODAY))

    def test_evening_streak(self):
        scored(self.user, 1, 2)
        self.assertEqual(
            reminders.evening_for(self.user.pk, TODAY),
            reminders.Note(
                "연속 기록이 곧 끊깁니다",
                "2일 연속 기록입니다. 자정 전에 일일공부나 한 판을 하면 이어집니다.",
            ),
        )
        scored(self.user, 0)
        self.assertIsNone(reminders.evening_for(self.user.pk, TODAY))

    def test_late_hour_takes_evening_note_first(self):
        """22·23시를 고른 사람은 저녁 알림이 따로 없어 고른 시각에 저녁 것을 먼저 받는다."""
        finish_daily(self.user)
        with mock.patch.object(reminders.review, "count_due", return_value=25):
            self.assertEqual(
                reminders.note_for(self.user.pk, TODAY, 23).title, "복습할 것이 쌓였습니다"
            )
        other = make_user("b")
        self.assertEqual(reminders.note_for(other.pk, TODAY, 22).title, "오늘의 공부")


class SendDueTest(TestCase):
    def setUp(self):
        self.user = make_user("a")
        self.login = LoginToken.objects.create(user=self.user)

    def device(
        self, hour: int, token: str = "fcm-1", login: LoginToken | None = None
    ) -> PushDevice:
        login = login or self.login
        return PushDevice.objects.create(
            user=login.user, device=login.device, token=token, hour=hour
        )

    def test_sends_once_at_chosen_hour(self):
        self.device(20)
        sender = FakeSender()
        counts = reminders.send_due(sender, AT_20)
        self.assertEqual(counts["sent"], 1)
        self.assertEqual(sender.sent[0][:2], ("fcm-1", "오늘의 공부"))

        # 같은 시각에 또 돌아도 다시 안 보낸다.
        reminders.send_due(sender, AT_20 + timedelta(minutes=5))
        self.assertEqual(len(sender.sent), 1)

    def test_other_hour_gets_nothing(self):
        self.device(21)
        sender = FakeSender()
        reminders.send_due(sender, AT_20)
        self.assertEqual(sender.sent, [])

    def test_nothing_to_say_is_skipped(self):
        self.device(20)
        finish_daily(self.user)
        sender = FakeSender()
        counts = reminders.send_due(sender, AT_20)
        self.assertEqual((counts["skipped"], sender.sent), (1, []))

    def test_rescue_at_22_only_for_earlier_hours(self):
        scored(self.user, 1, 2)
        self.device(20)
        late = LoginToken.objects.create(user=self.user)
        self.device(22, token="fcm-late", login=late)
        sender = FakeSender()
        reminders.send_due(sender, AT_22)
        titles = sorted((token, title) for token, title, _ in sender.sent)
        self.assertEqual(
            titles, [("fcm-1", "연속 기록이 곧 끊깁니다"), ("fcm-late", "연속 기록이 곧 끊깁니다")]
        )

    def test_review_at_22_after_daily(self):
        self.device(8)
        finish_daily(self.user)
        sender = FakeSender()
        with mock.patch.object(reminders.review, "count_due", return_value=25):
            reminders.send_due(sender, AT_22)
        self.assertEqual([title for _, title, _ in sender.sent], ["복습할 것이 쌓였습니다"])

    def test_logged_out_device_gets_nothing_and_is_swept(self):
        self.device(20)
        LoginToken.end_login(self.user.pk, self.login.device)
        sender = FakeSender()
        reminders.send_due(sender, AT_20)
        self.assertEqual(sender.sent, [])
        self.assertEqual(reminders.sweep(AT_20), 1)
        self.assertFalse(PushDevice.objects.exists())

    def test_expired_login_is_swept(self):
        self.device(20)
        LoginToken.objects.filter(pk=self.login.pk).update(
            created=AT_20 - LoginToken.LIFETIME - timedelta(minutes=1)
        )
        self.assertEqual(reminders.sweep(AT_20), 1)

    def test_gone_token_is_deleted(self):
        self.device(20)
        counts = reminders.send_due(FakeSender(fcm.GONE), AT_20)
        self.assertEqual(counts["gone"], 1)
        self.assertFalse(PushDevice.objects.exists())

    def test_failed_keeps_device(self):
        self.device(20)
        counts = reminders.send_due(FakeSender(fcm.FAILED), AT_20)
        self.assertEqual(counts["failed"], 1)
        self.assertTrue(PushDevice.objects.exists())


def sender_answering(status: int, body: dict | None = None) -> fcm.Sender:
    """구글에 가지 않고 정해진 답을 받는 Sender."""
    sender = fcm.Sender.__new__(fcm.Sender)
    sender._url = "https://fcm.example/send"
    sender._client = httpx.Client(
        transport=httpx.MockTransport(lambda request: httpx.Response(status, json=body or {}))
    )
    return sender


def fcm_error(status: str, code: str) -> dict:
    return {"error": {"status": status, "details": [{"errorCode": code}]}}


class SenderTest(TestCase):
    def test_results(self):
        self.assertEqual(sender_answering(200).send("t", "a", "b"), fcm.SENT)
        self.assertEqual(
            sender_answering(404, fcm_error("NOT_FOUND", "UNREGISTERED")).send("t", "a", "b"),
            fcm.GONE,
        )
        self.assertEqual(
            sender_answering(400, fcm_error("INVALID_ARGUMENT", "INVALID_ARGUMENT")).send(
                "t", "a", "b"
            ),
            fcm.FAILED,
        )
        self.assertEqual(sender_answering(503).send("t", "a", "b"), fcm.FAILED)


class CommandTest(TestCase):
    def setUp(self):
        user = make_user("a")
        login = LoginToken.objects.create(user=user)
        PushDevice.objects.create(user=user, device=login.device, token="fcm-1", hour=20)

    def run_at(self, sender):
        with (
            mock.patch.object(fcm, "Sender", return_value=sender),
            mock.patch(
                "apps.push.management.commands.send_reminders.timezone.now", return_value=AT_20
            ),
        ):
            call_command("send_reminders", "--apply", stdout=mock.MagicMock())

    def test_some_sent_is_not_an_error(self):
        for name in ("b", "c"):
            user = make_user(name)
            login = LoginToken.objects.create(user=user)
            PushDevice.objects.create(user=user, device=login.device, token=f"fcm-{name}", hour=20)
        answers = iter([fcm.FAILED, fcm.FAILED, fcm.SENT])

        class Mixed(FakeSender):
            def send(self, token, title, body):
                return next(answers)

        sender = mock.MagicMock()
        sender.__enter__.return_value = Mixed()
        self.run_at(sender)

    def test_one_failure_alone_is_not_an_error(self):
        sender = mock.MagicMock()
        sender.__enter__.return_value = FakeSender(fcm.FAILED)
        self.run_at(sender)


class ErrorCodeTest(TestCase):
    def test_details_not_a_list(self):
        response = httpx.Response(500, json={"error": {"details": 5, "status": "INTERNAL"}})
        self.assertEqual(fcm._error_code(response), "INTERNAL")

    def test_google_outage_is_unavailable_not_bad_key(self):
        import google.auth.exceptions

        outage = google.auth.exceptions.RefreshError("503", retryable=True)
        with (
            self.settings(FCM_SERVICE_ACCOUNT_JSON='{"project_id": "p"}'),
            mock.patch.object(fcm.service_account.Credentials, "from_service_account_info") as make,
        ):
            make.return_value.refresh.side_effect = outage
            with self.assertRaises(fcm.FcmUnavailable):
                fcm.Sender()
            make.return_value.refresh.side_effect = google.auth.exceptions.RefreshError("bad")
            with self.assertRaises(fcm.FcmAuthError):
                fcm.Sender()

    def test_key_json_not_an_object(self):
        for raw in ("[1]", "null", '"x"'):
            with self.subTest(raw=raw), self.settings(FCM_SERVICE_ACCOUNT_JSON=raw):
                with self.assertRaises(fcm.FcmNotConfigured):
                    fcm.Sender()

    def test_reads_fcm_error_detail(self):
        body = {
            "error": {
                "status": "NOT_FOUND",
                "details": [
                    {
                        "@type": "type.googleapis.com/google.firebase.fcm.v1.FcmError",
                        "errorCode": "UNREGISTERED",
                    }
                ],
            }
        }
        self.assertEqual(fcm._error_code(httpx.Response(404, json=body)), "UNREGISTERED")
        self.assertEqual(fcm._error_code(httpx.Response(500, text="<html>")), "")
        self.assertEqual(fcm._error_code(httpx.Response(400, json=[1])), "")

    def test_missing_config(self):
        with self.settings(FCM_SERVICE_ACCOUNT_JSON=""), self.assertRaises(fcm.FcmNotConfigured):
            fcm.Sender()
        with self.settings(FCM_SERVICE_ACCOUNT_JSON="{"), self.assertRaises(fcm.FcmNotConfigured):
            fcm.Sender()
