"""빈칸 문제를 묶음(quiz._BLANK_BATCH 문장)마다 나눠 물을 때 빠지는 것이 없는가.

뽑은 12문장을 넷씩 나눠 묻고 앞 묶음에서 만들어지면 멈춘다. 여기서 보는 것:

    - 셋째 묶음에서만 되는 경우, 아무 데서도 안 되는 경우(None), 12개보다 적게 뽑힌 경우
    - 여러 묶음에 되는 문장이 있으면 뽑힌 순서로 앞의 것이 이긴다(나누기 전과 같다)
    - 후보 수 상한(_MAX_CANDIDATES)은 묶음마다 센다. 앞 묶음이 상한을 채워도 뒤 묶음
      문장은 물어본다
    - 검수 안 된 단어만 든 앞 묶음은 건너뛰고, 정답·보기에 그 단어가 안 나온다
    - 문장 문제풀기(/api/vocab/sentences/quiz/)와 90초 한 판(/api/learning/rounds/)에서
      셋째 묶음의 빈칸이 실제로 나가고 맞게 채점된다
"""

from __future__ import annotations

from unittest import mock

from django.test import TestCase

from apps.accounts.tests_app_contract import ContractCase
from apps.learning.tests_abuse import answer_id_of as round_answer_of
from apps.learning.tests_abuse import forced_kind
from apps.learning.tests_app_contract import ROUND_ANSWER, ROUND_START

from . import quiz
from .models import Sentence, Word
from .quiz import _term_candidates, make_blank_question
from .tests_app_contract import SENTENCE_GRADE, SENTENCE_QUESTION

QUIZ_URL = "/api/vocab/sentences/quiz/"
GRADE_URL = "/api/vocab/sentences/grade/"
ROUNDS = "/api/learning/rounds/"

TERMS = ("stack trace", "breakpoint", "debugger", "core dump", "segfault", "heap dump")


def make_sentence(text: str, reviewed: bool = True) -> Sentence:
    return Sentence.objects.create(
        text=text, translation=f"{text} 해석", category="debug", is_reviewed=reviewed
    )


def forced_pick(picked: list[Sentence]):
    """빈칸 문제가 문장 12개를 고르는 자리만 picked 로 바꾼다. 나머지 뽑기는 그대로다."""
    real = quiz.pick_pooled

    def pick(queryset, count, *args, **kwargs):
        if queryset.model is Sentence and count == 12:
            return list(picked)
        return real(queryset, count, *args, **kwargs)

    return mock.patch.object(quiz, "pick_pooled", side_effect=pick)


class _BlankCase(TestCase):
    def setUp(self):
        self.words = {
            term: Word.objects.create(
                term=term, meaning=f"{term} 뜻", category="debug", is_reviewed=True
            )
            for term in TERMS
        }
        self.empty = [make_sentence(f"nothing to see here {i}") for i in range(12)]

    def ask(self, picked: list[Sentence]):
        with (
            forced_pick(picked),
            mock.patch.object(quiz, "_terms_for", wraps=quiz._terms_for) as lookup,
        ):
            made = make_blank_question(Sentence.objects.visible(), Word.objects.visible())
        return made, lookup


class BlankBatchEdgeTest(_BlankCase):
    def test_only_the_third_batch_works(self):
        """앞 두 묶음(8문장)에 단어가 없고 셋째 묶음 셋째 문장에만 있다."""
        works = make_sentence("attach the debugger first")
        picked = [*self.empty[:10], works, self.empty[10]]

        made, lookup = self.ask(picked)

        self.assertIsNotNone(made, "셋째 묶음의 문장을 안 봤다")
        self.assertEqual(made.source_sentence_id, works.pk)
        self.assertEqual(made.answer_id, self.words["debugger"].pk)
        self.assertEqual(made.prompt, "attach the ____ first")
        self.assertEqual(lookup.call_count, 3)

    def test_no_batch_works_gives_none_after_asking_each_once(self):
        made, lookup = self.ask(self.empty)

        self.assertIsNone(made)
        self.assertEqual(lookup.call_count, 3)

    def test_fewer_than_twelve_picked_still_reach_the_last_one(self):
        """뽑힌 문장이 6개면 4 + 2 로 나눈다. 마지막 묶음이 덜 차도 본다."""
        works = make_sentence("a segfault again")
        made, lookup = self.ask([*self.empty[:5], works])

        self.assertEqual(made.source_sentence_id, works.pk)
        self.assertEqual(lookup.call_count, 2)

    def test_a_single_picked_sentence(self):
        works = make_sentence("read the core dump")
        made, lookup = self.ask([works])

        self.assertEqual(made.source_sentence_id, works.pk)
        self.assertEqual(lookup.call_count, 1)

    def test_the_earlier_picked_sentence_wins_across_batches(self):
        """둘째 묶음과 셋째 묶음에 모두 되는 문장이 있으면 둘째 묶음 것이다."""
        second = make_sentence("set a breakpoint here")
        third = make_sentence("print the stack trace")
        picked = [*self.empty[:4], second, *self.empty[4:7], third, *self.empty[7:10]]

        made, lookup = self.ask(picked)

        self.assertEqual(made.source_sentence_id, second.pk)
        self.assertEqual(lookup.call_count, 2)

    def test_the_candidate_cap_restarts_for_each_batch(self):
        """앞 묶음이 상한을 채워도 뒤 묶음의 문장은 물어본다.

        상한을 앞 묶음 두 문장의 후보 합으로 낮춘다. 그러면 앞 묶음의 셋째·넷째는 넘쳐
        빠지고, 12문장을 한데 셌다면 뒤 묶음 문장도 모두 빠진다.
        """
        fillers = [
            make_sentence(f"alpha{i} bravo{i} charlie{i} delta{i} echo{i} foxtrot{i}")
            for i in range(4)
        ]
        works = make_sentence("dump heap dump now")
        cap = len(_term_candidates(fillers[0].text) | _term_candidates(fillers[1].text))
        self.assertLess(len(_term_candidates(works.text)), cap)

        with mock.patch.object(quiz, "_MAX_CANDIDATES", cap):
            made, lookup = self.ask([*fillers, works])

        self.assertIsNotNone(made, "뒤 묶음이 앞 묶음의 상한에 막혔다")
        self.assertEqual(made.answer_id, self.words["heap dump"].pk)
        for call in lookup.call_args_list:
            self.assertLessEqual(len(call.args[1]), cap)


class BlankBatchGateTest(_BlankCase):
    """검수 게이트. 앞 묶음에 검수 안 된 단어만 든 문장이 있을 때."""

    def test_an_unreviewed_term_in_the_first_batch_is_never_the_answer(self):
        hidden = Word.objects.create(
            term="kernel panic", meaning="숨은 뜻", category="debug", is_reviewed=False
        )
        trap = make_sentence("a kernel panic at boot")
        works = make_sentence("attach the debugger first")
        picked = [trap, *self.empty[:8], works]

        made, _ = self.ask(picked)

        self.assertEqual(made.source_sentence_id, works.pk)
        self.assertNotIn(hidden.pk, [c.id for c in made.choices])

    def test_an_unreviewed_sentence_is_never_a_prompt(self):
        """뽑는 자리를 고정하지 않고 실제 뽑기로 여러 번 낸다. 숨은 문장도 단어가 든다."""
        Sentence.objects.filter(pk__in=[s.pk for s in self.empty]).delete()
        hidden = make_sentence("never attach the debugger in prod", reviewed=False)
        shown = make_sentence("set a breakpoint here")

        for _ in range(20):
            made = make_blank_question(Sentence.objects.visible(), Word.objects.visible())
            self.assertIsNotNone(made)
            self.assertNotEqual(made.source_sentence_id, hidden.pk)
            self.assertEqual(made.source_sentence_id, shown.pk)


class BlankBatchHttpTest(ContractCase):
    """사용자 경로 둘에서 셋째 묶음의 빈칸이 나가고 채점된다."""

    def setUp(self):
        super().setUp()
        self.words = {
            term: Word.objects.create(
                term=term, meaning=f"{term} 뜻", category="debug", is_reviewed=True
            )
            for term in TERMS
        }
        # 한 판의 단어 문제·오답 보기용. 빈칸 문제와 상관없다.
        Word.objects.bulk_create(
            Word(term=f"fill{i}", meaning=f"뜻{i}", description="설명", is_reviewed=True)
            for i in range(30)
        )
        self.empty = [make_sentence(f"nothing to see here {i}") for i in range(10)]
        self.works = make_sentence("attach the debugger first")
        self.picked = [*self.empty, self.works]

    def test_the_sentence_quiz_serves_and_grades_a_third_batch_blank(self):
        with forced_pick(self.picked):
            body = self.call("get", f"{QUIZ_URL}?kind=blank").json()
        self.assert_shape(body, SENTENCE_QUESTION)
        self.assertEqual(body["kind"], quiz.QuizKind.BLANK)
        self.assertEqual(body["source_sentence_id"], self.works.pk)
        self.assertEqual(body["prompt"], "attach the ____ first")
        self.assertEqual(body["answer_type"], quiz.TARGET_WORD)

        answer = self.words["debugger"].pk
        self.assertIn(answer, [c["id"] for c in body["choices"]])
        graded = self.call("post", GRADE_URL, {"token": body["token"], "picked": answer}).json()
        self.assert_shape(graded, SENTENCE_GRADE)
        self.assertTrue(graded["correct"])
        self.assertEqual(graded["word"]["term"], "debugger")

        wrong = next(c["id"] for c in body["choices"] if c["id"] != answer)
        graded = self.call("post", GRADE_URL, {"token": body["token"], "picked": wrong}).json()
        self.assertFalse(graded["correct"])

    def test_a_round_serves_and_grades_a_third_batch_blank(self):
        with forced_kind(quiz.QuizKind.BLANK), forced_pick(self.picked):
            start = self.call("post", ROUNDS, expect=201).json()
        self.assert_shape(start, ROUND_START)
        self.assertEqual(start["question"]["kind"], quiz.QuizKind.BLANK)
        self.assertEqual(start["question"]["prompt"], "attach the ____ first")

        answer = round_answer_of(start["token"])
        self.assertEqual(answer, self.words["debugger"].pk)
        answered = self.call(
            "post", f"{ROUNDS}answer/", {"token": start["token"], "choice_id": answer}
        ).json()
        self.assert_shape(answered, ROUND_ANSWER)
        self.assertTrue(answered["result"]["correct"])
        self.assertEqual(answered["result"]["answer_text"], "debugger")
