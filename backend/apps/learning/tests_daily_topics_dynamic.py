"""일일공부 끝의 개념 주제를 깨뜨려 보는 시험.

tests_daily_topics.py 가 차례로 온 요청의 규칙을 본다면, 여기는 요청이 겹치거나 모양이
이상할 때를 본다.

- 닫는 순간에 다른 요청이 끼어들 때(순서를 고정한다)
- Postgres 에서 실제 스레드로 같은 판을 동시에 건드릴 때(RaceTest)
- 앱이 보낼 리 없는 값, 표시(topics)의 모양, 주제 수에 따른 쿼리 수

RaceTest 는 누가 이기는지를 단정하지 않는다. 어느 쪽이 이겨도 최종 점수는
맞힌 수 + 보너스 한 번이고, 그날 점수도 같은 값이어야 한다.
"""

from __future__ import annotations

import threading
import unittest
from dataclasses import replace
from unittest import mock

from django.core.cache import cache
from django.db import connection, connections
from django.test import Client, TransactionTestCase
from django.test.utils import CaptureQueriesContext

from apps.accounts.tests_app_contract import ContractCase
from apps.concepts.models import Topic

from . import calendar_kst, daily_study, topics
from .models import STUDY_PLANS, DailyScore, DailyStudy, TopicProgress
from .tests_daily_finish import before_close
from .tests_daily_study import tomorrow
from .tests_daily_study_edge import _correct_id_of, _KeepsCacheTable, seed_words
from .tests_daily_topics import DAILY, LONG, PLACES, SHORT, SMALL, TopicsCase, make_topic

ANSWER, TOPIC = f"{DAILY}answer/", f"{DAILY}topic/"


def right_answer(token: str) -> dict:
    return {"token": token, "choice_id": _correct_id_of(token), "topics": True}


def last_answer(post, length: str) -> dict:
    """일일공부를 열고 마지막 문제만 남긴다. 그 문제에 맞게 답하는 요청 본문을 준다."""
    opened = post(DAILY, {"length": length})
    first = right_answer(opened["token"])
    return right_answer(post(ANSWER, first)["token"])


class AppCase(TopicsCase):
    def post(self, url: str, body: dict) -> dict:
        return self.call("post", url, body, token=self.token, expect=201 if url == DAILY else 200).json()


class InterleavingTest(AppCase):
    """닫는 UPDATE 바로 앞에 다른 요청을 통째로 끼운다."""

    def test_web_visit_slips_in_before_the_last_topic_closes(self):
        self.solve(topics=True)
        with before_close(lambda: self.open("")) as fired:
            done = self.finish(self.first)
        self.assertTrue(fired)
        self.assertEqual((done["finished"], done["study"]["done"]), (True, True))
        score = 2 + STUDY_PLANS[SHORT].bonus
        self.assertEqual((done["study"]["score"], self.day_score()), (score, score))

    def test_topic_slips_in_before_midnight_settlement_closes(self):
        """정산이 판을 읽은 뒤 주제 하나를 마쳤다. 남은 것이 있을 때만 보너스가 없다."""
        for length, bonus in ((SHORT, STUDY_PLANS[SHORT].bonus), (LONG, 0)):
            with self.subTest(length=length):
                DailyStudy.objects.all().delete()
                TopicProgress.objects.all().delete()
                self.solve(length, topics=True)

                def finish_before_midnight():
                    with mock.patch.object(calendar_kst, "today", today):
                        self.finish(self.first)

                today = calendar_kst.today
                with mock.patch.object(calendar_kst, "today", tomorrow()):
                    with before_close(finish_before_midnight) as fired:
                        daily_study.settle_stale(self.user)
                self.assertTrue(fired)
                study = DailyStudy.objects.get()
                self.assertEqual((study.is_done, study.score), (True, 2 + bonus))


class BrokenRequestTest(AppCase):
    def test_all_hidden_while_waiting(self):
        """기다리던 주제가 모두 내려갔다. 제목도 안 나가고, 다시 공개돼도 판은 그대로다."""
        self.solve(LONG, topics=True)
        Topic.objects.update(is_reviewed=False)
        state = self.open()
        self.assertEqual((state["topics"], state["today"]["done"]), ([], True))
        self.assertNotIn(self.first.title, str(state))
        Topic.objects.update(is_reviewed=True)
        self.assertEqual(self.open()["topics"], [])
        self.assertTrue(self.finish(self.first)["finished"])
        self.assertEqual(self.day_score(), 2 + STUDY_PLANS[LONG].bonus)

    def test_finishing_a_topic_hidden_under_the_reader(self):
        """읽는 사이 내려간 주제를 마쳤다. 기록은 안 남기고 공부는 끝난다."""
        self.solve(topics=True)
        Topic.objects.filter(pk=self.first.pk).update(is_reviewed=False)
        done = self.finish(self.first)
        self.assertEqual((done["finished"], done["topics"]), (True, []))
        self.assertEqual(self.day_score(), 2 + STUDY_PLANS[SHORT].bonus)
        self.assertFalse(TopicProgress.objects.exists())

    def test_numbers_too_big_for_the_database(self):
        self.solve(topics=True)
        huge = int("9" * 30)
        for body in ({"topic": huge}, {"topic": 2**63}):
            answer = self.call("post", TOPIC, body, token=self.token).json()
            self.assertFalse(answer["finished"])
        place = {"card": huge, "done": False}
        self.call("put", f"{PLACES}{huge}/", place, token=self.token, expect=404)
        self.assertEqual(
            self.call("put", f"{PLACES}{self.first.pk}/", place, token=self.token).json()["card"], 2
        )

    def test_bodies_of_the_wrong_shape(self):
        self.solve(topics=True)
        place = f"{PLACES}{self.first.pk}/"
        for body in ([], [1], "1", {"topic": 1.0}, {"topic": {}}, "{"):
            with self.subTest(body=body):
                self.call("post", TOPIC, body, token=self.token, expect=400)
                self.call("put", place, body, token=self.token, expect=400)
        self.call("post", TOPIC, {"topic": self.first.pk}, expect=401)
        self.assertFalse(TopicProgress.objects.exists())
        self.assertFalse(DailyStudy.objects.get().is_done)

    def test_only_the_exact_mark_counts(self):
        """표시가 조금이라도 다르면 개념을 모르는 화면이다. 판이 열린 채 남지 않아야 한다."""
        for mark in ("true", 1, None, [True]):
            with self.subTest(mark=mark):
                DailyStudy.objects.all().delete()
                self.assertTrue(self.solve(topics=mark)["finished"])
        for query in ("?topics=true", "?topics=", "?topics=0", "?topics=1&topics=0", "?topics=%00"):
            with self.subTest(query=query):
                DailyStudy.objects.all().delete()
                self.solve(topics=True)
                self.assertTrue(self.open(query)["today"]["done"])

    def test_place_alone_never_ends_the_study(self):
        """익히기에서 끝까지 봐도 일일공부는 POST daily/topic/ 만 끝낸다. 남의 판도 그대로다."""
        self.solve(topics=True)
        self.call("put", f"{PLACES}{self.first.pk}/", {"card": 2, "done": True}, token=self.token)
        self.assertEqual([t["id"] for t in self.open()["topics"]], [self.first.pk])

        mine, self.token = self.token, self.token_for(self.make_user("other"))
        self.solve(topics=True)
        self.assertTrue(self.finish(self.first)["finished"])
        self.token = mine
        self.assertFalse(self.open()["today"]["done"])
        self.assertEqual(self.day_score(), 2)

    def test_failed_pick_leaves_the_last_question_answerable(self):
        """주제를 못 고르면 마지막 답도 없던 일이다. 같은 토큰으로 다시 답할 수 있다."""
        sent = last_answer(self.post, SHORT)
        with mock.patch.object(topics, "pick", side_effect=RuntimeError):
            with self.assertRaises(RuntimeError), self.assertLogs("django.request", "ERROR"):
                self.post(ANSWER, sent)
        self.assertEqual(DailyStudy.objects.get().answered, 1)
        last = self.post(ANSWER, sent)
        self.assertEqual([t["id"] for t in last["topics"]], [self.first.pk])


class QueryCountTest(AppCase):
    def measure(self, left: int) -> list[int]:
        """주제가 left 개 남는 판에서 요청마다 나간 쿼리 수."""
        DailyStudy.objects.all().delete()
        TopicProgress.objects.all().delete()
        with mock.patch.dict(STUDY_PLANS, {SHORT: replace(STUDY_PLANS[SHORT], topic_count=left)}):
            sent = last_answer(self.post, SHORT)
            counts = []
            for act in (
                lambda: self.post(ANSWER, sent),
                self.open,
                lambda: self.finish(self.first),
                lambda: self.call("get", PLACES, token=self.token).json(),
            ):
                with CaptureQueriesContext(connection) as seen:
                    body = act()
                counts.append(len(seen))
                if "topics" in body:
                    self.assertGreaterEqual(len(body["topics"]), left - 1)
        return counts

    def test_same_number_however_many_topics(self):
        few = self.measure(2)
        for order in range(10, 60):
            make_topic(order)
        self.assertEqual(self.measure(12), few)


@unittest.skipUnless(connection.vendor == "postgresql", "Postgres 전용")
class RaceTest(_KeepsCacheTable, TransactionTestCase):
    """실제 요청을 스레드로 겹친다. 판마다 새 사람으로 한다."""

    reset_sequences = True
    ROUNDS = 12

    make_user = ContractCase.make_user
    token_for = ContractCase.token_for

    def setUp(self):
        cache.clear()
        seed_words(30)
        patch = mock.patch.dict(STUDY_PLANS, SMALL)
        patch.start()
        self.addCleanup(patch.stop)
        self.first, self.second = make_topic(1), make_topic(2)

    @staticmethod
    def send(token: str, method: str, url: str, body=None):
        sent = {} if body is None else {"data": body, "content_type": "application/json"}
        return getattr(Client(), method)(url, HTTP_AUTHORIZATION=f"Token {token}", **sent)

    def together(self, token: str, *requests) -> list:
        results = [None] * len(requests)
        barrier = threading.Barrier(len(requests))

        def one(index, request):
            try:
                barrier.wait(timeout=30)
                results[index] = self.send(token, *request)
            except Exception as exc:  # 무엇이 났는지 그대로 본다
                results[index] = exc
            finally:
                connections.close_all()

        threads = [threading.Thread(target=one, args=pair) for pair in enumerate(requests)]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join(timeout=30)
        return results

    def rounds(self, length: str, requests, *, solved: bool = True, name: str = "race"):
        """판을 반복한다. requests(마지막 답) 이 동시에 보낼 요청 목록을 준다."""
        for number in range(self.ROUNDS):
            user = self.make_user(f"{name}{number}")
            token = self.token_for(user)
            sent = last_answer(lambda *post: self.send(token, "post", *post).json(), length)
            if solved:
                self.send(token, "post", ANSWER, sent)
            results = self.together(token, *requests(sent))
            # 예외나 500 이 하나라도 있으면 그대로 보인다.
            self.assertEqual([getattr(r, "status_code", r) for r in results], [200] * len(results))
            yield user, token, results

    def assert_bonus_once(self, user) -> None:
        study = DailyStudy.objects.get(user=user)
        self.assertEqual((study.is_done, study.correct, study.topic_ids), (True, 2, []))
        self.assertEqual(study.score, 2 + study.bonus)
        self.assertEqual(DailyScore.objects.get(user=user).daily_study_score, study.score)

    def finish(self, topic: Topic) -> tuple:
        return "post", TOPIC, {"topic": topic.pk}

    def test_two_topics_at_once(self):
        """서로의 목록을 덮어쓰면 하나가 되살아나 판이 안 닫힌다."""
        both = [self.finish(self.first), self.finish(self.second)]
        for user, _token, results in self.rounds(LONG, lambda _: both):
            self.assert_bonus_once(user)
            self.assertIn(True, [r.json()["finished"] for r in results])
            self.assertEqual(TopicProgress.objects.filter(user=user, done_at=None).count(), 0)
            self.assertEqual(TopicProgress.objects.filter(user=user).count(), 2)

    def test_same_topic_many_times_at_once(self):
        score = 2 + STUDY_PLANS[SHORT].bonus
        for user, _token, results in self.rounds(SHORT, lambda _: [self.finish(self.first)] * 4):
            self.assert_bonus_once(user)
            self.assertEqual(TopicProgress.objects.filter(user=user).count(), 1)
            for result in results:
                body = result.json()
                self.assertEqual((body["finished"], body["study"]["score"]), (True, score))

    def test_topic_and_web_visit_at_once(self):
        pair = [self.finish(self.first), ("get", DAILY)]
        for length in (SHORT, LONG):
            for user, _token, results in self.rounds(length, lambda _: pair, name=length):
                self.assert_bonus_once(user)
                self.assertTrue(results[1].json()["today"]["done"])

    def test_last_answer_and_visit_at_once(self):
        """앱이 새로고침하면 개념이 남고, 웹이 열면 그 자리에서 끝난다. 점수는 같다."""
        for query in ("?topics=1", ""):
            for user, token, _results in self.rounds(
                SHORT,
                lambda sent: [("post", ANSWER, sent), ("get", f"{DAILY}{query}")],
                solved=False,
                name=f"visit{len(query)}x",
            ):
                study = DailyStudy.objects.get(user=user)
                if query:
                    self.assertEqual((study.is_done, study.topic_ids), (False, [self.first.pk]))
                    self.assertEqual(study.score, 2)
                self.send(token, *self.finish(self.first))
                self.assert_bonus_once(user)

    def test_place_and_finish_at_once(self):
        """늦게 온 카드 위치(done: false)가 방금 적은 마침을 지우지 않는다."""
        place = ("put", f"{PLACES}{self.first.pk}/", {"card": 1, "done": False})
        for user, _token, _results in self.rounds(
            SHORT, lambda _: [place, self.finish(self.first), place]
        ):
            self.assert_bonus_once(user)
            self.assertIsNotNone(TopicProgress.objects.get(user=user).done_at)
