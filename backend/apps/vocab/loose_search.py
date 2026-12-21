"""붙여 넣은 에러로 문장을 찾는 두 번째 검색.

보통 검색은 친 낱말이 모두 들어 있는 문장만 준다. 콘솔의 에러를 그대로 붙여 넣으면 내 파일
이름, 줄 번호, 모듈 이름이 섞여서, 같은 에러가 콘텐츠에 있어도 0건이 됐다(12-21 점검에서
흔한 에러 20개를 원문 그대로 붙여 넣으니 11개가 0건). 보통 검색이 0건일 때만 이 검색을 한다.

찾는 방법은 두 단계다.

1. 붙여 넣은 글에서 사람마다 다른 부분을 뺀 낱말이 문장 본문에 맞는 만큼 점수를 매겨 후보를
   추린다. 드문 낱말일수록 점수가 크다. "class", "main" 처럼 여러 문장에 있는 낱말보다
   "symbol" 하나가 맞는 것이 같은 에러일 가능성이 높다.
2. 후보마다 그 문장의 낱말 가운데 붙여 넣은 글에 있는 것의 비율(덮인 비율)을 잰다. 콘텐츠의
   에러 문장은 붙여 넣은 글 안에 거의 통째로 들어 있어야 같은 에러다. 가장 많이 덮인 문장들만
   주고, 덮인 비율이 같으면 점수가 큰 것만 준다. 절반도 안 덮이면 다른 에러라 후보에서 뺀다.
"""

import math
import re

from django.db.models import Case, Count, FloatField, Q, QuerySet, Value, When

from .pagination import ContentPagination

# 따옴표 안 이름('requests', "main", `TodoList`)은 사람마다 다르다. 글자 바로 뒤의 따옴표는 Can't 의
# 아포스트로피라 여는 따옴표로 보지 않는다. 보면 "Can't resolve 'axios'" 에서 resolve 가 지워진다.
_QUOTED = re.compile(r"""(?<![A-Za-z])(['"`])[^'"`\n]*\1""")
_EDGE = "()[]{}<>,.;:!?'\"`=^"
# 어느 문장에나 있어 점수를 흐리는 낱말. 둘째 줄은 파이썬 traceback 의 머리와 단마다 붙는
# 'File "...", line 12' 다. 어느 에러인지와 상관없이 늘 나온다.
_COMMON = {
    "the", "and", "for", "with", "from", "are", "was", "not", "can", "error", "that", "this",
    "traceback", "most", "recent", "call", "last", "file", "line",
}  # fmt: skip

_CODE = re.compile(r"[A-Z]{1,4}-?\d{3,6}")
_VSCODE_TS = re.compile(r"\bts\((\d+)\)", re.IGNORECASE)

# 붙여 넣은 글에서 쓰는 낱말 수. 낱말마다 LIKE 가 몇 번씩 붙는다. 넘으면 앞과 뒤에서 반씩 쓴다.
# 자바스크립트는 에러 줄이 맨 앞에, 파이썬은 맨 뒤에 있고 그 사이는 단마다 다른 코드 줄이다.
MAX_TERMS = 20
# 점수로 추린 뒤 덮인 비율을 잴 후보 수.
CANDIDATES = 50
# 문장 낱말의 이만큼은 붙여 넣은 글에 있어야 같은 에러로 본다.
MIN_COVERAGE = 0.5
# 돌려줄 문장 수의 상한. 한 쪽에 다 들어가야 한다. 다음 쪽을 부르면 보통 검색이 0건이라 쪽 번호가
# 없다는 404 를 먼저 내고, 이 검색까지 오지 않는다.
MAX_RESULTS = ContentPagination.page_size


def _tokens(text: str) -> list[str]:
    """따옴표 안과 경로·주소(/ 나 \\ 가 든 것)를 뺀 낱말들. 앞뒤 문장부호는 뗀다."""
    # 널 문자가 든 낱말은 PostgreSQL 이 받지 않는다. 보통 검색이 먼저 400 으로 막지만 여기서도 뗀다.
    tokens = _QUOTED.sub(" ", text.replace("\x00", " ")).split()
    return [t.strip(_EDGE) for t in tokens if "/" not in t and "\\" not in t]


def words(text: str) -> list[str]:
    """사람마다 다른 부분을 뺀 낱말들. 중복은 한 번만, 나온 순서대로.

    빼는 것: 따옴표 안, 경로·주소, 숫자가 든 것(App.js:12, 3000), 세 글자 미만, 흔한 낱말.
    """
    found: dict[str, str] = {}
    for word in _tokens(text):
        if any(c.isdigit() for c in word):
            continue
        key = word.lower()
        if len(word) >= 3 and key not in _COMMON:
            found.setdefault(key, word)
    return list(found.values())


def codes(text: str) -> set[str]:
    """에러 코드(E404, TS2322, ORA-00942). 대문자 몇 자에 숫자 세 자리 이상인 낱말만 본다.

    0xff(바이트), port=8000, varying(20), 0003_add_email 처럼 사람마다 다른 값은 코드로 보지 않는다.
    VS Code 가 적는 ts(2532) 는 TS2532 로 읽는다. 괄호에 싸인 것((HY000))은 도구마다 찍히기도 하고
    안 찍히기도 해서 뺀다.
    """
    text = _VSCODE_TS.sub(r"TS\1", text.replace("\x00", " "))
    found = set()
    for raw in _QUOTED.sub(" ", text).split():
        word = raw.strip(_EDGE)
        if not raw.startswith("(") and _CODE.fullmatch(word):
            found.add(word)
    return found


def closest(queryset: QuerySet, field: str, pasted: str) -> QuerySet | None:
    """붙여 넣은 글 `pasted` 와 같은 에러로 보이는 문장들. 없으면 None."""
    terms = words(pasted)
    if len(terms) > MAX_TERMS:
        terms = terms[: MAX_TERMS // 2] + terms[-(MAX_TERMS // 2) :]
    if len(terms) < 2:
        return None

    matches = [Q(**{f"{field}__icontains": t}) for t in terms]
    counts = queryset.aggregate(
        total=Count("pk"), **{f"t{i}": Count("pk", filter=m) for i, m in enumerate(matches)}
    )
    # 낱말마다 드문 정도(idf). 어느 문장에도 없는 낱말은 뺀다.
    weighted = [
        (m, math.log((counts["total"] + 1) / (counts[f"t{i}"] + 0.5)))
        for i, m in enumerate(matches)
        if counts[f"t{i}"]
    ]
    if len(weighted) < 2:
        return None

    candidates = (
        queryset.annotate(
            _hits=sum(Case(When(m, then=1), default=0) for m, _ in weighted),
            _score=sum(
                Case(When(m, then=Value(w)), default=Value(0.0), output_field=FloatField())
                for m, w in weighted
            ),
        )
        # 하나만 맞는 것은 우연이다.
        .filter(_hits__gte=2)
        .order_by("-_score", "pk")
        .values_list("pk", field, "_score")[:CANDIDATES]
    )

    # 덮인 비율이 높은 것, 같으면 드문 낱말이 더 맞은 것. 점수를 먼저 보면 긴 traceback 에서 낱말
    # 몇 개만 걸린 긴 문장이, 통째로 들어 있는 짧은 에러 줄보다 앞선다. 낱말은 통째로 맞춘다.
    # 일부만 보면 "you" 가 "your" 에, "forward" 가 "fast-forwarded" 에 맞는다.
    pasted_words = {w.lower() for w in words(pasted)}
    pasted_codes = codes(pasted)
    ranks = {}
    for pk, text, score in candidates:
        # 에러 코드는 에러의 이름이다. 문장의 코드가 붙여 넣은 글에 없으면 다른 에러다. 낱말에서는 숫자가
        # 든 것을 빼서, 이것을 안 보면 "npm error code E404" 가 {npm, code} 로 아무 npm 에러에나 덮인다.
        if not codes(text) <= pasted_codes:
            continue
        own = {w.lower() for w in words(text)}
        if not own:
            continue
        coverage = len(own & pasted_words) / len(own)
        if coverage >= MIN_COVERAGE:
            ranks[pk] = (coverage, score)
    if not ranks:
        return None
    best = max(ranks.values())
    tied = [pk for pk, r in ranks.items() if r == best]
    return queryset.filter(pk__in=tied[:MAX_RESULTS])
