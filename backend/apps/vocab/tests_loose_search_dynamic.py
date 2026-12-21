"""붙여 넣은 에러로 한 번 더 찾는 문장 검색(loose_search.py)을 밖에서 깨 보는 시험.

tests_loose_search.py 는 찾는 품질을 본다. 여기서는 검수 게이트, 다른 필터·쪽 번호·정렬과
함께 쓸 때, 이상한 입력, 쿼리 수처럼 "새 길이 뚫리지 않는가" 를 본다.
"""

from django.contrib.auth import get_user_model
from django.db import connection
from django.test import TestCase
from django.test.utils import CaptureQueriesContext

from .models import LearningItem, Sentence, SentenceKind, Word

URL = "/api/vocab/sentences/"

TRACEBACK = (
    "Traceback (most recent call last):\n"
    '  File "main.py", line 1, in <module>\n'
    "    import requests\n"
    "ModuleNotFoundError: No module named 'requests'"
)


def sentence(text: str, **extra) -> Sentence:
    fields = {"translation": "해석", "kind": SentenceKind.ERROR, "is_reviewed": True, **extra}
    return Sentence.objects.create(text=text, **fields)


class LooseSearchCase(TestCase):
    """붙여 넣은 TRACEBACK 에 대해
    - unreviewed: 통째로 덮여(덮인 비율 1.0) 가장 가깝지만 검수 전이다.
    - reviewed: 5낱말 중 3낱말이 덮여(0.6) 그다음이다.
    게이트가 살아 있으면 손님에게는 reviewed 만 나가야 한다.
    """

    def setUp(self):
        self.unreviewed = sentence("ModuleNotFoundError: No module named 'x'", is_reviewed=False)
        self.reviewed = sentence(
            "ModuleNotFoundError: cannot import module from package",
            category=LearningItem.Category.DEBUG,
        )
        sentence("npm error ERESOLVE unable to resolve dependency tree")

    def get(self, params: dict | None = None, path: str = URL):
        return self.client.get(path, params or {})

    def texts(self, search: str, **params) -> list[str]:
        res = self.get({"search": search, **params})
        self.assertEqual(res.status_code, 200, res.content[:300])
        body = res.json()
        # count 와 results 가 어긋나면 화면의 "N건" 과 목록이 다르다.
        self.assertEqual(body["count"], len(body["results"]))
        return [row["text"] for row in body["results"]]

    def login(self, **extra):
        user = get_user_model().objects.create_user(email="u@example.com", **extra)
        self.client.force_login(user)


class ReviewGateTest(LooseSearchCase):
    def test_guest_never_gets_unreviewed_even_when_it_is_closest(self):
        """두 번째 검색도 검수된 문장 안에서만 고른다. 더 가까운 검수 전 문장이 있어도."""
        self.assertEqual(self.texts(TRACEBACK), [self.reviewed.text])

    def test_logged_in_non_staff_never_gets_unreviewed(self):
        self.login()
        self.assertEqual(self.texts(TRACEBACK), [self.reviewed.text])

    def test_only_unreviewed_match_gives_empty(self):
        self.reviewed.is_reviewed = False
        self.reviewed.save()
        self.assertEqual(self.texts(TRACEBACK), [])

    def test_inactive_staff_is_treated_as_guest(self):
        self.login(is_staff=True, is_active=False)
        self.assertEqual(self.texts(TRACEBACK), [self.reviewed.text])

    def test_staff_sees_unreviewed_for_review(self):
        """검수자는 검수하려면 검수 전 문장을 봐야 한다. 가장 가까운 것이 그것이다."""
        self.login(is_staff=True)
        self.assertEqual(self.texts(TRACEBACK), [self.unreviewed.text])

    def test_unreviewed_detail_stays_404_with_search(self):
        res = self.get({"search": TRACEBACK}, path=f"{URL}{self.unreviewed.pk}/")
        self.assertEqual(res.status_code, 404)


class OtherFiltersTest(LooseSearchCase):
    def test_kind_filter_applies(self):
        self.assertEqual(self.texts(TRACEBACK, kind=SentenceKind.PHRASE), [])
        self.assertEqual(self.texts(TRACEBACK, kind=SentenceKind.ERROR), [self.reviewed.text])

    def test_category_filter_applies(self):
        self.assertEqual(self.texts(TRACEBACK, category="git"), [])
        self.assertEqual(self.texts(TRACEBACK, category="debug"), [self.reviewed.text])

    def test_exam_filters_apply(self):
        self.assertEqual(self.texts(TRACEBACK, is_exam="true"), [])
        self.reviewed.is_exam = True
        self.reviewed.exam_subject = LearningItem.ExamSubject.values[0]
        self.reviewed.save()
        self.assertEqual(self.texts(TRACEBACK, is_exam="true"), [self.reviewed.text])
        other = LearningItem.ExamSubject.values[1]
        self.assertEqual(self.texts(TRACEBACK, exam_subject=other), [])

    def test_bad_filter_value_is_400_not_500(self):
        for params in ({"kind": "nope"}, {"category": "nope"}, {"exam_subject": "nope"}):
            with self.subTest(params=params):
                res = self.get({"search": TRACEBACK, **params})
                self.assertEqual(res.status_code, 400)


class PagingAndOrderingTest(LooseSearchCase):
    def make_ties(self, n: int = 25) -> None:
        # 모두 "npm error code ..." 로 붙여 넣은 글에 똑같이 덮인다.
        for i in range(n):
            sentence(f"npm error code 'E4{i:02d}'")

    def test_page_last_matches_page_one(self):
        self.make_ties()
        first = self.get({"search": "npm ERR! code E999 foo"}).json()
        last = self.get({"search": "npm ERR! code E999 foo", "page": "last"}).json()
        self.assertEqual(first["count"], 20)
        self.assertEqual(last, first)

    def test_page_one_explicit(self):
        self.assertEqual(self.texts(TRACEBACK, page="1"), [self.reviewed.text])

    def test_ties_never_spill_to_a_second_page(self):
        """한 쪽(20)보다 많이 같아도 다음 쪽 링크를 만들지 않는다. 만들면 그 링크는 404 다."""
        self.make_ties()
        body = self.get({"search": "npm ERR! code E999 foo"}).json()
        self.assertEqual(len(body["results"]), 20)
        self.assertEqual(body["count"], 20)
        self.assertIsNone(body["next"])
        self.assertIsNone(body["previous"])

    def test_bad_page_numbers_are_404_not_500(self):
        for page in ("2", "0", "-1", "abc", "9" * 30, "999999"):
            with self.subTest(page=page):
                res = self.get({"search": TRACEBACK, "page": page})
                self.assertEqual(res.status_code, 404)

    def test_ordering_applies_to_fallback(self):
        self.make_ties(5)
        asc = self.texts("npm ERR! code E999 foo", ordering="id")
        desc = self.texts("npm ERR! code E999 foo", ordering="-id")
        self.assertEqual(len(asc), 5)
        self.assertEqual(desc, list(reversed(asc)))

    def test_unknown_ordering_is_ignored(self):
        self.assertEqual(self.texts(TRACEBACK, ordering="text;drop"), [self.reviewed.text])

    def test_shuffle_keeps_the_same_set(self):
        self.make_ties(5)
        plain = self.texts("npm ERR! code E999 foo")
        for seed in ("abc", "x" * 500, "\x00", " "):
            with self.subTest(seed=seed):
                shuffled = self.texts("npm ERR! code E999 foo", shuffle=seed)
                self.assertCountEqual(shuffled, plain)


class OddInputTest(LooseSearchCase):
    def assert_ok(self, search: str) -> list[str]:
        return self.texts(search)

    def test_blank_and_whitespace(self):
        # 보통 검색어가 없는 것이라 목록 전체(검수된 둘)다. 두 번째 검색은 돌 일이 없다.
        for search in ("", "   ", "\n\t "):
            with self.subTest(search=repr(search)):
                self.assertEqual(len(self.assert_ok(search)), 2)

    def test_whitespace_search_on_empty_filter_stays_empty(self):
        """다른 필터로 0건이고 검색어가 공백뿐이어도 두 번째 검색이 무엇을 내놓으면 안 된다."""
        self.assertEqual(self.texts("   ", kind=SentenceKind.PHRASE), [])

    def test_lone_quotes_act_like_blank(self):
        """따옴표 하나는 보통 검색이 낱말 없음으로 본다(원래 그랬다). 500 이 아니면 된다."""
        for search in ("'", '"""'):
            with self.subTest(search=search):
                self.assertEqual(len(self.assert_ok(search)), 2)

    def test_quotes_digits_punctuation_only(self):
        for search in ("'''''", "`'\"" * 2000, "12345 67890", "1" * 30000, "!!! ??? ..."):
            with self.subTest(search=search[:20]):
                self.assertEqual(self.assert_ok(search), [])

    def test_null_byte_is_400(self):
        res = self.get({"search": "ModuleNotFoundError\x00 module named"})
        self.assertEqual(res.status_code, 400)

    def test_invalid_utf8_and_surrogate_bytes(self):
        # 대리 문자(\ud800)를 UTF-8 로 적은 바이트와 낱바이트 FF. 장고가 U+FFFD 로 바꾼다.
        for raw in ("%ED%A0%80", "%FF%FE", "%ED%A0%80+module+named+ModuleNotFoundError"):
            with self.subTest(raw=raw):
                res = self.client.get(f"{URL}?search={raw}")
                self.assertEqual(res.status_code, 200)

    def test_like_wildcards_are_literal(self):
        """% 와 _ 는 LIKE 의 와일드카드다. 그대로 들어가면 아무 문장에나 맞는다."""
        self.assertEqual(self.assert_ok("%%% ___ %%%_ ___%"), [])

    def test_huge_single_word(self):
        self.assertEqual(self.assert_ok("a" * 60000), [])

    def test_huge_paste_still_finds_the_last_line_with_bounded_sql(self):
        """수만 자를 붙여 넣어도 쿼리 수와 LIKE 수가 늘지 않고, 맨 끝 에러 줄은 찾는다."""
        noise = "".join(
            f'  File "/venv/lib/mod{i}.py", line {i}, in handler_{chr(97 + i % 26)}{i % 7}x\n'
            f"    value_{chr(97 + i % 26)}_{chr(98 + i % 20)}word = compute(item)\n"
            for i in range(1500)
        )
        pasted = (
            "Traceback (most recent call last):\n"
            + noise
            + "    import y\nModuleNotFoundError: No module named 'y'"
        )
        self.assertGreater(len(pasted), 50000)
        with CaptureQueriesContext(connection) as ctx:
            texts = self.assert_ok(pasted)
        self.assertEqual(texts, [self.reviewed.text])
        self.assertLessEqual(len(ctx.captured_queries), 7)
        # 두 번째 검색의 낱말 세기 쿼리(COUNT ... FILTER). 낱말 하나에 LIKE 하나다.
        counting = [q["sql"] for q in ctx.captured_queries if "FILTER (WHERE" in q["sql"]]
        self.assertEqual(len(counting), 1)
        # loose_search.MAX_TERMS 를 읽지 않고 숫자로 적는다. 상한이 풀리면 그 값도 함께 바뀐다.
        self.assertLessEqual(counting[0].count("LIKE"), 20)

    def test_many_repeated_words_are_deduplicated(self):
        pasted = "ModuleNotFoundError import module " * 3000
        self.assertEqual(self.assert_ok(pasted), [self.reviewed.text])

    def test_repeated_search_param_uses_one_value(self):
        res = self.client.get(f"{URL}?search=zzz&search=ModuleNotFoundError+import+module+qqq")
        self.assertEqual(res.status_code, 200)
        self.assertEqual([r["text"] for r in res.json()["results"]], [self.reviewed.text])


class QueryCountTest(LooseSearchCase):
    def test_found_search_with_filters_adds_no_query(self):
        with self.assertNumQueries(3):
            self.assertEqual(
                self.texts("ERESOLVE", kind=SentenceKind.ERROR, ordering="-id"),
                ["npm error ERESOLVE unable to resolve dependency tree"],
            )

    def test_fallback_query_count_is_bounded(self):
        """개수·번호(보통 검색) + 낱말 세기·후보(두 번째) + 개수·번호·줄. 일곱을 넘지 않는다."""
        with CaptureQueriesContext(connection) as ctx:
            self.assertEqual(self.texts(TRACEBACK), [self.reviewed.text])
        self.assertLessEqual(len(ctx.captured_queries), 7)

    def test_fallback_with_too_few_words_skips_the_db(self):
        """쓸 낱말이 둘도 안 되면 두 번째 검색은 쿼리를 하나도 안 쓴다."""
        with CaptureQueriesContext(connection) as ctx:
            self.assertEqual(self.texts("zzzqqq"), [])
        plain = len(ctx.captured_queries)
        with CaptureQueriesContext(connection) as ctx:
            self.assertEqual(self.texts("zzzqqq 'only' 12"), [])
        self.assertEqual(len(ctx.captured_queries), plain)


class OtherListsUnaffectedTest(LooseSearchCase):
    def test_words_list_does_not_fall_back_and_keeps_query_count(self):
        Word.objects.create(
            term="ModuleNotFoundError", meaning="모듈 없음 import module", is_reviewed=True
        )
        with self.assertNumQueries(2):
            res = self.client.get("/api/vocab/words/", {"search": TRACEBACK})
        self.assertEqual(res.status_code, 200)
        self.assertEqual(res.json()["results"], [])

    def test_sentence_actions_ignore_loose(self):
        """kinds·categories 같은 다른 동작은 검색어와 상관없이 그대로다."""
        for action in ("kinds", "categories"):
            with self.subTest(action=action):
                res = self.get({"search": TRACEBACK}, path=f"{URL}{action}/")
                self.assertEqual(res.status_code, 200)
                self.assertIsInstance(res.json(), list)
