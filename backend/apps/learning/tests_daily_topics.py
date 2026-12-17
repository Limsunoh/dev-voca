"""일일공부 끝에 이어지는 개념 주제, 그리고 주제를 어디까지 봤는지.

여기서 지키는 약속은 셋이다.

- 개념을 모르는 화면(웹, 옛 앱)은 지금까지와 똑같이 돈다.
- 개념까지 다 봐야 완주 보너스를 준다. 푼 점수는 그 전에 이미 그날 점수에 들어간다.
- 어디서 앱이 꺼져도 다시 열면 이어진다. 같은 요청이 두 번 와도 한 번만 센다.
"""

from __future__ import annotations

from dataclasses import replace
from datetime import timedelta
from unittest import mock

from django.db import connection
from django.test.utils import CaptureQueriesContext
from django.utils import timezone

from apps.accounts.tests_app_contract import ContractCase
from apps.concepts.models import Topic

from . import calendar_kst, daily_study, topics
from .models import STUDY_PLANS, DailyScore, DailyStudy, StudyLength, TopicProgress
from .tests_daily_study import tomorrow
from .tests_daily_study_edge import _correct_id_of, seed_words

DAILY = "/api/learning/daily/"
PLACES = "/api/learning/topics/"
SHORT, LONG = StudyLength.SHORT, StudyLength.LONG
# 문제 수만 줄인다. 보너스와 주제 수는 실제 값이다.
SMALL = {
    length: replace(plan, total=2, chunk_size=1, chunk_count=1)
    for length, plan in STUDY_PLANS.items()
}


def make_topic(order: int, cards: int = 3, **values) -> Topic:
    values = {"is_reviewed": True, "area": "network", "summary": "소개", **values}
    return Topic.objects.create(
        slug=f"topic-{order}",
        order=order,
        title=f"주제 {order}",
        cards=[{}] * cards,
        card_count=cards,
        **values,
    )


class TopicsCase(ContractCase):
    @classmethod
    def setUpTestData(cls):
        seed_words(30)

    def setUp(self):
        super().setUp()
        patch = mock.patch.dict(STUDY_PLANS, SMALL)
        patch.start()
        self.addCleanup(patch.stop)
        self.user = self.make_user()
        self.token = self.token_for(self.user)
        self.first, self.second, self.third = (make_topic(n) for n in (1, 2, 3))

    def solve(self, length: str = SHORT, **body) -> dict:
        """일일공부를 열고 모두 맞힌다. 마지막 답의 응답을 준다."""
        token = self.call("post", DAILY, {"length": length}, token=self.token, expect=201).json()["token"]
        while token:
            sent = {"token": token, "choice_id": _correct_id_of(token), **body}
            answered = self.call("post", f"{DAILY}answer/", sent, token=self.token).json()
            token = answered["token"]
        return answered

    def open(self, query: str = "?topics=1") -> dict:
        return self.call("get", f"{DAILY}{query}", token=self.token).json()

    def finish(self, topic: Topic, expect: int = 200) -> dict:
        return self.call(
            "post", f"{DAILY}topic/", {"topic": topic.pk}, token=self.token, expect=expect
        ).json()

    def day_score(self) -> int:
        return DailyScore.objects.get(user=self.user).daily_study_score


class DailyTopicsTest(TopicsCase):
    BONUS = STUDY_PLANS[SHORT].bonus

    def test_screens_without_topics_end_as_before(self):
        last = self.solve()
        self.assertEqual((last["finished"], last["topics"]), (True, []))
        self.assertEqual(last["study"]["score"], 2 + self.BONUS)
        self.assertFalse(TopicProgress.objects.exists())

    def test_bonus_comes_after_the_topic(self):
        last = self.solve(topics=True)
        self.assertEqual((last["finished"], last["study"]["done"]), (False, False))
        self.assertEqual(
            last["topics"], [{"id": self.first.pk, "title": "주제 1", "card_count": 3, "card": 0}]
        )
        self.assertEqual(self.day_score(), 2, "푼 점수는 개념을 보기 전에 들어간다")

        done = self.finish(self.first)
        self.assertEqual((done["finished"], done["topics"]), (True, []))
        self.assertEqual(done["study"]["score"], 2 + self.BONUS)
        self.assertEqual(self.day_score(), 2 + self.BONUS)
        self.assertIsNotNone(TopicProgress.objects.get(user=self.user, topic=self.first).done_at)

    def test_long_course_has_two(self):
        last = self.solve(LONG, topics=True)
        self.assertEqual([t["id"] for t in last["topics"]], [self.first.pk, self.second.pk])
        left = self.finish(self.first)
        self.assertFalse(left["finished"])
        self.assertEqual([t["id"] for t in left["topics"]], [self.second.pk])
        self.assertEqual(left["study"]["score"], 2)
        self.assertTrue(self.finish(self.second)["finished"])

    def test_reopening_continues_at_the_same_card(self):
        self.solve(topics=True)
        self.call("put", f"{PLACES}{self.first.pk}/", {"card": 1, "done": False}, token=self.token)
        for _ in range(2):
            state = self.open()
            self.assertEqual([(t["id"], t["card"]) for t in state["topics"]], [(self.first.pk, 1)])
            self.assertEqual((state["token"], state["question"], state["learning"]), (None, None, []))
            self.assertFalse(state["today"]["done"])

    def test_opening_on_the_web_closes_with_bonus(self):
        """웹에는 개념을 이어 갈 화면이 없다. 안 닫으면 그날 공부가 끝나지 않는다."""
        self.solve(topics=True)
        state = self.open("")
        self.assertEqual((state["topics"], state["today"]["done"]), ([], True))
        self.assertEqual(self.day_score(), 2 + self.BONUS)
        self.assertEqual(self.open()["topics"], [])

    def test_no_bonus_when_the_day_ends_first(self):
        self.solve(topics=True)
        with mock.patch.object(calendar_kst, "today", tomorrow()):
            self.assertIsNone(self.open()["today"])
        study = DailyStudy.objects.get()
        self.assertEqual((study.is_done, study.score, self.day_score()), (True, 2, 2))

    def test_topic_finished_after_midnight(self):
        """보던 중에 자정이 지났다. 보너스는 없지만 본 주제로는 남는다."""
        self.solve(topics=True)
        with mock.patch.object(calendar_kst, "today", tomorrow()):
            done = self.finish(self.first)
        self.assertEqual((done["finished"], done["topics"], done["study"]["score"]), (True, [], 2))
        self.assertEqual(self.day_score(), 2)
        self.assertIsNotNone(TopicProgress.objects.get().done_at)

    def test_last_answer_after_midnight_ends_with_bonus(self):
        """어제 판에 주제를 내면 다 봐도 보너스를 받을 길이 없다. 그래서 바로 끝낸다."""
        token = self.call("post", DAILY, {"length": SHORT}, token=self.token, expect=201).json()["token"]
        with mock.patch.object(calendar_kst, "today", tomorrow()):
            while token:
                body = {"token": token, "choice_id": _correct_id_of(token), "topics": True}
                last = self.call("post", f"{DAILY}answer/", body, token=self.token).json()
                token = last["token"]
        self.assertEqual((last["finished"], last["topics"]), (True, []))
        self.assertEqual(last["study"]["score"], 2 + self.BONUS)

    def test_topic_finished_while_a_new_study_is_running(self):
        """어제 개념을 띄워 둔 채 다른 기기에서 오늘 공부를 시작했다. 본 기록은 남는다."""
        self.solve(topics=True)
        with mock.patch.object(calendar_kst, "today", tomorrow()):
            self.call("post", DAILY, {"length": SHORT}, token=self.token, expect=201)
            self.finish(self.first, expect=400)
        self.assertIsNotNone(TopicProgress.objects.get().done_at)

    def test_same_request_twice(self):
        self.solve(LONG, topics=True)
        once, twice = self.finish(self.first), self.finish(self.first)
        self.assertEqual(once, twice)
        self.finish(self.second)
        again = self.finish(self.second)
        self.assertTrue(again["finished"])
        self.assertEqual(again["study"]["score"], 2 + STUDY_PLANS[LONG].bonus)

    def test_topic_not_in_this_study_leaves_the_study_open(self):
        self.solve(topics=True)
        answer = self.finish(self.third)
        self.assertEqual([t["id"] for t in answer["topics"]], [self.first.pk])
        self.assertEqual((answer["finished"], answer["study"]["score"]), (False, 2))

    def test_topic_hidden_while_waiting(self):
        self.solve(LONG, topics=True)
        Topic.objects.filter(pk=self.first.pk).update(is_reviewed=False)
        self.assertEqual([t["id"] for t in self.open()["topics"]], [self.second.pk])
        self.assertTrue(self.finish(self.second)["finished"], "숨은 주제는 기다리지 않는다")
        self.assertEqual(self.day_score(), 2 + STUDY_PLANS[LONG].bonus)

    def test_nothing_public_ends_right_away(self):
        Topic.objects.update(is_reviewed=False)
        last = self.solve(topics=True)
        self.assertEqual((last["finished"], last["topics"]), (True, []))
        self.assertEqual(self.day_score(), 2 + self.BONUS)

    def test_refused_when_there_is_nothing_to_finish(self):
        self.finish(self.first, expect=400)
        self.call("post", DAILY, {"length": SHORT}, token=self.token, expect=201)
        self.finish(self.first, expect=400)
        for bad in (None, "1", True, -1, [1]):
            with self.subTest(topic=bad):
                self.call("post", f"{DAILY}topic/", {"topic": bad}, token=self.token, expect=400)

    def test_first_answer_does_not_bring_topics(self):
        token = self.call("post", DAILY, {"length": SHORT}, token=self.token, expect=201).json()["token"]
        body = {"token": token, "choice_id": _correct_id_of(token), "topics": True}
        answered = self.call("post", f"{DAILY}answer/", body, token=self.token).json()
        self.assertEqual((answered["topics"], answered["finished"]), ([], False))
        self.assertIsNotNone(answered["question"])

    def test_row_from_the_old_server(self):
        """배포 중에 남은 옛 서버는 topic_ids 를 모른 채 줄을 넣는다."""
        with connection.cursor() as cursor:
            cursor.execute(
                "INSERT INTO learning_dailystudy (user_id, day, length, total_questions, bonus,"
                " chunk_size, chunk_count, issued_chunks, learned_ids, step, answered, correct,"
                " score, created_at) VALUES (%s, %s, '5m', 2, 5, 0, 0, 0, '[]', 2, 2, 2, 2, %s)",
                [self.user.pk, calendar_kst.today(), timezone.now()],
            )
        self.assertTrue(self.open("")["today"]["done"])
        self.assertEqual(DailyStudy.objects.get().score, 7)


class PickTest(TopicsCase):
    def seen(self, topic: Topic, hours_ago: int, done: bool) -> None:
        when = timezone.now() - timedelta(hours=hours_ago)
        row = TopicProgress.objects.create(user=self.user, topic=topic, done_at=when if done else None)
        TopicProgress.objects.filter(pk=row.pk).update(updated_at=when)

    def picked(self, count: int = 9) -> list[int]:
        return topics.pick(self.user.pk, count)

    def test_new_ones_in_order(self):
        self.assertEqual(self.picked(2), [self.first.pk, self.second.pk])

    def test_half_read_then_new_then_oldest_done(self):
        fourth, fifth = make_topic(4), make_topic(5)
        self.seen(self.first, 1, done=True)
        self.seen(self.second, 9, done=True)
        self.seen(self.third, 5, done=False)
        self.seen(fifth, 2, done=False)
        order = [fifth, self.third, fourth, self.second, self.first]
        self.assertEqual(self.picked(), [t.pk for t in order])

    def test_hidden_and_other_peoples(self):
        make_topic(0, is_reviewed=False)
        other = self.make_user("other")
        TopicProgress.objects.create(user=other, topic=self.third)
        self.assertEqual(self.picked(1), [self.first.pk])
        self.assertEqual(topics.pick(other.pk, 1), [self.third.pk])


class PlaceTest(TopicsCase):
    def put(self, topic: Topic, card, done, expect: int = 200) -> dict:
        body = {"card": card, "done": done}
        return self.call("put", f"{PLACES}{topic.pk}/", body, token=self.token, expect=expect).json()

    def test_remembers_the_card(self):
        self.put(self.first, 1, False)
        self.assertEqual(
            self.put(self.first, 2, True), {"topic": self.first.pk, "card": 2, "done": True}
        )
        TopicProgress.objects.create(user=self.make_user("other"), topic=self.second)
        mine = self.call("get", PLACES, token=self.token).json()
        self.assertEqual(mine, [{"topic": self.first.pk, "card": 2, "done": True}])

    def test_looking_again_stays_done(self):
        self.put(self.first, 2, True)
        before = TopicProgress.objects.get().done_at
        self.assertEqual(self.put(self.first, 0, False)["done"], True)
        self.assertEqual(TopicProgress.objects.get().done_at, before)
        self.put(self.first, 2, True)
        self.assertGreater(TopicProgress.objects.get().done_at, before)

    def test_done_topic_starts_over_in_daily(self):
        for topic in (self.first, self.second, self.third):
            self.put(topic, 2, True)
        self.assertEqual([t["card"] for t in self.solve(topics=True)["topics"]], [0])
        # 다시 보다가 앱이 꺼지면 그 자리에서 잇는다.
        self.put(self.first, 1, False)
        self.assertEqual([(t["id"], t["card"]) for t in self.open()["topics"]], [(self.first.pk, 1)])

    def test_saving_a_place_does_not_read_the_text(self):
        """카드를 넘길 때마다 부르는 요청이다. 글 전체(수십 KB)를 읽을 까닭이 없다."""
        self.put(self.first, 0, False)
        with CaptureQueriesContext(connection) as seen:
            self.put(self.first, 1, False)
        self.assertFalse([q["sql"] for q in seen if '"cards"' in q["sql"]])

    def test_text_that_got_shorter(self):
        self.solve(topics=True)
        self.put(self.first, 2, False)
        Topic.objects.filter(pk=self.first.pk).update(card_count=2)
        self.assertEqual([t["card"] for t in self.open()["topics"]], [1])
        self.assertEqual(self.call("get", PLACES, token=self.token).json()[0]["card"], 1)

    def test_card_past_the_end(self):
        """글이 줄어든 뒤 옛 글을 들고 있는 앱이 보낸다."""
        self.assertEqual(self.put(self.first, 9, False)["card"], 2)

    def test_refused(self):
        for card, done in ((-1, False), (True, False), ("1", False), (None, False), (1, "x"), (1, None)):
            with self.subTest(card=card, done=done):
                self.put(self.first, card, done, expect=400)
        self.put(make_topic(8, is_reviewed=False), 0, False, expect=404)
        self.call("get", PLACES, expect=401)
        self.call("put", f"{PLACES}{self.first.pk}/", {"card": 0, "done": False}, expect=401)


class FailedCloseTest(TopicsCase):
    def test_closing_that_failed_once_is_closed_on_the_next_visit(self):
        """마지막 답은 저장됐는데 닫기가 실패한 판. 다시 열면 닫히고 보너스를 받는다."""
        with mock.patch.object(daily_study, "_finish"):
            self.solve()
        self.assertFalse(DailyStudy.objects.get().is_done)
        self.assertTrue(self.open()["today"]["done"])
        self.assertEqual(self.day_score(), 2 + STUDY_PLANS[SHORT].bonus)


class RotationTest(TopicsCase):
    """한 번 나온 주제는 공개된 주제가 모두 한 번씩 나올 때까지 다시 안 나온다.

    끝까지 안 본 주제도 나온 것으로 센다. 보다 만 주제는 익히기에서 이어 본다.
    """

    def shown_on(self, days_later: int, length: str = SHORT) -> list[int]:
        day = calendar_kst.today() + timedelta(days=days_later)
        with mock.patch.object(calendar_kst, "today", lambda: day):
            return [t["id"] for t in self.solve(length, topics=True)["topics"]]

    def test_unopened_topic_waits_for_the_others(self):
        first, second, third = (t.pk for t in (self.first, self.second, self.third))
        self.assertEqual(
            [self.shown_on(n)[0] for n in range(4)], [first, second, third, first]
        )

    def test_half_read_topic_waits_for_the_others(self):
        self.assertEqual(self.shown_on(0), [self.first.pk])
        self.call("put", f"{PLACES}{self.first.pk}/", {"card": 1, "done": False}, token=self.token)
        self.assertEqual(self.shown_on(1), [self.second.pk])

    def test_long_course_takes_the_oldest_when_the_round_ends(self):
        self.assertEqual(self.shown_on(0, LONG), [self.first.pk, self.second.pk])
        self.assertEqual(self.shown_on(1, LONG), [self.third.pk, self.first.pk])
        # 1 은 어제 새 바퀴의 처음으로 나왔다. 같은 날 앞 바퀴 끝으로 나온 3 보다 늦다.
        self.assertEqual(self.shown_on(2, LONG), [self.second.pk, self.third.pk])

    def test_day_on_the_web_does_not_count(self):
        """웹과 옛 앱은 주제를 안 보여 준다. 그날 고른 주제가 없으니 다음 날 그대로 나온다."""
        self.solve()
        self.assertEqual(self.shown_on(1), [self.first.pk])
