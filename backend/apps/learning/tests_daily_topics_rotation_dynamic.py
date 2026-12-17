"""일일공부 끝 개념 주제의 돌림 순서를 실제 요청으로 깨뜨려 보는 시험.

약속은 하나다. 한 번 나온 주제는 공개된 주제가 모두 한 번씩 나올 때까지 다시 안
나온다. 끝까지 안 본 주제도 나온 것으로 센다.

판정은 늘 같은 식으로 한다(Rotation.see). 주제 X 가 다시 나오면, X 가 지난번에 나온
뒤로 지금 공개된 다른 주제가 모두 한 번씩은 나왔어야 한다. 같은 날 X 보다 앞에 나온
것도 센다. 바퀴 중간에 새로 공개된 주제는 안 나온 것이라 X 보다 먼저 나와야 하고,
비공개였다가 다시 공개된 주제도 그 사이 X 가 또 나오려면 먼저 나와야 한다.

날짜는 calendar_kst.today 로, 날마다 고르는 길이와 보는 방식은 시드를 정한
random.Random 으로 고정한다. 돌릴 때마다 같은 날들이 지나간다.
"""

from __future__ import annotations

import random
from datetime import timedelta
from unittest import mock

from apps.concepts.models import Topic

from . import calendar_kst, topics
from .models import DailyStudy, StudyLength
from .tests_daily_study_edge import _correct_id_of
from .tests_daily_topics import DAILY, LONG, PLACES, SHORT, TopicsCase, make_topic

ANSWER = f"{DAILY}answer/"
MEDIUM = StudyLength.MEDIUM
COUNT = {SHORT: 1, MEDIUM: 1, LONG: 2}

# 그날 주제를 어떻게 대했나.
DONE = "done"  # 끝까지 봤다
HALF = "half"  # 한 장 넘기고 그만뒀다
UNOPENED = "unopened"  # 안 열었다. 다음 날 판이 보너스 없이 닫힌다
WEB_CLOSE = "web_close"  # 앱으로 마지막 답을 하고 웹으로 열어 닫았다
WEB_DAY = "web_day"  # 처음부터 웹으로 풀었다. 주제가 안 나온다
MIDNIGHT = "midnight"  # 마지막 답을 자정 뒤에 했다. 주제가 안 나온다
WAYS = (DONE, HALF, UNOPENED, WEB_CLOSE, WEB_DAY, MIDNIGHT)


class Rotation:
    """나온 차례를 쌓으며 약속을 어긴 곳을 모은다."""

    def __init__(self) -> None:
        self.sequence: list[int] = []
        self.broken: list[str] = []

    def see(self, day: int, picked: list[int], visible: set[int]) -> None:
        if len(picked) != len(set(picked)):
            self.broken.append(f"{day}일째 한 판에 같은 주제가 둘: {picked}")
        for topic_id in picked:
            if topic_id in self.sequence:
                last = len(self.sequence) - 1 - self.sequence[::-1].index(topic_id)
                missing = visible - set(self.sequence[last + 1 :]) - {topic_id}
                if missing:
                    self.broken.append(
                        f"{day}일째 {topic_id} 가 다시 나왔는데 {sorted(missing)} 가 아직 안 나왔다"
                    )
            self.sequence.append(topic_id)


class RotationFlowTest(TopicsCase):
    """앱·웹·자정·공개 변경을 섞어 수십 일을 실제 요청으로 돌린다."""

    def setUp(self):
        super().setUp()
        self.day0 = calendar_kst.today()

    def on(self, offset: int):
        day = self.day0 + timedelta(days=offset)
        return mock.patch.object(calendar_kst, "today", lambda: day)

    def visible(self) -> set[int]:
        return set(Topic.objects.visible().values_list("pk", flat=True))

    def answer_all(self, token: str, **body) -> dict:
        while token:
            sent = {"token": token, "choice_id": _correct_id_of(token), **body}
            last = self.call("post", ANSWER, sent, token=self.token).json()
            token = last["token"]
        return last

    def live_one_day(self, offset: int, length: str, way: str) -> list[int]:
        """그날 일일공부를 하고 앱에 나온 주제를 준다. 웹·자정이면 빈 목록이다."""
        if way == MIDNIGHT:
            with self.on(offset):
                opened = self.call("post", DAILY, {"length": length}, token=self.token, expect=201)
            with self.on(offset + 1):
                last = self.answer_all(opened.json()["token"], topics=True)
            self.assertEqual((last["finished"], last["topics"]), (True, []))
            return []

        with self.on(offset):
            if way == WEB_DAY:
                last = self.solve(length)
                self.assertEqual((last["finished"], last["topics"]), (True, []))
                return []
            last = self.solve(length, topics=True)
            picked = [t["id"] for t in last["topics"]]
            if way == DONE:
                for topic_id in picked:
                    self.call("post", f"{DAILY}topic/", {"topic": topic_id}, token=self.token)
            elif way == HALF:
                for topic_id in picked:
                    body = {"card": 1, "done": False}
                    self.call("put", f"{PLACES}{topic_id}/", body, token=self.token)
            elif way == WEB_CLOSE:
                self.assertTrue(self.open("")["today"]["done"])
        return picked

    def run_days(self, topic_total: int, days: int, seed: int, *, churn: bool = False) -> Rotation:
        for order in range(4, topic_total + 1):
            make_topic(order)
        dice = random.Random(seed)
        rotation = Rotation()
        self.ways_seen: set[str] = set()
        self.moves: set[str] = set()
        hidden: list[int] = []
        next_order = 100

        offset = 0
        for day in range(days):
            if churn and day % 6 == 5:
                # 바퀴 중간에 새로 공개하거나, 숨기거나, 숨겼던 것을 다시 연다.
                move = dice.choice(("publish", "hide", "reopen"))
                self.moves.add(move)
                if move == "publish":
                    make_topic(next_order)
                    next_order += 1
                elif move == "hide" and len(self.visible()) > 2:
                    victim = dice.choice(sorted(self.visible()))
                    Topic.objects.filter(pk=victim).update(is_reviewed=False)
                    hidden.append(victim)
                elif move == "reopen" and hidden:
                    Topic.objects.filter(pk=hidden.pop(0)).update(is_reviewed=True)

            length = dice.choice((SHORT, MEDIUM, LONG))
            way = dice.choice(WAYS)
            picked = self.live_one_day(offset, length, way)
            self.ways_seen.add(way)
            visible = self.visible()

            if way in (WEB_DAY, MIDNIGHT):
                self.assertEqual(picked, [])
            else:
                self.assertEqual(len(picked), min(COUNT[length], len(visible)), f"{day}일째")
                study = DailyStudy.objects.get(user=self.user, day=self.day0 + timedelta(days=offset))
                self.assertEqual(study.topics_shown, picked, f"{day}일째 나온 주제가 안 남았다")
            rotation.see(day, picked, visible)
            offset += 2 if way == MIDNIGHT else 1
        return rotation

    def assert_rotates(self, rotation: Rotation, topic_total: int) -> None:
        self.assertEqual(rotation.broken, [])
        # 한 바퀴 넘게 돌았는지도 본다. 안 돌았으면 위 검사가 아무것도 안 본 것이다.
        self.assertGreater(len(rotation.sequence), topic_total * 2)
        self.assertEqual(self.ways_seen, set(WAYS), "보는 방식이 모두 한 번은 나와야 한다")

    def test_five_topics_mixed_days(self):
        self.assert_rotates(self.run_days(5, 40, seed=5), 5)

    def test_seven_topics_mixed_days(self):
        self.assert_rotates(self.run_days(7, 45, seed=7), 7)

    def test_nine_topics_mixed_days(self):
        self.assert_rotates(self.run_days(9, 50, seed=9), 9)

    def test_publishing_and_hiding_mid_round(self):
        rotation = self.run_days(7, 60, seed=11, churn=True)
        self.assert_rotates(rotation, 7)
        self.assertEqual(self.moves, {"publish", "hide", "reopen"})

    def test_only_long_course_with_odd_topics(self):
        """30분 과정만 하면 홀수 개에서 바퀴가 늘 그날 둘 사이에서 끝난다."""
        for order in range(4, 6):
            make_topic(order)
        rotation = Rotation()
        for day in range(12):
            picked = self.live_one_day(day, LONG, UNOPENED if day % 2 else HALF)
            rotation.see(day, picked, self.visible())
        self.assertEqual(rotation.broken, [])
        ids = sorted(self.visible())
        self.assertEqual(rotation.sequence, (ids * 5)[:24], "배우는 순서로 한 줄로 돈다")

    def test_without_the_record_the_check_catches_repeats(self):
        """방어를 끈다. 나온 기록을 못 읽으면 안 연 주제가 다음 날 또 나온다.

        이 시험이 빨개지지 않으면 위 시험들은 돌림 순서를 지키지 못한다.
        """
        blind = mock.MagicMock()
        blind.objects.filter.return_value.values_list.return_value = []
        with mock.patch.object(topics, "DailyStudy", blind):
            rotation = self.run_days(5, 20, seed=5)
        self.assertNotEqual(rotation.broken, [])

    def test_without_the_place_the_check_catches_repeats(self):
        """방어를 끈다. 그날 목록의 자리를 버리면 30분 과정에서 바퀴 끝의 주제가 또 나온다."""
        for order in range(4, 6):
            make_topic(order)
        rotation = Rotation()
        same_place = lambda ids: ((0, topic_id) for topic_id in ids)  # noqa: E731
        with mock.patch.object(topics, "enumerate", same_place, create=True):
            for day in range(8):
                rotation.see(day, self.live_one_day(day, LONG, UNOPENED), self.visible())
        self.assertNotEqual(rotation.broken, [])


class RotationEdgeTest(TopicsCase):
    def setUp(self):
        super().setUp()
        self.day0 = calendar_kst.today()

    def on(self, offset: int):
        day = self.day0 + timedelta(days=offset)
        return mock.patch.object(calendar_kst, "today", lambda: day)

    def shown_on(self, offset: int, length: str = SHORT) -> list[int]:
        with self.on(offset):
            return [t["id"] for t in self.solve(length, topics=True)["topics"]]

    def test_same_last_answer_twice(self):
        """응답을 못 받은 앱이 마지막 답을 다시 보냈다. 거절되고 나온 기록은 그대로다."""
        with self.on(0):
            token = self.call("post", DAILY, {"length": SHORT}, token=self.token, expect=201).json()["token"]
            first = {"token": token, "choice_id": _correct_id_of(token), "topics": True}
            token = self.call("post", ANSWER, first, token=self.token).json()["token"]
            last = {"token": token, "choice_id": _correct_id_of(token), "topics": True}
            once = self.call("post", ANSWER, last, token=self.token).json()
            self.call("post", ANSWER, last, token=self.token, expect=400)
            self.assertEqual([t["id"] for t in once["topics"]], [self.first.pk])
            self.assertEqual([t["id"] for t in self.open()["topics"]], [self.first.pk])
        study = DailyStudy.objects.get()
        self.assertEqual((study.topic_ids, study.topics_shown), ([self.first.pk], [self.first.pk]))
        self.assertEqual(self.shown_on(1), [self.second.pk])

    def test_finished_topic_still_counts_as_shown(self):
        """다 본 주제는 판의 남은 목록에서 빠지지만 나온 기록에는 남는다."""
        self.shown_on(0, LONG)
        with self.on(0):
            self.finish(self.first)
            self.finish(self.second)
        study = DailyStudy.objects.get()
        self.assertEqual((study.topic_ids, study.topics_shown), ([], [self.first.pk, self.second.pk]))
        self.assertEqual(self.shown_on(1, LONG), [self.third.pk, self.first.pk])

    def test_last_answer_after_midnight_records_nothing(self):
        with self.on(0):
            token = self.call("post", DAILY, {"length": SHORT}, token=self.token, expect=201).json()["token"]
        with self.on(1):
            while token:
                body = {"token": token, "choice_id": _correct_id_of(token), "topics": True}
                token = self.call("post", ANSWER, body, token=self.token).json()["token"]
        self.assertEqual(DailyStudy.objects.get().topics_shown, [])
        self.assertEqual(self.shown_on(1), [self.first.pk])

    def test_other_peoples_days_do_not_mix(self):
        """다른 사람이 날마다 주제를 봐도 내 돌림은 처음부터다. 반대도 같다."""
        one, two, three = self.first.pk, self.second.pk, self.third.pk
        mine, theirs = self.token, self.token_for(self.make_user("other"))

        def as_(token: str, offset: int, length: str = SHORT) -> list[int]:
            self.token = token
            return self.shown_on(offset, length)

        self.assertEqual([as_(theirs, n, LONG) for n in range(3)], [[one, two], [three, one], [two, three]])
        self.assertEqual(as_(mine, 0), [one])
        self.assertEqual(as_(theirs, 3, LONG), [one, two], "내 0일째 [1] 이 그 사람 돌림에 안 섞인다")
        self.assertEqual(as_(mine, 1), [two])
        self.assertEqual(as_(mine, 2, LONG), [three, one])

    def test_more_slots_than_topics(self):
        """공개 주제가 하나뿐인데 30분 과정이다. 하나만 나오고 다음 날도 그것이 나온다."""
        Topic.objects.exclude(pk=self.first.pk).update(is_reviewed=False)
        self.assertEqual(self.shown_on(0, LONG), [self.first.pk])
        self.assertEqual(self.shown_on(1, LONG), [self.first.pk])

    def test_hidden_topic_reopened_waits_its_turn(self):
        """숨겨져 있던 동안 다른 것이 돌았다. 다시 열리면 가장 오래된 것으로 먼저 나온다."""
        self.assertEqual(self.shown_on(0), [self.first.pk])
        Topic.objects.filter(pk=self.first.pk).update(is_reviewed=False)
        self.assertEqual([self.shown_on(n)[0] for n in (1, 2, 3)], [self.second.pk, self.third.pk, self.second.pk])
        Topic.objects.filter(pk=self.first.pk).update(is_reviewed=True)
        self.assertEqual(self.shown_on(4), [self.first.pk])
        self.assertEqual(self.shown_on(5), [self.third.pk])

    def test_new_topic_mid_round_comes_first(self):
        self.assertEqual(self.shown_on(0), [self.first.pk])
        late = make_topic(50)
        self.assertEqual(self.shown_on(1), [self.second.pk])
        self.assertEqual(self.shown_on(2, LONG), [self.third.pk, late.pk])
        self.assertEqual(self.shown_on(3), [self.first.pk])
