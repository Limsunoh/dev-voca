"""Android 앱이 읽는 응답의 모양을 고정한다 - 단어·문장·소리내어 읽기(vocab).

왜 있는지와 모양을 적는 법은 apps/accounts/tests_app_contract.py 머리에 있다.

여기서 눈여겨볼 차이: 단어 문제와 문장 문제는 칸이 다르다. 문장 쪽에만 answer_type,
source_sentence_id, sentence_kind 가 있고, 문장 채점은 정답이 단어인지 문장인지에 따라
word 나 sentence 중 하나만 온다.
"""

from __future__ import annotations

from apps.accounts.tests_app_contract import (
    DETAIL,
    ContractCase,
    ListOf,
    Nullable,
    OneOf,
    page_of,
)

from .models import DailyPhrase, Sentence, Word

WORDS = "/api/vocab/words/"
SENTENCES = "/api/vocab/sentences/"
TALK = "/api/vocab/talk/"


# GET words/categories/, words/difficulties/, words/exam_subjects/,
#     sentences/categories/, sentences/kinds/, sentences/difficulties/ 의 항목.
# 고르는 값 하나다. 난이도처럼 숫자인 것도 value 는 글자로 온다. 쪽으로 나뉘지 않는다.
OPTION = {"value": str, "label": str}

# GET words/ 의 항목(쪽으로 나뉨, page_of). 로그인 없이 된다.
WORD_ROW = {
    "id": int,
    "term": str,
    "pronunciation": str,
    "reading": str,
    "meaning": str,
    "aliases": str,
    "difficulty": int,
    "difficulty_label": str,
    "category": str,
    "category_label": str,
    "is_exam": bool,
    "exam_subject": str,
    "exam_subject_label": str,
}

# GET words/<id>/. 목록의 aliases 는 없다. topics 는 이 단어가 나오는 개념 주제다(대개 비어 있다).
# 넷(source, is_reviewed, created_at, updated_at)은 관리 화면이 쓰는 칸이다. 응답에는
# 오지만 앱은 읽지 않는다. 앱의 응답 클래스에 넣지 않는다.
WORD_DETAIL = {
    "id": int,
    "term": str,
    "pronunciation": str,
    "reading": str,
    "reading_note": str,
    "meaning": str,
    "description": str,
    "example": str,
    "example_translation": str,
    "difficulty": int,
    "difficulty_label": str,
    "category": str,
    "category_label": str,
    "is_exam": bool,
    "exam_subject": str,
    "exam_subject_label": str,
    "source": str,
    "is_reviewed": bool,
    "created_at": str,
    "updated_at": str,
    "topics": ListOf({"id": int, "title": str}, allow_empty=True),
}

# GET sentences/ 의 항목(쪽으로 나뉨).
SENTENCE_ROW = {
    "id": int,
    "text": str,
    "reading": str,
    "translation": str,
    # phrase(표현), error(에러 메시지)
    "kind": str,
    "kind_label": str,
    "context": str,
    "difficulty": int,
    "difficulty_label": str,
    "category": str,
    "category_label": str,
    "is_exam": bool,
    "exam_subject": str,
    "exam_subject_label": str,
}

# GET sentences/<id>/. 끝의 넷은 단어 상세와 같이 앱이 읽지 않는다.
SENTENCE_DETAIL = {
    **SENTENCE_ROW,
    "description": str,
    "source": str,
    "is_reviewed": bool,
    "created_at": str,
    "updated_at": str,
}

# 보기 하나. 문제마다 넷이다.
CHOICE = {"id": int, "text": str}

# GET words/quiz/. token 은 채점할 때 그대로 돌려보낸다(30분 동안 쓸 수 있다).
WORD_QUESTION = {
    # meaning(뜻 고르기), term(단어 고르기), description(설명 보고 고르기)
    "kind": str,
    "kind_label": str,
    "question": str,
    "prompt": str,
    "category": str,
    "category_label": str,
    "choices": ListOf(CHOICE),
    "token": str,
}

# GET sentences/quiz/. 단어 문제의 칸에 셋이 더 있다. kind 는 blank(빈칸 채우기),
# situation(상황 고르기)이다.
SENTENCE_QUESTION = {
    **WORD_QUESTION,
    # 정답이 단어면 word(빈칸 채우기), 문장이면 sentence(상황 고르기)
    "answer_type": str,
    # 빈칸 채우기는 그 문장의 번호, 상황 고르기는 null.
    "source_sentence_id": Nullable(int),
    # phrase, error
    "sentence_kind": str,
}

# 채점 뒤 해설에 쓰는 단어와 문장.
ANSWER_WORD = {
    "id": int,
    "term": str,
    "pronunciation": str,
    "reading": str,
    "meaning": str,
    "description": str,
    "example": str,
    "example_translation": str,
    "category": str,
}

ANSWER_SENTENCE = {
    "id": int,
    "text": str,
    "reading": str,
    "translation": str,
    "context": str,
    "description": str,
    "kind": str,
    "kind_label": str,
    "category": str,
}

# POST words/grade/. 보내는 것은 {token, picked: 고른 보기의 id}.
WORD_GRADE = {"correct": bool, "answer_id": int, "word": ANSWER_WORD}

# POST sentences/grade/. 보내는 것은 단어와 같다. answer_type 이 모양을 가른다.
SENTENCE_GRADE = OneOf(
    {"correct": bool, "answer_id": int, "answer_type": "word", "word": ANSWER_WORD},
    {"correct": bool, "answer_id": int, "answer_type": "sentence", "sentence": ANSWER_SENTENCE},
)

# GET talk/question/. 일상 표현이 기본이고 ?kind=dev 면 개발 단어다.
TALK_QUESTION = {
    "token": str,
    "id": int,
    # phrase(일상 표현), word(개발 단어)
    "kind": str,
    "term": str,
    "pronunciation": str,
    "reading": str,
    "meaning": str,
    "difficulty": int,
    "difficulty_label": str,
    # 일상 표현의 장면(greeting, shopping, asking, trouble, smalltalk). 개발 단어면 둘 다 "".
    "scene": str,
    "scene_label": str,
}

# POST talk/grade/. 보내는 것은 {token, heard: 음성 인식이 준 후보들}. 후보는 앞 5개만 쓴다.
TALK_GRADE = {
    "ok": bool,
    # pass, mismatch, not_heard(아무것도 못 들음)
    "reason": str,
    "heard": ListOf(str, allow_empty=True),
    "answer": str,
    # 들은 후보 중 정답에 가장 가까운 것. 후보가 하나뿐이거나 없으면 null.
    "near": Nullable(str),
    # 정답에서 틀린 낱말의 자리(0부터). 맞으면 빈 목록, 견줄 수 없으면 null.
    "wrong_at": Nullable(ListOf(int, allow_empty=True)),
}


class VocabContractCase(ContractCase):
    @classmethod
    def setUpTestData(cls):
        # 보기가 넷이라 같은 분류의 단어가 넉넉히 있어야 문제가 나온다.
        cls.words = [
            Word.objects.create(
                term=f"term{i}",
                meaning=f"뜻{i}",
                description=f"설명{i}",
                pronunciation="/tɜːrm/",
                reading="텀",
                reading_reviewed=True,
                category="git",
                is_reviewed=True,
            )
            for i in range(8)
        ]
        Word.objects.create(term="rebase", meaning="옮겨 붙이기", category="git", is_reviewed=True)
        # 상황 고르기는 서로 다른 상황이 넷은 있어야 문제가 된다.
        cls.sentences = [
            Sentence.objects.create(
                text=f"Could you rebase this onto main? {i}",
                translation=f"해석 {i}",
                context=context,
                kind="phrase",
                category="git",
                is_reviewed=True,
            )
            for i, context in enumerate(
                ["상황 A", "상황 A", "상황 B", "상황 B", "상황 C", "상황 D"]
            )
        ]
        for text in ("thank you", "see you later"):
            DailyPhrase.objects.create(
                text=text,
                meaning="뜻",
                pronunciation="/θæŋk ju/",
                reading="땡큐",
                is_reviewed=True,
                difficulty=DailyPhrase.Difficulty.EASY,
            )


class WordContractTest(VocabContractCase):
    def test_list(self):
        self.assert_shape(self.call("get", WORDS).json(), page_of(WORD_ROW))

    def test_detail(self):
        res = self.call("get", f"{WORDS}{self.words[0].pk}/")
        self.assert_shape(res.json(), WORD_DETAIL)

    def test_filter_options(self):
        for name in ("categories", "difficulties", "exam_subjects"):
            with self.subTest(name=name):
                self.assert_shape(self.call("get", f"{WORDS}{name}/").json(), ListOf(OPTION))

    def test_question_and_grading(self):
        question = self.call("get", f"{WORDS}quiz/").json()
        self.assert_shape(question, WORD_QUESTION)
        # 앱은 보기 자리를 넷으로 그린다.
        self.assertEqual(len(question["choices"]), 4)
        body = {"token": question["token"], "picked": question["choices"][0]["id"]}
        self.assert_shape(self.call("post", f"{WORDS}grade/", body).json(), WORD_GRADE)

    def test_question_kinds_share_one_shape(self):
        for kind in ("meaning", "term", "description"):
            with self.subTest(kind=kind):
                res = self.call("get", f"{WORDS}quiz/?kind={kind}")
                self.assert_shape(res.json(), WORD_QUESTION)


class SentenceContractTest(VocabContractCase):
    def test_list(self):
        self.assert_shape(self.call("get", SENTENCES).json(), page_of(SENTENCE_ROW))

    def test_detail(self):
        res = self.call("get", f"{SENTENCES}{self.sentences[0].pk}/")
        self.assert_shape(res.json(), SENTENCE_DETAIL)

    def test_filter_options(self):
        for name in ("categories", "kinds", "difficulties"):
            with self.subTest(name=name):
                self.assert_shape(self.call("get", f"{SENTENCES}{name}/").json(), ListOf(OPTION))

    def grade(self, kind: str) -> tuple[dict, dict]:
        question = self.call("get", f"{SENTENCES}quiz/?kind={kind}").json()
        self.assert_shape(question, SENTENCE_QUESTION)
        body = {"token": question["token"], "picked": question["choices"][0]["id"]}
        graded = self.call("post", f"{SENTENCES}grade/", body).json()
        self.assert_shape(graded, SENTENCE_GRADE)
        return question, graded

    def test_fill_the_blank_answers_with_a_word(self):
        question, graded = self.grade("blank")
        self.assertEqual(question["answer_type"], "word")
        self.assertIsInstance(question["source_sentence_id"], int)
        self.assertIn("word", graded)

    def test_pick_the_situation_answers_with_a_sentence(self):
        question, graded = self.grade("situation")
        self.assertEqual(question["answer_type"], "sentence")
        self.assertIsNone(question["source_sentence_id"])
        self.assertIn("sentence", graded)


class TalkContractTest(VocabContractCase):
    def test_everyday_phrase(self):
        question = self.call("get", f"{TALK}question/").json()
        self.assert_shape(question, TALK_QUESTION)
        self.assertEqual(question["kind"], "phrase")

    def test_developer_word(self):
        question = self.call("get", f"{TALK}question/?kind=dev").json()
        self.assert_shape(question, TALK_QUESTION)
        self.assertEqual(question["kind"], "word")

    def test_grading_when_right_wrong_and_silent(self):
        question = self.call("get", f"{TALK}question/").json()
        # 틀린 말은 정답과 낱말 수를 맞춘다. 수가 다르면 틀린 자리를 견줄 수 없어 null 이 온다.
        wrong = " ".join(["zzz"] * len(question["term"].split()))
        heard_by_case = {
            "pass": [question["term"]],
            "mismatch": [wrong],
            "not_heard": [],
        }
        for reason, heard in heard_by_case.items():
            with self.subTest(reason=reason):
                body = {"token": question["token"], "heard": heard}
                graded = self.call("post", f"{TALK}grade/", body).json()
                self.assert_shape(graded, TALK_GRADE)
                self.assertEqual(graded["reason"], reason)
        # 바로 위가 못 들은 경우다. 그 앞의 틀린 경우는 틀린 자리가 숫자 목록으로 온다.
        body = {"token": question["token"], "heard": [wrong]}
        graded = self.call("post", f"{TALK}grade/", body).json()
        self.assertTrue(graded["wrong_at"])

    def test_nothing_left_to_read_is_404_with_detail(self):
        # 앱은 받은 id 를 exclude 에 쌓아 다음 것을 부르다가 이 404 를 보고 한 바퀴가 끝났음을 안다.
        ids = ",".join(str(pk) for pk in DailyPhrase.objects.values_list("pk", flat=True))
        res = self.call("get", f"{TALK}question/?exclude={ids}", expect=404)
        self.assert_shape(res.json(), DETAIL)
