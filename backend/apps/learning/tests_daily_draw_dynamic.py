"""일일공부 묶음 뽑기(_draw_chunk)를 떼어 낸 뒤에도 카드와 문제가 맞물리는가.

start·resume·answer 가 issue_chunk 대신 _draw_chunk 를 부르고, 뒤따르던
refresh_from_db 를 지웠다. 그래서 판 행이 바뀌는 길(새로 뽑음, 동시 요청에 짐,
묶음을 못 채움)마다 _draw_chunk 안에서 판을 다시 읽어야 한다. 안 읽으면 메모리의
판이 옛 값이라 _study_scope 가 "아직 안 뽑았다" 로 읽고 전체에서 문제를 낸다.
화면에 보인 카드와 무관한 단어가 정답이 된다.

여기서 보는 것:

    - _draw_chunk 의 돌려주는 값 셋(단어, None, 빈 목록)과 issue_chunk 가 그것을 쓰는 법
    - 동시 요청에 진 쪽이 이긴 쪽의 묶음으로 문제를 내는가(순서를 고정해 재현)
    - 실제 두 연결로 GET 둘이 같은 묶음을 뽑으려 할 때
    - 묶음을 못 채운 판이 응답에도 줄어든 학습분을 싣는가
    - 저장된 문제가 무효가 된 판을 묶음 안에서 이어 열 때 카드를 읽지 않는가
    - 세 길이를 앱처럼(토큰, ?topics=1) 끝까지 풀며 GET 을 섞을 때 응답 모양과 맞물림,
      그리고 검수 안 된 단어·문장이 한 번도 안 나오는가
"""

from __future__ import annotations

import threading
import unittest
from unittest import mock

from django.db import connection
from django.test import TestCase, TransactionTestCase

from apps.accounts.tests_app_contract import ContractCase
from apps.vocab import quiz
from apps.vocab.models import Sentence, Word

from . import daily_study
from .models import STUDY_PLANS, DailyScore, DailyStudy, StudyLength
from .tests_app_contract import DAILY_ANSWER, DAILY_START, DAILY_STATE, DAILY_TOPIC_DONE
from .tests_daily_learn_http import answer_id_of
from .tests_daily_study import ANSWER_URL, START_URL, make_user, seed_words
from .tests_daily_study_edge import _KeepsCacheTable
from .tests_daily_topics import make_topic
from .tests_review_race import _run_threads

SHORT = StudyLength.SHORT


def chunk_ids(study: DailyStudy, index: int) -> list[int]:
    """index 번째 묶음으로 저장된 단어 id."""
    size = study.chunk_size
    return list(study.learned_ids[index * size : (index + 1) * size])


def answer_through_http(client, token: str, choice_id: int) -> dict:
    res = client.post(ANSWER_URL, {"token": token, "choice_id": choice_id}, "application/json")
    if res.status_code != 200:
        raise AssertionError(res.content.decode("utf-8", "replace")[:300])
    return res.json()


class _StudyCase(TestCase):
    def setUp(self):
        seed_words()
        self.user = make_user("draw")
        self.client.force_login(self.user)

    def start(self) -> dict:
        res = self.client.post(START_URL, {"length": SHORT}, "application/json")
        self.assertEqual(res.status_code, 201, res.content)
        return res.json()

    def study(self) -> DailyStudy:
        return DailyStudy.objects.get(user=self.user)


class DrawReturnTest(_StudyCase):
    """_draw_chunk 가 돌려주는 값 셋과 issue_chunk 가 그것을 단어로 바꾸는 법."""

    def test_an_already_drawn_chunk_gives_none_and_issue_chunk_reads_it(self):
        """이미 뽑힌 묶음이면 None 이고 단어를 읽지 않는다. issue_chunk 는 그 묶음을 준다."""
        self.start()
        study = self.study()

        with mock.patch.object(
            daily_study, "_words_in_order", wraps=daily_study._words_in_order
        ) as read:
            self.assertIsNone(daily_study._draw_chunk(study))
        self.assertEqual(read.call_count, 0)

        issued = daily_study.issue_chunk(study)
        self.assertEqual([w.pk for w in issued], chunk_ids(study, 0))
        self.assertEqual(self.study().issued_chunks, 1, "이미 뽑은 묶음을 또 뽑았다")

    def test_outside_the_learning_part_both_give_an_empty_list(self):
        """학습분을 지난 판은 [] 다. None 이 아니어야 issue_chunk 가 카드를 안 찾는다."""
        self.start()
        plan = STUDY_PLANS[SHORT]
        DailyStudy.objects.filter(user=self.user).update(answered=plan.from_study)
        study = self.study()

        self.assertEqual(daily_study._draw_chunk(study), [])
        self.assertEqual(daily_study.issue_chunk(study), [])

    def test_a_new_draw_returns_the_words_it_saved_and_refreshes_the_study(self):
        """새로 뽑으면 그 단어를 주고, 메모리의 판도 저장한 값으로 바뀐다."""
        self.start()
        DailyStudy.objects.filter(user=self.user).update(answered=2)
        study = self.study()
        self.assertEqual(study.issued_chunks, 1)

        picked = daily_study._draw_chunk(study)

        self.assertEqual([w.pk for w in picked], chunk_ids(study, 1))
        self.assertEqual(study.issued_chunks, 2, "새로 뽑은 뒤 메모리의 판을 다시 읽지 않았다")
        self.assertEqual(study.learned_ids, self.study().learned_ids)

    def test_a_partial_chunk_gives_an_empty_list_and_shrinks_the_study(self):
        """묶음을 못 채우면 [] 이고, 메모리의 판도 줄어든 학습분을 안다."""
        self.start()
        DailyStudy.objects.filter(user=self.user).update(answered=2)
        study = self.study()
        one = Word.objects.visible().exclude(pk__in=study.learned_ids)[:1]

        with mock.patch.object(daily_study, "_pick_for_study", return_value=list(one)):
            self.assertEqual(daily_study._draw_chunk(study), [])

        self.assertEqual(study.chunk_count, 1)
        self.assertEqual(study.issued_chunks, 1)


class DrawnWordsReuseTest(_StudyCase):
    """방금 뽑은 묶음은 learn_targets 가 다시 읽지 않는다. 묶음이 다르면 DB 에서 읽는다."""

    def test_a_fresh_draw_is_given_back_without_a_query(self):
        self.start()
        DailyStudy.objects.filter(user=self.user).update(answered=2)
        study = self.study()
        picked = daily_study._draw_chunk(study)

        with self.assertNumQueries(0):
            words = daily_study.learn_targets(study)

        self.assertEqual([w.pk for w in words], chunk_ids(study, 1))
        self.assertEqual([w.pk for w in words], [w.pk for w in picked])

    def test_another_chunk_is_read_from_the_db(self):
        """판이 다음 묶음으로 넘어간 뒤에는 붙여 둔 옛 묶음을 쓰지 않는다."""
        self.start()
        DailyStudy.objects.filter(user=self.user).update(answered=2)
        study = self.study()
        daily_study._draw_chunk(study)
        DailyStudy.objects.filter(user=self.user).update(answered=4)
        daily_study._draw_chunk(self.study())
        study.refresh_from_db()

        words = daily_study.learn_targets(study)

        self.assertEqual([w.pk for w in words], chunk_ids(study, 2))

    def test_the_boundary_answer_does_not_read_the_cards_again(self):
        """묶음이 넘어가는 답의 카드는 방금 저장한 묶음이고, 단어를 다시 읽지 않는다."""
        token = self.start()["token"]
        token = answer_through_http(self.client, token, answer_id_of(token))["token"]

        with mock.patch.object(
            daily_study, "_words_in_order", wraps=daily_study._words_in_order
        ) as read:
            data = answer_through_http(self.client, token, answer_id_of(token))

        self.assertEqual(read.call_count, 0)
        self.assertEqual([c["id"] for c in data["learning"]], chunk_ids(self.study(), 1))


class LostRaceTest(_StudyCase):
    """동시에 온 다른 요청이 같은 묶음을 먼저 뽑았을 때. 순서를 고정해 재현한다.

    _pick_for_study 가 도는 사이(실제로 수십 ms)에 다른 요청이 같은 묶음을 저장해 둔다.
    그러면 이쪽의 조건부 UPDATE 가 0 행이 된다. 이쪽은 이긴 쪽의 묶음으로 문제를 내야 한다.
    """

    def interleave(self):
        """첫 뽑기 도중에 다른 요청이 같은 묶음을 먼저 저장하게 한다."""
        real = daily_study._pick_for_study
        state = {"raced": False}

        def pick(study):
            if not state["raced"]:
                state["raced"] = True
                rival = DailyStudy.objects.get(pk=study.pk)
                self.assertIsNotNone(daily_study._draw_chunk(rival), "상대가 뽑지 못했다")
            return real(study)

        return mock.patch.object(daily_study, "_pick_for_study", side_effect=pick)

    def test_the_loser_reads_the_winner_s_chunk(self):
        self.start()
        DailyStudy.objects.filter(user=self.user).update(answered=2)
        study = self.study()

        with self.interleave():
            self.assertIsNone(daily_study._draw_chunk(study))

        saved = self.study()
        self.assertEqual(saved.issued_chunks, 2)
        self.assertEqual(len(saved.learned_ids), 4, "진 쪽이 묶음을 또 이어붙였다")
        self.assertEqual(study.learned_ids, saved.learned_ids, "진 쪽이 판을 다시 읽지 않았다")
        self.assertEqual(study.issued_chunks, 2)

    def test_an_answer_that_lost_the_draw_asks_from_the_winner_s_chunk(self):
        """묶음 경계의 답이 뽑기에서 져도 응답의 카드와 문제는 이긴 쪽 묶음이다."""
        token = self.start()["token"]
        token = answer_through_http(self.client, token, answer_id_of(token))["token"]

        with self.interleave():
            data = answer_through_http(self.client, token, answer_id_of(token))

        saved = self.study()
        winner = chunk_ids(saved, 1)
        self.assertEqual(len(saved.learned_ids), 4)
        self.assertEqual([c["id"] for c in data["learning"]], winner)
        self.assertIn(answer_id_of(data["token"]), winner, "카드와 무관한 단어로 문제가 나갔다")


@unittest.skipUnless(connection.vendor == "postgresql", "Postgres 전용")
class TwoGetsRaceTest(_KeepsCacheTable, TransactionTestCase):
    """실제 두 연결에서 GET 둘이 아직 안 뽑힌 묶음을 함께 뽑으려 할 때.

    정상 흐름에서는 답하기가 다음 묶음을 뽑아 둔다. 뽑기가 빠진 판(저장된 문제가 없는
    옛 판, 다음 문제를 못 심은 판)은 GET 이 뽑는다. 둘이 동시에 오면 둘 다 _pick_for_study
    까지 가게 장벽을 세운다. 누가 이기든 묶음은 하나만 붙고, 두 응답의 문제는 모두 그
    묶음에서 나와야 한다.
    """

    def setUp(self):
        seed_words()
        self.user = make_user("draw-race")
        self.client.force_login(self.user)
        res = self.client.post(START_URL, {"length": SHORT}, "application/json")
        self.assertEqual(res.status_code, 201, res.content)
        # 첫 묶음을 다 풀었는데 다음 묶음을 아직 안 뽑은 판.
        DailyStudy.objects.filter(user=self.user).update(answered=2, step=2, question=None)

    def test_two_gets_add_one_chunk_and_both_ask_from_it(self):
        real = daily_study._pick_for_study
        barrier = threading.Barrier(2, timeout=10)

        def pick(study):
            picked = real(study)
            barrier.wait()
            return picked

        def one_get():
            from django.test import Client

            client = Client()
            client.force_login(self.user)
            res = client.get(START_URL)
            return res.status_code, res.json()

        with mock.patch.object(daily_study, "_pick_for_study", side_effect=pick):
            results = _run_threads(one_get, one_get)

        for outcome in results:
            self.assertEqual(outcome[0], "ok", outcome)
            self.assertEqual(outcome[1][0], 200, outcome)

        saved = DailyStudy.objects.get(user=self.user)
        self.assertEqual(saved.issued_chunks, 2)
        self.assertEqual(len(saved.learned_ids), 4, "두 GET 이 묶음을 둘 다 붙였다")
        winner = chunk_ids(saved, 1)
        for _, (_, body), _ in results:
            self.assertEqual([c["id"] for c in body["learning"]], winner)
            self.assertIn(answer_id_of(body["token"]), winner, "진 쪽이 전체에서 문제를 냈다")


class PartialChunkHttpTest(_StudyCase):
    """후보가 모자라 다음 묶음을 못 채우는 판."""

    def test_the_boundary_answer_reports_the_shrunk_plan_and_finishes_the_run(self):
        token = self.start()["token"]
        token = answer_through_http(self.client, token, answer_id_of(token))["token"]

        real = daily_study._pick_for_study

        def short(study):
            return real(study)[:1] if study.issued_chunks == 1 else real(study)

        with mock.patch.object(daily_study, "_pick_for_study", side_effect=short):
            data = answer_through_http(self.client, token, answer_id_of(token))

        self.assertEqual(data["learning"], [])
        self.assertIsNotNone(data["token"], "묶음을 못 채웠다고 판이 끝났다")
        self.assertEqual(data["study"]["chunk_count"], 1, "응답이 줄기 전 학습분을 싣는다")
        self.assertEqual(data["study"]["chunk_index"], 0)

        # 남은 문제는 전체에서 나오고 끝까지 풀린다.
        token = data["token"]
        while token:
            data = answer_through_http(self.client, token, answer_id_of(token))
            self.assertEqual(data["learning"], [])
            token = data["token"]
        study = self.study()
        self.assertTrue(study.is_done)
        self.assertEqual(study.answered, STUDY_PLANS[SHORT].total)
        self.assertEqual(len(study.learned_ids), 2)

    def test_a_first_chunk_that_cannot_fill_starts_without_learning(self):
        with mock.patch.object(daily_study, "preview_words", return_value=[]):
            body = self.start()

        self.assertEqual(body["learning"], [])
        self.assertEqual(body["study"]["chunk_size"], 0)
        self.assertEqual(body["study"]["chunk_count"], 0)
        self.assertIsNotNone(body["token"])

        res = self.client.get(START_URL)
        self.assertEqual(res.status_code, 200, res.content)
        self.assertEqual(res.json()["learning"], [])
        self.assertEqual(res.json()["question"], body["question"])


class HiddenQuestionResumeTest(_StudyCase):
    """저장된 문제의 보기가 검수 취소된 판을 묶음 안에서 이어 열 때."""

    def test_a_mid_chunk_resume_asks_from_the_chunk_without_reading_cards(self):
        token = self.start()["token"]
        data = answer_through_http(self.client, token, answer_id_of(token))
        self.assertEqual(data["learning"], [])
        study = self.study()
        before = (list(study.learned_ids), study.issued_chunks)

        # 묶음 밖의 보기 하나를 검수 취소한다. 저장된 문제를 그대로 못 낸다.
        outside = next(
            c["id"] for c in data["question"]["choices"] if c["id"] not in study.learned_ids
        )
        Word.objects.filter(pk=outside).update(is_reviewed=False)

        # _words_in_order 로 세면 안 된다. GET 은 홈의 오늘의 단어(today_words)를 늘 읽는다.
        with mock.patch.object(
            daily_study, "learn_targets", wraps=daily_study.learn_targets
        ) as read:
            res = self.client.get(START_URL)

        self.assertEqual(res.status_code, 200, res.content)
        body = res.json()
        self.assertEqual(read.call_count, 0, "묶음 안 GET 이 카드 단어를 읽었다")
        self.assertEqual(body["learning"], [])
        self.assertNotIn(outside, [c["id"] for c in body["question"]["choices"]])
        self.assertIn(answer_id_of(body["token"]), chunk_ids(study, 0))
        study = self.study()
        self.assertEqual((list(study.learned_ids), study.issued_chunks), before)

        # 다시 열어도 같은 문제다(새로 뽑은 것이 저장됐다).
        again = self.client.get(START_URL).json()
        self.assertEqual(again["question"], body["question"])

    def test_a_chunk_start_resume_after_unreview_shows_only_visible_cards(self):
        """묶음 첫 자리에서 정답 카드가 검수 취소되면 카드와 새 문제가 남은 것으로 맞물린다."""
        token = self.start()["token"]
        token = answer_through_http(self.client, token, answer_id_of(token))["token"]
        data = answer_through_http(self.client, token, answer_id_of(token))
        study = self.study()
        gone = answer_id_of(data["token"])
        self.assertIn(gone, chunk_ids(study, 1))
        Word.objects.filter(pk=gone).update(is_reviewed=False)

        body = self.client.get(START_URL).json()

        cards = [c["id"] for c in body["learning"]]
        self.assertNotIn(gone, cards)
        self.assertEqual(cards, [i for i in chunk_ids(study, 1) if i != gone])
        self.assertIn(answer_id_of(body["token"]), cards)
        self.assertNotIn(gone, [c["id"] for c in body["question"]["choices"]])
        self.assertEqual(self.study().issued_chunks, 2, "검수 취소로 묶음을 또 뽑았다")


class AppFullRunTest(ContractCase):
    """앱처럼(토큰, ?topics=1, topics: true) 세 길이를 끝까지 푼다. 사이사이 GET 을 섞는다.

    검수 안 된 단어와 문장을 검수된 것만큼 넣어 둔다. 판 하나에서 카드·보기·지문을
    수백 개 꺼내므로, 검수 게이트가 빠지면 여기서 반드시 섞여 나온다.
    """

    def setUp(self):
        super().setUp()
        seed_words()
        Word.objects.bulk_create(
            Word(term=f"hiddenword{i}", meaning=f"숨은 뜻{i}", description="숨은 설명")
            for i in range(120)
        )
        self.hidden_words = set(Word.objects.filter(is_reviewed=False).values_list("pk", flat=True))
        terms = list(Word.objects.visible().values_list("term", flat=True)[:20])
        self.shown_sentences = set()
        self.hidden_sentences = set()
        for i, term in enumerate(terms):
            shown = Sentence.objects.create(
                text=f"Run {term} before release {i}.",
                translation=f"릴리스 전에 {term} {i}",
                context=f"릴리스 {i}",
                is_reviewed=True,
            )
            hidden = Sentence.objects.create(
                text=f"Never run {term} or hiddenword{i} on prod {i}.",
                translation=f"숨은 문장 {i}",
                context=f"숨은 상황 {i}",
            )
            self.shown_sentences.add(shown.pk)
            self.hidden_sentences.add(hidden.pk)
        self.user = self.make_user("draw-app")
        self.token = self.token_for(self.user)
        self.topics = [make_topic(n) for n in (1, 2, 3)]

    def get(self) -> dict:
        body = self.call("get", f"{START_URL}?topics=1", token=self.token).json()
        self.assert_shape(body, DAILY_STATE)
        return body

    def check_question(self, token: str, question: dict) -> int:
        """보기·지문이 검수된 것뿐인지 보고 정답 id 를 준다."""
        ids = [c["id"] for c in question["choices"]]
        saved = DailyStudy.objects.get(user=self.user).question
        if saved["state"]["q"]["tt"] == quiz.TARGET_WORD:
            self.assertFalse(set(ids) & self.hidden_words, "검수 안 된 단어가 보기로 나갔다")
        else:
            self.assertFalse(set(ids) & self.hidden_sentences, "검수 안 된 문장이 보기로 나갔다")
        source = saved.get("source_sentence_id")
        if source is not None:
            self.assertIn(source, self.shown_sentences, "검수 안 된 문장이 지문으로 나갔다")
        answer = answer_id_of(token)
        self.assertIn(answer, ids)
        return answer

    def run_length(self, length: str):
        plan = STUDY_PLANS[length]
        started = self.call("post", START_URL, {"length": length}, token=self.token, expect=201)
        body = started.json()
        self.assert_shape(body, DAILY_START)

        token, question, learning = body["token"], body["question"], body["learning"]
        shown_cards: list[int] = []
        answered = 0
        correct = 0
        while token:
            study = DailyStudy.objects.get(user=self.user)
            in_learning = answered < plan.from_study
            chunk = answered // plan.chunk_size

            cards = [c["id"] for c in learning]
            self.assertFalse(set(cards) & self.hidden_words, "검수 안 된 단어가 카드로 나갔다")
            if in_learning and answered % plan.chunk_size == 0:
                self.assertEqual(
                    cards, chunk_ids(study, chunk), f"{answered}번째: 카드가 묶음과 다르다"
                )
                shown_cards += cards
            else:
                self.assertEqual(cards, [], f"{answered}번째: 묶음 안인데 카드가 왔다")

            answer = self.check_question(token, question)
            if in_learning:
                self.assertIn(answer, chunk_ids(study, chunk), f"{answered}번째: 묶음 밖 정답")

            # 짝수 자리에서 화면을 새로 연다. 같은 문제·같은 카드여야 한다.
            if answered % 2 == 0:
                again = self.get()
                self.assertEqual(
                    again["question"], question, f"{answered}번째: GET 이 문제를 바꿨다"
                )
                self.assertEqual(
                    again["learning"], learning, f"{answered}번째: GET 이 카드를 바꿨다"
                )
                self.assertEqual(answer_id_of(again["token"]), answer)
                token = again["token"]

            # 셋에 하나는 틀린다. 틀린 답도 같은 흐름이어야 한다.
            pick = (
                answer
                if answered % 3
                else next(c["id"] for c in question["choices"] if c["id"] != answer)
            )
            correct += pick == answer
            data = self.call(
                "post",
                ANSWER_URL,
                {"token": token, "choice_id": pick, "topics": True},
                token=self.token,
            ).json()
            self.assert_shape(data, DAILY_ANSWER)
            self.assertEqual(data["result"]["correct"], pick == answer)
            answered += 1
            self.assertEqual(data["study"]["answered"], answered)
            token, question, learning = data["token"], data["question"], data["learning"]

        self.assertEqual(answered, plan.total)
        self.assertFalse(data["finished"], "개념이 남았는데 끝났다")
        self.assertEqual(len(data["topics"]), plan.topic_count)

        study = DailyStudy.objects.get(user=self.user)
        self.assertEqual(study.issued_chunks, plan.chunk_count)
        self.assertEqual(len(study.learned_ids), plan.from_study)
        self.assertEqual(len(set(study.learned_ids)), plan.from_study, "묶음끼리 단어가 겹친다")
        self.assertEqual(
            shown_cards, list(study.learned_ids), "보여 준 카드와 저장한 묶음이 다르다"
        )

        # 문제를 다 푼 뒤의 GET(?topics=1) 은 판을 닫지 않고 같은 주제를 준다.
        self.assertEqual(self.get()["topics"], data["topics"])
        for topic in data["topics"]:
            done = self.call(
                "post", f"{START_URL}topic/", {"topic": topic["id"]}, token=self.token
            ).json()
            self.assert_shape(done, DAILY_TOPIC_DONE)
        self.assertTrue(done["finished"])
        self.assertEqual(done["study"]["score"], correct + plan.bonus)
        self.assertEqual(
            DailyScore.objects.get(user=self.user).daily_study_score, correct + plan.bonus
        )

    def test_short(self):
        self.run_length(StudyLength.SHORT)

    def test_medium(self):
        self.run_length(StudyLength.MEDIUM)

    def test_long(self):
        self.run_length(StudyLength.LONG)
