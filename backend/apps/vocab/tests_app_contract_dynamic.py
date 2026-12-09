"""앱이 읽는 응답의 모양 - tests_app_contract.py 의 테스트 데이터가 지나지 않는 갈래.

모양(상수)은 tests_app_contract.py 의 것을 그대로 가져다 쓴다. 여기서는 그 모양이 다른
갈래에서도 맞는지만 본다: 목록의 2쪽·검색·필터·정렬·섞기, 관리자 토큰으로 부른 목록,
정처기 단어, 정답을 맞힌 채점, 문제를 정해서 받기(?item=), 소리내어 읽기의 near·wrong_at,
그리고 거절 응답의 본문.

검수 안 된 항목이 로그인 안 한 사람과 일반 회원에게 새지 않는지도 여기서 같이 본다.
"""

from __future__ import annotations

from apps.accounts.tests_app_contract import (
    DETAIL,
    ContractCase,
    ListOf,
    field_errors_of,
)

from .models import DailyPhrase, PhraseScene, Sentence, Word
from .quiz import grade_answer
from .tests_app_contract import (
    OPTION,
    SENTENCE_DETAIL,
    SENTENCE_GRADE,
    SENTENCE_QUESTION,
    SENTENCE_ROW,
    SENTENCES,
    TALK,
    TALK_GRADE,
    TALK_QUESTION,
    WORD_DETAIL,
    WORD_GRADE,
    WORD_QUESTION,
    WORD_ROW,
    WORDS,
    VocabContractCase,
    page_of,
)


def may_be_empty(shape: dict, *keys: str) -> dict:
    """모양의 목록 칸을 비어도 되게 바꾼다. 항목의 모양은 원래 것을 그대로 쓴다.

    계약 파일의 ListOf 는 "테스트 데이터를 채워라" 는 뜻으로 빈 목록을 막는다. 빈 목록이
    실제로 오는 갈래(빈 순위표, 검색 결과 없음)를 볼 때만 이것으로 푼다.
    """
    return {**shape, **{key: ListOf(shape[key].item, allow_empty=True) for key in keys}}


class WordListBranchTest(ContractCase):
    @classmethod
    def setUpTestData(cls):
        # 한 쪽은 20개다. 검수된 단어 25개로 2쪽을 만든다.
        Word.objects.bulk_create(
            Word(
                term=f"branch{i:02}",
                meaning=f"뜻{i}",
                description=f"설명{i}",
                category="git",
                difficulty=1 + i % 3,
                is_reviewed=True,
            )
            for i in range(23)
        )
        cls.exam = Word.objects.create(
            term="deadlock",
            meaning="교착 상태",
            aliases="데드락, 교착",
            category="cs",
            is_exam=True,
            exam_subject="design",
            is_reviewed=True,
        )
        # 단어는 검수됐지만 한글 발음은 아직 검수 전이다.
        cls.unread = Word.objects.create(
            term="cache",
            meaning="임시 저장",
            reading="캐시",
            reading_note="쉬 가 아니라 시",
            reading_reviewed=False,
            is_reviewed=True,
        )
        cls.hidden = Word.objects.create(
            term="aaa-unreviewed", meaning="검수 전 뜻", category="git", is_reviewed=False
        )

    def staff_token(self) -> str:
        staff = self.make_user("staff")
        staff.is_staff = True
        staff.save()
        return self.token_for(staff)

    def test_second_page_has_text_addresses(self):
        first = self.call("get", WORDS).json()
        self.assert_shape(first, page_of(WORD_ROW))
        self.assertEqual((first["count"], len(first["results"])), (25, 20))
        self.assertRegex(first["next"], r"^http://testserver/api/vocab/words/\?page=2$")
        self.assertIsNone(first["previous"])

        second = self.call("get", first["next"]).json()
        self.assert_shape(second, page_of(WORD_ROW))
        self.assertEqual(len(second["results"]), 5)
        self.assertIsNone(second["next"])
        self.assertRegex(second["previous"], r"^http://testserver/api/vocab/words/$")
        both = [row["id"] for row in first["results"] + second["results"]]
        self.assertEqual(len(set(both)), 25)

    def test_search_filter_ordering_and_shuffle_keep_the_row_shape(self):
        queries = (
            "?search=deadlock",
            "?search=데드락",
            "?category=git",
            "?difficulty=1",
            "?is_exam=true",
            "?exam_subject=design",
            "?ordering=-difficulty",
            "?ordering=term&page=2",
            "?shuffle=seed-1",
            "?shuffle=seed-1&page=2",
            "?page=last",
            "?category=git&difficulty=2&search=branch",
        )
        for query in queries:
            with self.subTest(query=query):
                self.assert_shape(self.call("get", f"{WORDS}{query}").json(), page_of(WORD_ROW))

    def test_exam_word_row_and_detail(self):
        row = self.call("get", f"{WORDS}?is_exam=true").json()["results"][0]
        self.assertEqual((row["is_exam"], row["exam_subject"]), (True, "design"))
        self.assertTrue(row["exam_subject_label"])
        self.assertEqual(row["aliases"], "데드락, 교착")
        detail = self.call("get", f"{WORDS}{self.exam.pk}/").json()
        self.assert_shape(detail, WORD_DETAIL)
        self.assertTrue(detail["exam_subject_label"])

    def test_no_match_is_an_empty_page(self):
        page = self.call("get", f"{WORDS}?search=zzzz-nothing").json()
        self.assert_shape(page, may_be_empty(page_of(WORD_ROW), "results"))
        self.assertEqual(page, {"count": 0, "next": None, "previous": None, "results": []})

    def test_unknown_filter_value_is_400_under_the_filter_name(self):
        for name, value in (("category", "nope"), ("exam_subject", "nope"), ("difficulty", "abc")):
            with self.subTest(filter=name):
                res = self.call("get", f"{WORDS}?{name}={value}", expect=400)
                self.assert_shape(res.json(), field_errors_of(name))

    def test_pages_and_words_that_do_not_exist_are_404_with_detail(self):
        for page in ("0", "3", "999999", "-1", "abc", "9" * 30):
            with self.subTest(page=page):
                res = self.call("get", f"{WORDS}?page={page}", expect=404)
                self.assert_shape(res.json(), DETAIL)
        for pk in ("0", "-1", "abc", "1.5", "9" * 30):
            with self.subTest(pk=pk):
                res = self.call("get", f"{WORDS}{pk}/", expect=404)
                self.assert_shape(res.json(), DETAIL)

    def test_page_size_cannot_be_raised_from_the_address(self):
        page = self.call("get", f"{WORDS}?page_size=1000&limit=1000").json()
        self.assertEqual(len(page["results"]), 20)

    def test_staff_token_gets_the_same_shapes_with_unreviewed_first(self):
        """관리자 토큰으로 부르면 검수 전 단어가 앞에 온다. 줄의 모양은 같다."""
        token = self.staff_token()
        page = self.call("get", WORDS, token=token).json()
        self.assert_shape(page, page_of(WORD_ROW))
        self.assertEqual(page["count"], 26)
        self.assertEqual(page["results"][0]["id"], self.hidden.pk)
        detail = self.call("get", f"{WORDS}{self.hidden.pk}/", token=token).json()
        self.assert_shape(detail, WORD_DETAIL)
        self.assertFalse(detail["is_reviewed"])

    def test_unreviewed_word_never_reaches_guests_or_members(self):
        """검수 안 된 단어는 목록·검색·상세·문제 어디에도 없다. 없는 번호와 같은 404 다."""
        hidden = self.hidden
        for who, token in (("로그인 안 함", ""), ("일반 회원", self.token_for(self.make_user()))):
            with self.subTest(who=who):
                ids = set()
                for query in ("", "?page=2", "?search=aaa-unreviewed", "?search=검수 전"):
                    page = self.call("get", f"{WORDS}{query}", token=token).json()
                    ids |= {row["id"] for row in page["results"]}
                self.assertNotIn(hidden.pk, ids)
                self.assertEqual(self.call("get", WORDS, token=token).json()["count"], 25)
                missing = self.call("get", f"{WORDS}{hidden.pk}/", token=token, expect=404)
                self.assert_shape(missing.json(), DETAIL)
                asked = self.call("get", f"{WORDS}quiz/?item={hidden.pk}", token=token, expect=404)
                self.assert_shape(asked.json(), DETAIL)
                # 쓰기는 검수자만 한다.
                refused = self.call(
                    "patch",
                    f"{WORDS}{self.exam.pk}/",
                    {"meaning": "바꿈"},
                    token=token,
                    expect=403 if token else 401,
                )
                self.assert_shape(refused.json(), DETAIL)

    def test_unreviewed_reading_goes_out_blank(self):
        row = self.call("get", f"{WORDS}?search=cache").json()["results"][0]
        self.assertEqual(row["reading"], "")
        detail = self.call("get", f"{WORDS}{self.unread.pk}/").json()
        self.assert_shape(detail, WORD_DETAIL)
        self.assertEqual((detail["reading"], detail["reading_note"]), ("", ""))


class QuizBranchTest(VocabContractCase):
    def answer_of(self, question: dict) -> int:
        """이 문제의 정답 보기. 토큰을 풀어 찾는다."""
        _, answer_id, _ = grade_answer(question["token"], -1)
        return answer_id

    def test_word_question_for_a_chosen_word(self):
        word = self.words[3]
        others = ",".join(str(w.pk) for w in self.words[:2])
        for query in (f"?item={word.pk}", f"?exclude={others}", "?category=git&kind=meaning"):
            with self.subTest(query=query):
                question = self.call("get", f"{WORDS}quiz/{query}").json()
                self.assert_shape(question, WORD_QUESTION)
        chosen = self.call("get", f"{WORDS}quiz/?item={word.pk}").json()
        self.assertEqual(self.answer_of(chosen), word.pk)

    def test_right_and_wrong_picks_share_one_shape(self):
        question = self.call("get", f"{WORDS}quiz/").json()
        right = self.answer_of(question)
        wrong = next(c["id"] for c in question["choices"] if c["id"] != right)
        for picked, correct in ((right, True), (wrong, False), ("1", False), (None, False)):
            with self.subTest(picked=picked):
                body = {"token": question["token"], "picked": picked}
                graded = self.call("post", f"{WORDS}grade/", body).json()
                self.assert_shape(graded, WORD_GRADE)
                self.assertEqual((graded["correct"], graded["answer_id"]), (correct, right))

    def test_sentence_question_for_a_chosen_sentence(self):
        """문장을 정해서 받으면 상황 고르기가 먼저다. 에러 메시지면 sentence_kind 가 error 다."""
        error = Sentence.objects.create(
            text="fatal: refusing to rebase",
            translation="옮겨 붙이기를 거부합니다",
            context="상황 E",
            kind="error",
            category="git",
            is_reviewed=True,
        )
        question = self.call("get", f"{SENTENCES}quiz/?item={error.pk}").json()
        self.assert_shape(question, SENTENCE_QUESTION)
        self.assertEqual((question["kind"], question["sentence_kind"]), ("situation", "error"))
        body = {"token": question["token"], "picked": self.answer_of(question)}
        graded = self.call("post", f"{SENTENCES}grade/", body).json()
        self.assert_shape(graded, SENTENCE_GRADE)
        self.assertTrue(graded["correct"])
        self.assertEqual(graded["sentence"]["kind"], "error")

        blank = self.call("get", f"{SENTENCES}quiz/?item={error.pk}&kind=blank").json()
        self.assert_shape(blank, SENTENCE_QUESTION)
        self.assertEqual(blank["source_sentence_id"], error.pk)

    def test_sentence_list_filters_and_detail_of_an_exam_sentence(self):
        exam = Sentence.objects.create(
            text="Normalize the table to third normal form.",
            translation="표를 3정규형으로 정규화하라",
            kind="phrase",
            category="cs",
            is_exam=True,
            exam_subject="database",
            is_reviewed=True,
        )
        hidden = Sentence.objects.create(
            text="unreviewed sentence", translation="검수 전", kind="phrase", is_reviewed=False
        )
        for query in ("?kind=phrase", "?search=rebase", "?is_exam=true", "?ordering=-id"):
            with self.subTest(query=query):
                page = self.call("get", f"{SENTENCES}{query}").json()
                self.assert_shape(page, page_of(SENTENCE_ROW))
                self.assertNotIn(hidden.pk, [row["id"] for row in page["results"]])
        self.assert_shape(self.call("get", f"{SENTENCES}{exam.pk}/").json(), SENTENCE_DETAIL)
        missing = self.call("get", f"{SENTENCES}{hidden.pk}/", expect=404)
        self.assert_shape(missing.json(), DETAIL)
        subjects = self.call("get", f"{SENTENCES}exam_subjects/").json()
        self.assert_shape(subjects, ListOf(OPTION))

    def test_question_refusals_have_detail(self):
        cases = (
            (f"{WORDS}quiz/?kind=nope", 400),
            (f"{WORDS}quiz/?kind=blank", 400),
            (f"{WORDS}quiz/?category=nope", 400),
            (f"{WORDS}quiz/?item=abc", 400),
            (f"{WORDS}quiz/?item=1,2", 400),
            (f"{WORDS}quiz/?item={'9' * 30}", 400),
            (f"{WORDS}quiz/?item=999999", 404),
            # 그 분류에 단어가 없다.
            (f"{WORDS}quiz/?category=api", 404),
            (f"{SENTENCES}quiz/?kind=meaning", 400),
            (f"{SENTENCES}quiz/?category=nope", 400),
            (f"{SENTENCES}quiz/?item=999999", 404),
            (f"{SENTENCES}quiz/?category=api", 404),
        )
        for url, status in cases:
            with self.subTest(url=url):
                self.assert_shape(self.call("get", url, expect=status).json(), DETAIL)

    def test_grading_refusals_have_detail(self):
        sentence_question = self.call("get", f"{SENTENCES}quiz/?kind=situation").json()
        bodies = (
            [],
            {},
            {"token": 7, "picked": 1},
            {"token": "not-a-question", "picked": 1},
        )
        for url in (f"{WORDS}grade/", f"{SENTENCES}grade/", f"{TALK}grade/"):
            for body in bodies:
                with self.subTest(url=url, body=body):
                    self.assert_shape(self.call("post", url, body, expect=400).json(), DETAIL)
        # 문장 문제의 토큰은 단어 채점에서 받지 않는다.
        body = {"token": sentence_question["token"], "picked": 1}
        self.assert_shape(self.call("post", f"{WORDS}grade/", body, expect=400).json(), DETAIL)

    def test_answer_unreviewed_after_the_question_is_404_with_detail(self):
        """문제를 낸 뒤 검수가 내려가면 정답을 보여 주지 않는다."""
        question = self.call("get", f"{WORDS}quiz/").json()
        Word.objects.filter(pk=self.answer_of(question)).update(is_reviewed=False)
        body = {"token": question["token"], "picked": question["choices"][0]["id"]}
        self.assert_shape(self.call("post", f"{WORDS}grade/", body, expect=404).json(), DETAIL)


class TalkBranchTest(VocabContractCase):
    def grade(self, token: str, heard, *, expect: int = 200) -> dict:
        body = {"token": token, "heard": heard}
        return self.call("post", f"{TALK}grade/", body, expect=expect).json()

    def test_one_wrong_word_is_pointed_at_and_a_right_second_guess_is_near(self):
        """wrong_at 이 자리 목록으로, near 가 문자열로 오는 경우. 계약 테스트에서는 둘 다 null 이다."""
        question = self.call("get", f"{TALK}question/").json()
        words = question["term"].split()
        almost = " ".join([*words[:-1], "banana"])

        graded = self.grade(question["token"], [almost])
        self.assert_shape(graded, TALK_GRADE)
        self.assertEqual(graded["wrong_at"], [len(words) - 1])
        self.assertIsNone(graded["near"])

        graded = self.grade(question["token"], [almost, question["term"]])
        self.assert_shape(graded, TALK_GRADE)
        self.assertEqual((graded["ok"], graded["reason"]), (False, "mismatch"))
        self.assertEqual(graded["near"], question["term"])
        self.assertEqual(len(graded["heard"]), 2)

    def test_developer_word_is_graded_the_same_way(self):
        question = self.call("get", f"{TALK}question/?kind=dev&level=2").json()
        self.assert_shape(question, TALK_QUESTION)
        self.assertEqual((question["scene"], question["scene_label"]), ("", ""))
        graded = self.grade(question["token"], [question["term"]])
        self.assert_shape(graded, TALK_GRADE)
        self.assertTrue(graded["ok"])
        self.assertEqual(graded["wrong_at"], [])

    def test_phrase_with_a_scene_and_a_level(self):
        scene = PhraseScene.values[0]
        phrase = DailyPhrase.objects.create(
            text="a table for two please",
            meaning="두 명 자리 부탁해요",
            pronunciation="/ə ˈteɪbəl fər tuː pliːz/",
            reading="어 테이블 포 투 플리즈",
            is_reviewed=True,
            difficulty=DailyPhrase.Difficulty.HARD,
            scene=scene,
        )
        question = self.call("get", f"{TALK}question/?scene={scene}&level=3").json()
        self.assert_shape(question, TALK_QUESTION)
        self.assertEqual((question["id"], question["scene"]), (phrase.pk, scene))
        self.assertTrue(question["scene_label"])
        self.assertEqual(question["difficulty"], 3)
        # 고른 것을 다 봤으면 404 다.
        url = f"{TALK}question/?scene={scene}&level=3&exclude={phrase.pk}"
        self.assert_shape(self.call("get", url, expect=404).json(), DETAIL)

    def test_missing_heard_counts_as_silence(self):
        question = self.call("get", f"{TALK}question/").json()
        graded = self.call("post", f"{TALK}grade/", {"token": question["token"]}).json()
        self.assert_shape(graded, TALK_GRADE)
        self.assertEqual(graded["reason"], "not_heard")

    def test_unusable_heard_is_400_with_detail(self):
        question = self.call("get", f"{TALK}question/").json()
        for heard in ("thank you", [1], [None], ["x" * 5000], {"0": "thank you"}):
            with self.subTest(heard=str(heard)[:20]):
                self.assert_shape(self.grade(question["token"], heard, expect=400), DETAIL)

    def test_unreviewed_phrase_and_word_are_never_read_out(self):
        hidden_phrase = DailyPhrase.objects.create(
            text="hidden phrase",
            meaning="검수 전",
            pronunciation="/ˈhɪdən freɪz/",
            reading="히든 프레이즈",
        )
        hidden_word = Word.objects.create(term="hiddenword", meaning="검수 전")
        for query, hidden in (("", hidden_phrase), ("?kind=dev", hidden_word)):
            with self.subTest(query=query):
                seen, exclude = set(), ""
                for _ in range(15):
                    res = self.client.get(f"{TALK}question/{query}{'&' if query else '?'}{exclude}")
                    if res.status_code == 404:
                        break
                    seen.add(res.json()["id"])
                    exclude = "exclude=" + ",".join(str(pk) for pk in seen)
                self.assertEqual(res.status_code, 404, "한 바퀴가 끝나지 않았다")
                self.assertTrue(seen)
                self.assertNotIn(hidden.pk, seen)
