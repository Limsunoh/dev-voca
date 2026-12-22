"""빈칸 문제는 뽑은 문장을 몇 개씩 나눠 묻는다(quiz._BLANK_BATCH).

앞 묶음의 문장에 단어가 하나도 없어도 뒤 묶음에서 문제를 만들어야 한다. 묶음을 나누기
전에는 12문장을 한 번에 물었으므로, 뒤쪽 문장에서만 되는 경우가 여기서 빠지면 문장
문제가 예전보다 덜 만들어진다.
"""

from unittest import mock

from django.test import TestCase

from . import quiz
from .models import Sentence, Word
from .quiz import make_blank_question

TERMS = ("stack trace", "breakpoint", "debugger", "core dump", "segfault")


def make_sentence(text: str) -> Sentence:
    return Sentence.objects.create(
        text=text, translation=f"{text} 해석", category="debug", is_reviewed=True
    )


class BlankBatchTest(TestCase):
    def setUp(self):
        for term in TERMS:
            Word.objects.create(term=term, meaning=f"{term} 뜻", category="debug", is_reviewed=True)
        # 앞 묶음을 채울 문장. 단어가 하나도 안 들어 있다.
        self.empty = [make_sentence(f"nothing to see here {i}") for i in range(quiz._BLANK_BATCH)]
        self.last = make_sentence("open the debugger now")

    def ask(self, picked: list[Sentence]):
        """문장 뽑기만 picked 로 고정한다. 오답 보기를 뽑는 것은 그대로 둔다."""
        real = quiz.pick_pooled
        first = True

        def pick(*args, **kwargs):
            nonlocal first
            if first:
                first = False
                return picked
            return real(*args, **kwargs)

        with mock.patch.object(quiz, "pick_pooled", side_effect=pick):
            return make_blank_question(Sentence.objects.visible(), Word.objects.visible())

    def test_a_sentence_after_the_first_batch_still_makes_a_question(self):
        question = self.ask([*self.empty, self.last])

        self.assertIsNotNone(question)
        self.assertEqual(question.source_sentence_id, self.last.pk)
        self.assertEqual(question.prompt, "open the ____ now")

    def test_the_first_batch_that_works_ends_the_search(self):
        """앞 4문장에서 만들어지면 다섯째 문장의 조각은 DB 에 묻지 않는다.

        다섯째 문장이 둘째 묶음에 있어야 하는 시험이라 묶음 크기를 상수에서 읽지 않고
        4 로 고정한다. 상수를 읽으면 12 로 되돌려도 시험이 따라가서 못 잡는다.
        """
        picked = [self.last, *self.empty[:3], make_sentence("a segfault")]

        with mock.patch.object(quiz, "_terms_for", wraps=quiz._terms_for) as lookup:
            question = self.ask(picked)

        self.assertEqual(question.source_sentence_id, self.last.pk)
        self.assertEqual(lookup.call_count, 1)
        self.assertNotIn("segfault", lookup.call_args.args[1])
