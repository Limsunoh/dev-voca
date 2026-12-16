"""Android 앱이 읽는 응답의 모양을 고정한다 - 문제풀기·순위표·기록(learning).

왜 있는지와 모양을 적는 법은 apps/accounts/tests_app_contract.py 머리에 있다.

여기서 눈여겨볼 차이: 문제가 세 가지 모양이다. 90초 한 판의 문제에만 시간 칸
(time_limit_ms, skips_left, deadline_ms)이 있고, 일일공부와 복습의 문제에는 total 이 있다.
다 풀었을 때 한 판은 token 이 그대로 문자열이고, 일일공부와 복습은 null 이다.
"""

from __future__ import annotations

from django.contrib.auth import get_user_model
from django.utils import timezone

from apps.accounts.tests_app_contract import AVATAR, ContractCase, ListOf, Nullable, page_of
from apps.vocab.tests_app_contract import CHOICE

from .tests_daily_study import seed_words
from .tests_daily_topics import make_topic
from .tests_leaderboards import daily, finish_round
from .tests_mistakes import make_sentence, make_word, mark

User = get_user_model()

ROUNDS = "/api/learning/rounds/"
BOARDS = "/api/learning/leaderboards/"
DAILY = "/api/learning/daily/"
REVIEW = "/api/learning/review/"

# 세 문제가 같이 가진 칸.
_QUESTION = {
    # meaning, term, description(단어 문제), blank, situation(문장 문제)
    "kind": str,
    "kind_label": str,
    "question": str,
    "prompt": str,
    "choices": ListOf(CHOICE),
    "category": str,
    "category_label": str,
    # 문장 문제면 phrase 나 error, 단어 문제면 "".
    "sentence_kind": str,
    "answered": int,
}

ROUND_QUESTION = {
    **_QUESTION,
    # 이 문제에 주는 시간(3000 이나 7000).
    "time_limit_ms": int,
    "skips_left": int,
    # 판이 끝나는 시각. 길이가 아니라 1970년 기준 밀리초라 32비트를 넘는다. Long 으로 받는다.
    "deadline_ms": int,
}
# 일일공부는 이어 풀 때 저장해 둔 문제를 그대로 준다. 그래서 나중에 문제에 칸이 늘면, 늘기
# 전에 시작한 사람은 그 칸이 없는 문제를 받는다. 앱은 새 칸에 기본값을 둔다.
DAILY_QUESTION = {**_QUESTION, "total": int}
REVIEW_QUESTION = {**_QUESTION, "total": int}

# 답한 뒤 정답을 보여 주는 데 쓰는 칸. answer_type 은 word 나 sentence.
_ANSWER = {"correct": bool, "answer_type": str, "answer_text": str, "answer_extra": str}

# POST rounds/(201). 로그인 없이도 된다. 보내는 것은 없다.
ROUND_START = {
    "token": str,
    "question": ROUND_QUESTION,
    "round_seconds": int,
    "max_skips": int,
    "reaction_pause_ms": int,
}

# POST rounds/answer/. 보내는 것은 {token, choice_id} 나 {token, skip: true}. 답할 때마다 새
# token 이 오고 다음 요청에는 그것을 쓴다.
ROUND_ANSWER = {
    "token": str,
    "result": {**_ANSWER, "skipped": bool, "in_time": bool, "score": int, "elapsed_ms": int},
    # 시간이 다 되면 null 이다.
    "question": Nullable(ROUND_QUESTION),
    "finished": bool,
}

# POST rounds/finish/. 보내는 것은 {token}. 로그인하지 않았으면 guest 가 true 이고 기록되지 않는다.
ROUND_FINISH = {
    "score": int,
    "answered": int,
    "correct": int,
    "skipped": int,
    "recorded": bool,
    "guest": bool,
}

BOARD_ROW = {
    "rank": int,
    "display_name": str,
    "avatar": AVATAR,
    "score": int,
    "entries": int,
    "is_me": bool,
}

# GET leaderboards/all-time/, leaderboards/streak/. 로그인 없이도 된다. rows 는 위 20명이다.
# me 는 로그인한 사람이 그 20명에 못 들었을 때만 온다.
BOARD = {"kind": str, "rows": ListOf(BOARD_ROW), "me": Nullable(BOARD_ROW)}
# GET leaderboards/weekly/. 이번 주의 첫날과 끝날(날짜)이 더 온다.
WEEKLY_BOARD = {**BOARD, "period": {"start": str, "end": str}}

# 오늘 일일공부의 진행. 아래 세 응답에 들어 있다.
STUDY = {
    # 5m, 10m, 30m
    "length": str,
    "total": int,
    "answered": int,
    "correct": int,
    "score": int,
    "bonus": int,
    "done": bool,
    "chunk_size": int,
    "chunk_count": int,
    "chunk_index": int,
}

# 문제를 풀기 전에 보여 주는 단어 카드. 다른 단어 응답과 달리 category 없이 category_label 만 온다.
STUDY_CARD = {
    "id": int,
    "term": str,
    "pronunciation": str,
    "reading": str,
    "meaning": str,
    "description": str,
    "example": str,
    "example_translation": str,
    "category_label": str,
}

# 일일공부 문제를 다 푼 뒤 볼 개념 주제. card 는 이어서 볼 카드(0 부터)다.
DAILY_TOPIC = {"id": int, "title": str, "card_count": int, "card": int}

# GET daily/?topics=1. 로그인이 필요하다(아래 복습·오답·기록도 같다). topics=1 을 안 붙이면
# 남은 주제가 있어도 그 자리에서 공부를 끝낸다. 개념을 모르는 웹과 옛 앱을 위한 것이다.
DAILY_STATE = {
    "lengths": ListOf(
        {
            "value": str,
            "label": str,
            "questions": int,
            "bonus": int,
            "words": int,
            "chunk_size": int,
            "chunk_count": int,
        }
    ),
    # 오늘 아직 시작하지 않았으면 null.
    "today": Nullable(STUDY),
    "daily_length": str,
    # 이어 풀 문제가 없으면 둘 다 null.
    "token": Nullable(str),
    "question": Nullable(DAILY_QUESTION),
    "learning": ListOf(STUDY_CARD, allow_empty=True),
    "today_words": ListOf(STUDY_CARD, allow_empty=True),
    # 비어 있지 않으면 문제는 다 풀었고 개념만 남은 것이다. token 과 question 은 null 이다.
    "topics": ListOf(DAILY_TOPIC, allow_empty=True),
}

# POST daily/(201). 보내는 것은 {length}. 하루에 한 번만 된다(두 번째는 400).
DAILY_START = {
    "token": str,
    "question": DAILY_QUESTION,
    "study": STUDY,
    "learning": ListOf(STUDY_CARD),
}

# POST daily/answer/. 보내는 것은 {token, choice_id, topics: true}. 다 풀면 token 과 question 이
# null 이다. 이때 topics 가 오면 finished 는 false 이고, 그 주제들을 다 봐야 끝난다.
DAILY_ANSWER = {
    "result": {**_ANSWER, "score": int},
    "token": Nullable(str),
    "question": Nullable(DAILY_QUESTION),
    "finished": bool,
    "study": STUDY,
    # 다음 묶음으로 넘어가는 답에만 카드가 온다.
    "learning": ListOf(STUDY_CARD, allow_empty=True),
    "topics": ListOf(DAILY_TOPIC, allow_empty=True),
}

# POST daily/topic/. 보내는 것은 {topic}. 주제 하나를 끝까지 봤다. topics 는 남은 주제다.
DAILY_TOPIC_DONE = {
    "finished": bool,
    "study": STUDY,
    "topics": ListOf(DAILY_TOPIC, allow_empty=True),
}

# GET topics/ 는 이것의 목록, PUT topics/<id>/ 는 이것 하나. 보내는 것은 {card, done}.
TOPIC_PLACE = {"topic": int, "card": int, "done": bool}

# GET review/. due 는 복습할 것의 수.
REVIEW_STATE = {"due": int, "round_size": int, "graduate_streak": int}
# POST review/(201). 복습할 것이 없으면 400 이다.
REVIEW_START = {"token": str, "question": REVIEW_QUESTION, "total": int}
# POST review/answer/. 보내는 것은 {token, choice_id}. 다 풀면 token 과 question 이 null 이다.
REVIEW_ANSWER = {
    "result": {**_ANSWER, "streak": int, "graduated": bool},
    "token": Nullable(str),
    "question": Nullable(REVIEW_QUESTION),
    "finished": bool,
}

# GET mistakes/ 의 항목(쪽으로 나뉨).
MISTAKE_ROW = {
    "id": int,
    # word, sentence
    "target_type": str,
    "target_id": int,
    "text": str,
    "meaning": str,
    "sentence_kind": str,
}

# GET history/. days 는 오늘까지 14일(날짜마다 한 칸), rounds 는 최근 판 최대 10개다.
HISTORY = {
    "days": ListOf(
        {
            "day": str,
            "total": int,
            "recorded": bool,
            # 그날 한 판을 한 적이 없으면 null.
            "best_round": Nullable(int),
            "daily_study": int,
        }
    ),
    "rounds": ListOf({"day": str, "score": int, "answered": int, "correct": int}),
}


def first_choice(question: dict) -> int:
    """맞든 틀리든 상관없다. 모양만 본다."""
    return question["choices"][0]["id"]


class RoundContractTest(ContractCase):
    @classmethod
    def setUpTestData(cls):
        seed_words(30)

    def play(self, token: str = "") -> dict:
        """시작해서 하나 답하고 하나 넘긴 뒤 끝낸다. 끝낸 응답을 돌려준다."""
        start = self.call("post", ROUNDS, token=token, expect=201).json()
        self.assert_shape(start, ROUND_START)

        body = {"token": start["token"], "choice_id": first_choice(start["question"])}
        answered = self.call("post", f"{ROUNDS}answer/", body, token=token).json()
        self.assert_shape(answered, ROUND_ANSWER)
        self.assertFalse(answered["result"]["skipped"])
        # 시간이 남았으니 다음 문제가 온다. 끝나는 시각은 32비트에 안 들어간다.
        self.assertIsNotNone(answered["question"])
        self.assertGreater(answered["question"]["deadline_ms"], 2**31)

        body = {"token": answered["token"], "skip": True}
        skipped = self.call("post", f"{ROUNDS}answer/", body, token=token).json()
        self.assert_shape(skipped, ROUND_ANSWER)
        self.assertTrue(skipped["result"]["skipped"])

        done = self.call("post", f"{ROUNDS}finish/", {"token": skipped["token"]}, token=token)
        self.assert_shape(done.json(), ROUND_FINISH)
        return done.json()

    def test_without_login(self):
        self.assertTrue(self.play()["guest"])

    def test_with_login(self):
        self.assertFalse(self.play(self.token_for(self.make_user()))["guest"])


class BoardContractTest(ContractCase):
    @classmethod
    def setUpTestData(cls):
        # 목록은 상위 20명이다. 21명을 만들어 꼴찌가 목록 밖(me)에 오게 한다.
        people = User.objects.bulk_create(
            User(email=f"p{i}@example.com", display_name=f"사람{i}") for i in range(21)
        )
        today = timezone.localdate()
        for score, person in enumerate(people, start=1):
            finish_round(person, score)
            daily(person, today, best=score, study=score)
        cls.last = people[0]

    def test_three_boards_without_login(self):
        for name, shape in (("weekly", WEEKLY_BOARD), ("all-time", BOARD), ("streak", BOARD)):
            with self.subTest(board=name):
                board = self.call("get", f"{BOARDS}{name}/").json()
                self.assert_shape(board, shape)
                self.assertIsNone(board["me"])

    def test_someone_below_the_list_gets_their_own_row(self):
        token = self.token_for(self.last)
        for name in ("weekly", "all-time"):
            with self.subTest(board=name):
                board = self.call("get", f"{BOARDS}{name}/", token=token).json()
                self.assertEqual(len(board["rows"]), 20)
                self.assert_shape(board["me"], BOARD_ROW)
                self.assertTrue(board["me"]["is_me"])


class DailyContractTest(ContractCase):
    @classmethod
    def setUpTestData(cls):
        seed_words(120)

    def setUp(self):
        super().setUp()
        self.token = self.token_for(self.make_user())

    def test_before_starting(self):
        state = self.call("get", DAILY, token=self.token).json()
        self.assert_shape(state, DAILY_STATE)
        self.assertIsNone(state["today"])
        self.assertIsNone(state["token"])
        self.assertIsNone(state["question"])

    def test_start_answer_resume_and_finish(self):
        start = self.call("post", DAILY, {"length": "5m"}, token=self.token, expect=201).json()
        self.assert_shape(start, DAILY_START)

        # 앱을 껐다 켜면 토큰이 없다. 다시 물으면 같은 문제를 이어 준다.
        resumed = self.call("get", DAILY, token=self.token).json()
        self.assert_shape(resumed, DAILY_STATE)
        self.assertIsInstance(resumed["token"], str)
        self.assertIsNotNone(resumed["question"])
        self.assertIsNotNone(resumed["today"])

        token, question = start["token"], start["question"]
        for _ in range(start["study"]["total"]):
            body = {"token": token, "choice_id": first_choice(question)}
            answered = self.call("post", f"{DAILY}answer/", body, token=self.token).json()
            self.assert_shape(answered, DAILY_ANSWER)
            token, question = answered["token"], answered["question"]
            if answered["finished"]:
                break
        # 다 풀면 토큰과 문제가 둘 다 null 이다.
        self.assertTrue(answered["finished"])
        self.assertIsNone(answered["token"])
        self.assertIsNone(answered["question"])
        self.assertTrue(answered["study"]["done"])

        after = self.call("get", DAILY, token=self.token).json()
        self.assert_shape(after, DAILY_STATE)
        self.assertTrue(after["today_words"])

    def test_topics_after_the_questions(self):
        topic = make_topic(1)
        token = self.call("post", DAILY, {"length": "5m"}, token=self.token, expect=201).json()["token"]
        while token:
            # 틀려도 된다. 문제를 다 풀기만 하면 개념이 나온다.
            body = {"token": token, "choice_id": -1, "topics": True}
            last = self.call("post", f"{DAILY}answer/", body, token=self.token).json()
            token = last["token"]
        self.assert_shape(last, DAILY_ANSWER)
        self.assertEqual((last["finished"], len(last["topics"])), (False, 1))

        place = f"/api/learning/topics/{topic.pk}/"
        saved = self.call("put", place, {"card": 1, "done": False}, token=self.token).json()
        self.assert_shape(saved, TOPIC_PLACE)
        places = self.call("get", "/api/learning/topics/", token=self.token).json()
        self.assert_shape(places, ListOf(TOPIC_PLACE))

        state = self.call("get", f"{DAILY}?topics=1", token=self.token).json()
        self.assert_shape(state, DAILY_STATE)
        self.assertEqual(state["topics"][0]["card"], 1)

        done = self.call("post", f"{DAILY}topic/", {"topic": topic.pk}, token=self.token).json()
        self.assert_shape(done, DAILY_TOPIC_DONE)
        self.assertTrue(done["finished"])


class ReviewContractTest(ContractCase):
    def setUp(self):
        super().setUp()
        seed_words(20)
        self.user = self.make_user()
        self.token = self.token_for(self.user)
        for _ in range(3):
            mark(self.user, make_word(), wrong=True)

    def test_how_much_is_due(self):
        self.assert_shape(self.call("get", REVIEW, token=self.token).json(), REVIEW_STATE)

    def test_start_and_answer_to_the_end(self):
        start = self.call("post", REVIEW, {}, token=self.token, expect=201).json()
        self.assert_shape(start, REVIEW_START)

        token, question = start["token"], start["question"]
        for _ in range(start["total"]):
            body = {"token": token, "choice_id": first_choice(question)}
            answered = self.call("post", f"{REVIEW}answer/", body, token=self.token).json()
            self.assert_shape(answered, REVIEW_ANSWER)
            token, question = answered["token"], answered["question"]
        self.assertTrue(answered["finished"])
        self.assertIsNone(answered["token"])
        self.assertIsNone(answered["question"])


class RecordContractTest(ContractCase):
    def setUp(self):
        super().setUp()
        self.user = self.make_user()
        self.token = self.token_for(self.user)

    def test_mistakes_hold_words_and_sentences(self):
        mark(self.user, make_word(), wrong=True)
        mark(self.user, make_sentence(), wrong=True)
        page = self.call("get", "/api/learning/mistakes/", token=self.token).json()
        self.assert_shape(page, page_of(MISTAKE_ROW))
        self.assertEqual({row["target_type"] for row in page["results"]}, {"word", "sentence"})

    def test_history(self):
        finish_round(self.user, 7)
        daily(self.user, timezone.localdate(), best=7, study=3)
        history = self.call("get", "/api/learning/history/", token=self.token).json()
        self.assert_shape(history, HISTORY)
        # 앱은 14칸으로 그린다. 기록이 있는 날은 그날의 최고 점수가 숫자로 온다.
        self.assertEqual(len(history["days"]), 14)
        self.assertTrue(any(type(day["best_round"]) is int for day in history["days"]))
