"""문장 검색이 0건일 때 붙여 넣은 에러로 한 번 더 찾는 것(loose_search.py)."""

from django.test import TestCase

from . import loose_search
from .models import Sentence, SentenceKind, Word

URL = "/api/vocab/sentences/"

TRACEBACK = (
    "Traceback (most recent call last):\n"
    '  File "main.py", line 1, in <module>\n'
    "    import requests\n"
    "ModuleNotFoundError: No module named 'requests'"
)
# 장고 안쪽 단이 길게 이어지고 진짜 에러 줄은 맨 끝에 있다.
LONG_TRACEBACK = (
    "Traceback (most recent call last):\n"
    '  File "/venv/django/core/handlers/exception.py", line 55, in inner\n'
    "    response = get_response(request)\n"
    '  File "/venv/django/core/handlers/base.py", line 197, in _get_response\n'
    "    response = wrapped_callback(request, *callback_args, **callback_kwargs)\n"
    '  File "/app/shop/views.py", line 31, in checkout\n'
    "    order = Order.objects.create(user=request.user, total=cart.total)\n"
    '  File "/venv/django/db/models/manager.py", line 87, in manager_method\n'
    "    return getattr(self.get_queryset(), name)(*args, **kwargs)\n"
    '  File "/venv/django/db/models/query.py", line 679, in create\n'
    "    obj.save(force_insert=True, using=self.db)\n"
    '  File "/venv/django/db/backends/utils.py", line 105, in _execute\n'
    "    return self.cursor.execute(sql, params)\n"
    "django.db.utils.IntegrityError: UNIQUE constraint failed: shop_order.code"
)
JAVAC = (
    "Main.java:7: error: cannot find symbol\n"
    '        Strin name = "a";\n'
    "        ^\n"
    "  symbol:   class Strin\n"
    "  location: class Main"
)


def sentence(text: str, **extra) -> Sentence:
    fields = {"translation": "해석", "kind": SentenceKind.ERROR, "is_reviewed": True, **extra}
    return Sentence.objects.create(text=text, **fields)


class LooseSearchAPITest(TestCase):
    def setUp(self):
        self.module = sentence("ModuleNotFoundError: No module named 'fastapi'")
        # 파이썬 에러마다 첫 줄로 붙는다. 이것이 진짜 에러 줄을 이기면 안 된다.
        sentence("Traceback (most recent call last):")
        self.unique = sentence("IntegrityError: UNIQUE constraint failed: accounts_user.email")
        self.symbol = sentence("error: cannot find symbol")
        # "class", "main", "cannot" 이 붙여 넣은 javac 출력과 겹치는 다른 에러.
        sentence(
            'Exception in thread "main" java.lang.ClassCastException: class java.lang.String '
            "cannot be cast to class java.lang.Integer"
        )
        sentence("npm error code E404")
        self.eresolve = sentence("npm error ERESOLVE unable to resolve dependency tree")

    def texts(self, search: str, **params) -> list[str]:
        res = self.client.get(URL, {"search": search, **params})
        self.assertEqual(res.status_code, 200)
        return [row["text"] for row in res.json()["results"]]

    def test_pasted_traceback_finds_same_error_with_other_module(self):
        self.assertEqual(self.texts(TRACEBACK), [self.module.text])

    def test_long_traceback_reaches_the_last_line(self):
        """낱말이 많으면 앞뒤에서 반씩 쓴다. 앞에서만 쓰면 맨 끝 에러 줄에 닿지 못한다."""
        self.assertEqual(self.texts(LONG_TRACEBACK), [self.unique.text])

    def test_ties_fit_in_one_page(self):
        """같은 점수인 문장이 한 쪽보다 많아도 한 쪽만 준다. 다음 쪽 링크가 있었다면 404 가 났다."""
        for n in range(25):
            sentence(f"npm error code '{n}'")
        body = self.client.get(URL, {"search": "npm ERR! code E999 foo"}).json()
        self.assertEqual(body["count"], 20)
        self.assertIsNone(body["next"])

    def test_found_search_adds_no_query(self):
        """보통 검색에 걸리면 0건인지 다시 묻지 않는다. 쪽 나누기가 원래 하던 셋(개수, 한 쪽의 번호,
        그 줄들)뿐이다."""
        with self.assertNumQueries(3):
            self.assertEqual(self.texts("dependency"), [self.eresolve.text])

    def test_error_code_must_match(self):
        """숫자가 든 낱말은 빼고 세므로, 코드를 따로 보지 않으면 E404 가 아무 npm 에러에나 덮인다."""
        self.assertEqual(
            self.texts("npm ERR! code E404\nnpm ERR! 404 Not Found"), ["npm error code E404"]
        )
        self.assertEqual(self.texts("npm ERR! code EACCES\nnpm ERR! syscall mkdir"), [])

    def test_values_that_vary_are_not_codes(self):
        """바이트 값처럼 사람마다 다른 값은 에러 코드가 아니다. VS Code 의 ts(2532) 는 TS2532 다."""
        decode = sentence(
            "UnicodeDecodeError: 'utf-8' codec can't decode byte 0xff in position 0: "
            "invalid start byte"
        )
        pasted = (
            "UnicodeDecodeError: 'cp949' codec can't decode byte 0xb0 in position 12: "
            "invalid start byte"
        )
        self.assertEqual(self.texts(pasted), [decode.text])
        ts = sentence("error TS2532: Object is possibly 'undefined'.")
        self.assertEqual(self.texts("Object is possibly 'undefined'.ts(2532)"), [ts.text])
        # MySQL 의 (HY000) 은 JDBC 메시지처럼 안 찍히는 도구가 있다.
        lock = sentence(
            "ERROR 1205 (HY000): Lock wait timeout exceeded; try restarting transaction"
        )
        pasted = "SQLException: Lock wait timeout exceeded; try restarting transaction"
        self.assertEqual(self.texts(pasted), [lock.text])

    def test_rare_words_beat_common_ones(self):
        self.assertEqual(self.texts(JAVAC), [self.symbol.text])

    def test_more_covered_words_beat_a_short_sentence(self):
        pasted = "npm ERR! code ERESOLVE\nnpm ERR! ERESOLVE unable to resolve dependency tree"
        self.assertEqual(self.texts(pasted), [self.eresolve.text])

    def test_unrelated_paste_stays_empty(self):
        """절반도 안 덮이는 문장은 다른 에러다. 엉뚱한 것을 주느니 0건이 낫다."""
        self.assertEqual(self.texts("AxiosError: Request failed with status code 401"), [])

    def test_exact_search_is_unchanged(self):
        """보통 검색에 걸리면 두 번째 검색은 돌지 않는다."""
        self.assertEqual(len(self.texts("cannot")), 2)
        self.assertEqual(self.texts("ERESOLVE"), [self.eresolve.text])

    def test_unreviewed_is_never_returned(self):
        self.module.is_reviewed = False
        self.module.save()
        self.assertEqual(self.texts(TRACEBACK), [])

    def test_other_filters_still_apply(self):
        self.assertEqual(self.texts(TRACEBACK, kind=SentenceKind.PHRASE), [])

    def test_phrases_are_not_searched_by_pasted_error(self):
        # 실무 표현은 붙여 넣을 원문이 없다. 낱말이 다 맞아도 두 번째 검색에서는 안 나온다.
        self.module.kind = SentenceKind.PHRASE
        self.module.save()
        self.assertEqual(self.texts(TRACEBACK), [])

    def test_words_list_does_not_fall_back(self):
        # 두 번째 검색이 돌면 낱말 둘이 다 맞아 나오는 단어다.
        Word.objects.create(term="import module", meaning="모듈 가져오기", is_reviewed=True)
        res = self.client.get("/api/vocab/words/", {"search": TRACEBACK})
        self.assertEqual(res.json()["results"], [])


class WordsTest(TestCase):
    def test_drops_parts_that_differ_per_person(self):
        self.assertEqual(
            loose_search.words("Uncaught TypeError: x (reading 'map') at App (App.js:12:21)"),
            ["Uncaught", "TypeError", "reading", "App"],
        )

    def test_apostrophe_is_not_a_quote(self):
        self.assertEqual(
            loose_search.words("Module not found: Error: Can't resolve 'axios' in '/app/src'"),
            ["Module", "found", "Can't", "resolve"],
        )

    def test_drops_paths_and_short_words(self):
        self.assertEqual(
            loose_search.words("CONFLICT (content): Merge conflict in src/App.js"),
            ["CONFLICT", "content", "Merge"],
        )
