"""앱이 읽는 응답의 모양 - tests_app_contract.py 의 테스트 데이터가 지나지 않는 갈래.

모양(상수)은 tests_app_contract.py 의 것을 그대로 가져다 쓴다. 여기서는 그 모양이 다른
갈래에서도 맞는지만 본다: 시간이 다 된 판, 넘기기를 다 쓴 판, 문장 문제, 빈 순위표,
꾸준함 순위표의 내 줄, 묶음이 넘어가는 일일공부 답, 졸업하는 복습 답, 빈 오답 노트와 2쪽,
기록이 없는 학습 기록.
"""

from __future__ import annotations

from datetime import timedelta
from unittest import mock

from django.contrib.auth import get_user_model
from django.utils import timezone

from apps.accounts.tests import _png, _upload
from apps.accounts.tests_app_contract import DETAIL, ContractCase
from apps.vocab import quiz
from apps.vocab.models import Sentence, Word
from apps.vocab.tests_app_contract import page_of
from apps.vocab.tests_app_contract_dynamic import may_be_empty

from . import calendar_kst, review, session
from .tests_app_contract import (
    BOARD,
    BOARD_ROW,
    BOARDS,
    DAILY,
    DAILY_ANSWER,
    DAILY_START,
    DAILY_STATE,
    HISTORY,
    MISTAKE_ROW,
    REVIEW,
    REVIEW_ANSWER,
    REVIEW_START,
    REVIEW_STATE,
    ROUND_ANSWER,
    ROUND_FINISH,
    ROUND_START,
    ROUNDS,
    STUDY_CARD,
    WEEKLY_BOARD,
    first_choice,
)
from .tests_daily_study import seed_words
from .tests_leaderboards import daily, finish_round
from .tests_mistakes import make_sentence, make_word, mark

User = get_user_model()

MISTAKES = "/api/learning/mistakes/"
HISTORY_URL = "/api/learning/history/"
BOARD_SHAPES = (("weekly", WEEKLY_BOARD), ("all-time", BOARD), ("streak", BOARD))


def situation_sentences(count: int = 4, kind: str = "error") -> list[Sentence]:
    """상황 고르기를 낼 수 있는 문장들. 상황이 서로 달라야 보기 넷이 찬다."""
    return [
        Sentence.objects.create(
            text=f"fatal: cannot rebase onto branch {i}",
            translation=f"해석 {i}",
            context=f"상황 {i}",
            kind=kind,
            is_reviewed=True,
        )
        for i in range(count)
    ]


class RoundBranchTest(ContractCase):
    @classmethod
    def setUpTestData(cls):
        seed_words(30)

    def start(self) -> dict:
        return self.call("post", ROUNDS, expect=201).json()

    def answer(self, body: dict, *, expect: int = 200) -> dict:
        return self.call("post", f"{ROUNDS}answer/", body, expect=expect).json()

    def test_answer_after_time_is_up_ends_the_round_with_a_token(self):
        """시간이 다 된 뒤의 답: question 은 null, finished 는 true, token 은 그대로 문자열."""
        start = self.start()
        body = {"token": start["token"], "choice_id": first_choice(start["question"])}
        later = timezone.now() + timedelta(seconds=session.ROUND_SECONDS + 30)
        with mock.patch.object(timezone, "now", return_value=later):
            answered = self.answer(body)
            self.assert_shape(answered, ROUND_ANSWER)
            self.assertIsNone(answered["question"])
            self.assertTrue(answered["finished"])
            done = self.call("post", f"{ROUNDS}finish/", {"token": answered["token"]}).json()
        self.assert_shape(done, ROUND_FINISH)
        self.assertEqual(done["answered"], 1)

    def test_last_allowed_answer_ends_the_round(self):
        """답 수 상한에 닿은 답도 시간이 다 된 답과 같은 모양으로 끝난다."""
        start = self.start()
        body = {"token": start["token"], "choice_id": first_choice(start["question"])}
        with mock.patch.object(session, "MAX_ANSWERS", 1):
            answered = self.answer(body)
        self.assert_shape(answered, ROUND_ANSWER)
        self.assertIsNone(answered["question"])
        self.assertTrue(answered["finished"])

    def test_skipping_until_none_is_left(self):
        """넘기기를 다 쓸 때까지 같은 모양이고, 그 뒤의 넘기기는 400 에 detail 이다."""
        token = self.start()["token"]
        for left in range(session.MAX_SKIPS - 1, -1, -1):
            skipped = self.answer({"token": token, "skip": True})
            self.assert_shape(skipped, ROUND_ANSWER)
            self.assertEqual(skipped["question"]["skips_left"], left)
            token = skipped["token"]
        refused = self.answer({"token": token, "skip": True}, expect=400)
        self.assert_shape(refused, DETAIL)

    def test_same_answer_sent_again_gets_the_stored_reply(self):
        """응답이 끊겨 같은 답을 다시 보내면 저장해 둔 처음 응답이 그대로 온다."""
        start = self.start()
        body = {"token": start["token"], "choice_id": first_choice(start["question"])}
        first = self.answer(body)
        again = self.answer(body)
        self.assert_shape(again, ROUND_ANSWER)
        self.assertEqual(again, first)

    def test_sentence_questions_keep_the_round_shape(self):
        """판에 문장 문제가 나와도 모양이 같다. 계약 테스트의 데이터에는 단어뿐이다."""
        situation_sentences()
        Word.objects.create(term="rebase", meaning="옮겨 붙이기", is_reviewed=True)
        makers = {
            # 정답 종류: 상황 고르기는 문장, 빈칸 채우기는 단어.
            "sentence": lambda state: quiz.make_situation_question(Sentence.objects.visible()),
            "word": lambda state: quiz.make_blank_question(
                Sentence.objects.visible(), Word.objects.visible()
            ),
        }
        for answer_type, make in makers.items():
            with self.subTest(answer_type=answer_type):
                # 유형은 무작위로 뽑힌다. 문장 문제가 나오게 뽑기를 고정한다.
                with mock.patch.object(session, "_make", side_effect=make):
                    start = self.start()
                    self.assert_shape(start, ROUND_START)
                    self.assertEqual(start["question"]["sentence_kind"], "error")
                    body = {"token": start["token"], "choice_id": first_choice(start["question"])}
                    answered = self.answer(body)
                self.assert_shape(answered, ROUND_ANSWER)
                self.assertEqual(answered["result"]["answer_type"], answer_type)
                self.assertTrue(answered["result"]["answer_text"])

    def test_closing_an_untouched_round_while_logged_in(self):
        token = self.token_for(self.make_user())
        start = self.call("post", ROUNDS, token=token, expect=201).json()
        done = self.call("post", f"{ROUNDS}finish/", {"token": start["token"]}, token=token)
        self.assert_shape(done.json(), ROUND_FINISH)
        # 한 문제도 안 푼 판은 남기지 않는다.
        self.assertFalse(done.json()["recorded"])
        self.assertFalse(done.json()["guest"])

    def test_refusals_are_400_with_detail(self):
        start = self.start()
        bad_bodies = {
            "판 정보 없음": {},
            "읽을 수 없는 토큰": {"token": "not-a-round", "choice_id": 1},
            "보기도 넘기기도 없음": {"token": start["token"]},
            "보기가 참거짓": {"token": start["token"], "choice_id": True},
            "보기가 글자": {"token": start["token"], "choice_id": "1"},
        }
        for name, body in bad_bodies.items():
            with self.subTest(case=name):
                self.assert_shape(self.answer(body, expect=400), DETAIL)
        for body in ({}, {"token": "not-a-round"}, {"token": 7}, []):
            with self.subTest(finish=body):
                res = self.call("post", f"{ROUNDS}finish/", body, expect=400)
                self.assert_shape(res.json(), DETAIL)


class BoardBranchTest(ContractCase):
    def people(self, count: int) -> list:
        return User.objects.bulk_create(
            User(email=f"b{i}@example.com", display_name=f"보드{i}") for i in range(count)
        )

    def test_empty_boards_have_no_rows_and_no_me(self):
        token = self.token_for(self.make_user())
        for name, shape in BOARD_SHAPES:
            for who, auth in (("로그인 안 함", ""), ("기록 없는 사람", token)):
                with self.subTest(board=name, who=who):
                    board = self.call("get", f"{BOARDS}{name}/", token=auth).json()
                    self.assert_shape(board, may_be_empty(shape, "rows"))
                    self.assertEqual(board["rows"], [])
                    self.assertIsNone(board["me"])

    def test_streak_board_gives_my_row_below_the_list(self):
        """꾸준함 순위표도 목록 밖이면 me 가 온다. 계약 테스트는 주간·전체만 본다."""
        people = self.people(21)
        today = timezone.localdate()
        for score, person in enumerate(people, start=1):
            daily(person, today, best=score, study=score)
        board = self.call("get", f"{BOARDS}streak/", token=self.token_for(people[0])).json()
        self.assert_shape(board, BOARD)
        self.assertEqual(len(board["rows"]), 20)
        self.assert_shape(board["me"], BOARD_ROW)
        self.assertTrue(board["me"]["is_me"])
        self.assertEqual(board["me"]["rank"], 21)

    def test_streak_board_gives_a_zero_day_row_to_someone_who_only_lost(self):
        """점수를 얻은 날이 없어도 그날 줄이 있으면 me 는 0일로 온다(null 이 아니다)."""
        user = self.make_user()
        daily(user, timezone.localdate(), best=None, study=0)
        board = self.call("get", f"{BOARDS}streak/", token=self.token_for(user)).json()
        self.assert_shape(board, may_be_empty(BOARD, "rows"))
        self.assertEqual(board["rows"], [])
        self.assert_shape(board["me"], BOARD_ROW)
        self.assertEqual(board["me"]["score"], 0)

    def test_someone_inside_the_list_has_no_separate_row(self):
        user = self.make_user()
        finish_round(user, 5)
        for name, shape in BOARD_SHAPES[:2]:
            with self.subTest(board=name):
                board = self.call("get", f"{BOARDS}{name}/", token=self.token_for(user)).json()
                self.assert_shape(board, shape)
                self.assertTrue(board["rows"][0]["is_me"])
                self.assertIsNone(board["me"])

    def test_negative_best_round_is_shown_as_zero(self):
        finish_round(self.make_user(), -3)
        board = self.call("get", f"{BOARDS}all-time/").json()
        self.assert_shape(board, BOARD)
        self.assertEqual(board["rows"][0]["score"], 0)

    def test_avatar_is_a_preset_a_google_picture_or_an_uploaded_photo(self):
        """순위표 줄의 그림 세 가지. 올린 사진은 상대 경로, 구글 사진은 전체 주소다."""
        picture = "https://lh3.googleusercontent.com/a/picture"
        preset, google, photo = self.people(3)
        User.objects.filter(pk=preset.pk).update(avatar="a2")
        User.objects.filter(pk=google.pk).update(google_picture=picture)
        auth = {"HTTP_AUTHORIZATION": f"Token {self.token_for(photo)}"}
        uploaded = self.client.post("/api/accounts/photo/", {"photo": _upload(_png())}, **auth)
        self.assertEqual(uploaded.status_code, 200, uploaded.content[:300])
        for score, person in enumerate((photo, google, preset), start=1):
            finish_round(person, score)

        board = self.call("get", f"{BOARDS}all-time/").json()
        self.assert_shape(board, BOARD)
        avatars = [row["avatar"] for row in board["rows"]]
        self.assertEqual(avatars[0], {"type": "preset", "key": "a2"})
        self.assertEqual(avatars[1], {"type": "photo", "url": picture})
        self.assertEqual(avatars[2]["type"], "photo")
        self.assertRegex(avatars[2]["url"], r"^/api/accounts/photo/[0-9a-f-]{36}/$")


class DailyBranchTest(ContractCase):
    @classmethod
    def setUpTestData(cls):
        seed_words(120)

    def setUp(self):
        super().setUp()
        self.user = self.make_user()
        self.token = self.token_for(self.user)

    def test_cards_come_with_the_answer_that_opens_the_next_chunk(self):
        """묶음의 마지막 답에만 다음 묶음의 카드가 실린다. 그 사이의 답은 빈 목록이다."""
        start = self.call("post", DAILY, {"length": "5m"}, token=self.token, expect=201).json()
        self.assert_shape(start, DAILY_START)
        chunk_size = start["study"]["chunk_size"]
        self.assertGreater(chunk_size, 1)

        # 시작 직후 다시 물어도 같은 카드가 온다(앱을 껐다 켠 경우).
        resumed = self.call("get", DAILY, token=self.token).json()
        self.assert_shape(resumed, DAILY_STATE)
        self.assertEqual(resumed["learning"], start["learning"])

        token, question = start["token"], start["question"]
        for nth in range(1, chunk_size + 1):
            body = {"token": token, "choice_id": first_choice(question)}
            answered = self.call("post", f"{DAILY}answer/", body, token=self.token).json()
            self.assert_shape(answered, DAILY_ANSWER)
            self.assertFalse(answered["finished"])
            token, question = answered["token"], answered["question"]
            if nth < chunk_size:
                self.assertEqual(answered["learning"], [])
        # 카드가 실제로 왔는지 본다. DAILY_ANSWER 는 빈 목록도 받아서 모양만으로는 안 드러난다.
        self.assert_shape(answered["learning"], DAILY_START["learning"])
        self.assertEqual(len(answered["learning"]), chunk_size)
        self.assertEqual(answered["study"]["chunk_index"], 1)
        self.assertNotEqual(answered["learning"], start["learning"])

    def test_cards_of_a_word_with_everything_filled_in(self):
        """분류·발음·예문이 찬 단어의 카드도 같은 모양이다. 계약 테스트의 단어는 그 칸이 비어 있다."""
        Word.objects.all().delete()
        Word.objects.bulk_create(
            Word(
                term=f"full{i}",
                meaning=f"뜻{i}",
                description="설명",
                example="git rebase main",
                example_translation="main 위로 옮긴다",
                pronunciation="/riːˈbeɪs/",
                reading="리베이스",
                reading_reviewed=True,
                category="git",
                is_reviewed=True,
            )
            for i in range(30)
        )
        start = self.call("post", DAILY, {"length": "5m"}, token=self.token, expect=201).json()
        self.assert_shape(start, DAILY_START)
        card = start["learning"][0]
        self.assert_shape(card, STUDY_CARD)
        self.assertEqual(card["reading"], "리베이스")
        self.assertTrue(card["category_label"])
        self.assertEqual(start["question"]["category"], "git")

    def test_chosen_length_comes_back_in_the_state(self):
        self.call("patch", "/api/accounts/me/", {"daily_length": "10m"}, token=self.token)
        state = self.call("get", DAILY, token=self.token).json()
        self.assert_shape(state, DAILY_STATE)
        self.assertEqual(state["daily_length"], "10m")

    def test_refusals_are_400_with_detail(self):
        for body in ({}, {"length": 5}, {"length": "99m"}, []):
            with self.subTest(start=body):
                res = self.call("post", DAILY, body, token=self.token, expect=400)
                self.assert_shape(res.json(), DETAIL)
        start = self.call("post", DAILY, {"length": "5m"}, token=self.token, expect=201).json()
        # 하루 한 번이다.
        again = self.call("post", DAILY, {"length": "5m"}, token=self.token, expect=400)
        self.assert_shape(again.json(), DETAIL)
        for body in ({}, {"token": "not-a-study", "choice_id": 1}, {"token": start["token"]}):
            with self.subTest(answer=body):
                res = self.call("post", f"{DAILY}answer/", body, token=self.token, expect=400)
                self.assert_shape(res.json(), DETAIL)

    def test_login_is_required(self):
        for method, url in (("get", DAILY), ("post", DAILY), ("post", f"{DAILY}answer/")):
            with self.subTest(method=method, url=url):
                self.assert_shape(self.call(method, url, expect=401).json(), DETAIL)


class ReviewBranchTest(ContractCase):
    def setUp(self):
        super().setUp()
        seed_words(20)
        self.user = self.make_user()
        self.token = self.token_for(self.user)

    def start(self) -> dict:
        start = self.call("post", REVIEW, {}, token=self.token, expect=201).json()
        self.assert_shape(start, REVIEW_START)
        return start

    def answer_correctly(self, start: dict) -> dict:
        _, answer_id = quiz.resolve_answer(review._load(start["token"])["q"], -1)
        body = {"token": start["token"], "choice_id": answer_id}
        answered = self.call("post", f"{REVIEW}answer/", body, token=self.token).json()
        self.assert_shape(answered, REVIEW_ANSWER)
        self.assertTrue(answered["result"]["correct"])
        return answered

    def test_the_answer_that_graduates_an_item(self):
        mark(self.user, make_word(), wrong=True, streak=review.GRADUATE_STREAK - 1)
        answered = self.answer_correctly(self.start())
        self.assertTrue(answered["result"]["graduated"])
        self.assertEqual(answered["result"]["streak"], review.GRADUATE_STREAK)
        self.assertTrue(answered["finished"])
        after = self.call("get", REVIEW, token=self.token).json()
        self.assert_shape(after, REVIEW_STATE)
        self.assertEqual(after["due"], 0)

    def test_first_correct_answer_does_not_graduate(self):
        mark(self.user, make_word(), wrong=True)
        answered = self.answer_correctly(self.start())
        self.assertFalse(answered["result"]["graduated"])
        self.assertEqual(answered["result"]["streak"], 1)

    def test_sentence_item_is_asked_as_a_sentence_question(self):
        """문장 오답의 복습. 계약 테스트는 단어만 복습한다."""
        sentences = situation_sentences()
        mark(self.user, sentences[0], wrong=True)
        start = self.start()
        self.assertEqual(start["question"]["sentence_kind"], "error")
        answered = self.answer_correctly(start)
        self.assertEqual(answered["result"]["answer_type"], "sentence")
        self.assertEqual(answered["result"]["answer_text"], sentences[0].context)

    def test_nothing_to_review(self):
        state = self.call("get", REVIEW, token=self.token).json()
        self.assert_shape(state, REVIEW_STATE)
        self.assertEqual(state["due"], 0)
        refused = self.call("post", REVIEW, {}, token=self.token, expect=400)
        self.assert_shape(refused.json(), DETAIL)

    def test_refusals_are_400_with_detail(self):
        mark(self.user, make_word(), wrong=True)
        start = self.start()
        other = self.token_for(self.make_user("someone-else"))
        cases = {
            "판 정보 없음": ({}, self.token),
            "읽을 수 없는 토큰": ({"token": "not-a-review", "choice_id": 1}, self.token),
            "보기 없음": ({"token": start["token"]}, self.token),
            "남의 복습": ({"token": start["token"], "choice_id": 1}, other),
        }
        for name, (body, token) in cases.items():
            with self.subTest(case=name):
                res = self.call("post", f"{REVIEW}answer/", body, token=token, expect=400)
                self.assert_shape(res.json(), DETAIL)

    def test_unreviewed_item_is_not_due_and_not_asked(self):
        """검수가 내려간 단어는 복습 개수에도 문제에도 없다."""
        hidden = make_word(reviewed=False)
        mark(self.user, hidden, wrong=True)
        self.assertEqual(self.call("get", REVIEW, token=self.token).json()["due"], 0)
        self.call("post", REVIEW, {}, token=self.token, expect=400)


class RecordBranchTest(ContractCase):
    def setUp(self):
        super().setUp()
        self.user = self.make_user()
        self.token = self.token_for(self.user)

    def mistakes(self, query: str = "", *, expect: int = 200) -> dict:
        return self.call("get", f"{MISTAKES}{query}", token=self.token, expect=expect).json()

    def test_mistakes_with_only_sentences(self):
        Sentence.objects.create(
            text="fatal: not a git repository",
            translation="깃 저장소가 아닙니다",
            kind="error",
            is_reviewed=True,
        )
        mark(self.user, Sentence.objects.get(), wrong=True)
        mark(self.user, make_sentence(), wrong=True)
        page = self.mistakes()
        self.assert_shape(page, page_of(MISTAKE_ROW))
        self.assertEqual({row["target_type"] for row in page["results"]}, {"sentence"})
        self.assertEqual({row["sentence_kind"] for row in page["results"]}, {"error", "phrase"})

    def test_no_mistakes_is_an_empty_page(self):
        page = self.mistakes()
        self.assert_shape(page, may_be_empty(page_of(MISTAKE_ROW), "results"))
        self.assertEqual(page, {"count": 0, "next": None, "previous": None, "results": []})

    def test_second_page_has_text_addresses(self):
        """한 쪽은 20줄이다. next·previous 는 다음·앞 쪽의 전체 주소(문자열)다."""
        for _ in range(21):
            mark(self.user, make_word(), wrong=True)
        first = self.mistakes()
        self.assert_shape(first, page_of(MISTAKE_ROW))
        self.assertEqual((first["count"], len(first["results"])), (21, 20))
        self.assertRegex(first["next"], r"^http://testserver/api/learning/mistakes/\?page=2$")
        self.assertIsNone(first["previous"])

        second = self.call("get", first["next"], token=self.token).json()
        self.assert_shape(second, page_of(MISTAKE_ROW))
        self.assertEqual(len(second["results"]), 1)
        self.assertIsNone(second["next"])
        self.assertRegex(second["previous"], r"^http://testserver/api/learning/mistakes/$")

    def test_pages_that_do_not_exist_are_404_with_detail(self):
        mark(self.user, make_word(), wrong=True)
        for page in ("0", "2", "999999", "-1", "abc", "9" * 30):
            with self.subTest(page=page):
                self.assert_shape(self.mistakes(f"?page={page}", expect=404), DETAIL)

    def test_unreviewed_and_other_peoples_mistakes_are_not_listed(self):
        mark(self.user, make_word(reviewed=False), wrong=True)
        mark(self.user, make_sentence(reviewed=False), wrong=True)
        mark(self.make_user("someone-else"), make_word(), wrong=True)
        self.assertEqual(self.mistakes()["count"], 0)

    def test_history_with_no_record_at_all(self):
        history = self.call("get", HISTORY_URL, token=self.token).json()
        self.assert_shape(history, may_be_empty(HISTORY, "rounds"))
        self.assertEqual(history["rounds"], [])
        self.assertEqual(len(history["days"]), 14)
        for day in history["days"]:
            self.assertEqual(
                (day["total"], day["recorded"], day["best_round"], day["daily_study"]),
                (0, False, None, 0),
            )

    def test_history_days_with_a_round_and_with_daily_study_only(self):
        """판을 한 날은 best_round 가 숫자, 일일공부만 한 날은 null 이다."""
        today = calendar_kst.today()
        daily(self.user, today, best=7, study=3)
        daily(self.user, today - timedelta(days=1), best=None, study=5)
        finish_round(self.user, 7)
        history = self.call("get", HISTORY_URL, token=self.token).json()
        self.assert_shape(history, HISTORY)
        last, before = history["days"][-1], history["days"][-2]
        self.assertEqual(last["day"], today.isoformat())
        self.assertEqual((last["best_round"], last["daily_study"], last["total"]), (7, 3, 10))
        self.assertEqual(
            (before["best_round"], before["recorded"], before["total"]), (None, True, 5)
        )

    def test_login_is_required(self):
        for url in (MISTAKES, HISTORY_URL, REVIEW):
            with self.subTest(url=url):
                self.assert_shape(self.call("get", url, expect=401).json(), DETAIL)
