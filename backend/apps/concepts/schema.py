"""개념 글(content/<slug>.json)의 모양과 검사.

글을 넣는 명령(load_topics), 초안을 뽑는 명령(draft_topics), CI 테스트가 같이 쓴다. 앱은 여기서 정한
모양만 믿고 그림을 그리므로, 장면이 없는 칸을 가리키는 것 같은 실수를 여기서 막는다.

파일 하나가 주제 하나다.

    slug      파일 이름과 같다. 주제를 알아보는 값이라 공개한 뒤에는 바꾸지 않는다.
    code      A01~C99. 배우는 순서를 정한다(order_of).
    area      Topic.Area 의 값
    title, summary
    words     어느 카드의 terms 에도 없지만 단어 상세에서 이 주제로 이어 줄 영어 낱말. 본문이 우리말로라도
              설명한 것만 적는다. 없으면 빈 목록
    sources   사실을 확인한 자리. 화면에 안 나온다.
    cards     3~5장. 저마다 title, summary, figure, body(문단 목록), ask, answer, checks(3개),
              terms(1~5개): [{term, note}]

그림(figure)은 kind, alt, scenes 와 종류마다 다른 처음 모습을 갖는다. 장면은 caption 이 꼭
있어야 하고 mark(강조할 것)와 speak 를 더할 수 있다. speak 는 소리로만 읽는 말이다. 자막을 그대로
읽으면 뜻이 바뀌는 장면(식, 주소, 경로)에만 사람이 쓴다. 앱은 읽지 않는다. k 번째 장면의 모습은
처음부터 k 번째까지를 차례로 적용한 결과다. 다만 send, mark, arrows 는 그 장면에만 보인다. now·rows_shown·side 처럼 값 하나인
칸을 안 적은 장면은 앞 장면 것을 그대로 쓴다. 첫 장면부터 안 적으면 now 와 rows_shown 은 모두
보이고 side 는 비어 있다.

본문의 `코드` 표시는 카드의 title, summary, body, ask, answer, checks, note 에서만 그려진다.
그 밖의 글(자막, 그림 안 글자, 주제의 제목과 소개)에 쓰면 ` 가 그대로 보인다.

    exchange  actors(2~4): [이름]. 장면 send: [{from, to, label, lost}]. from·to·mark 는 이름이다.
    boxes     groups(1~4): [{title, cells(1~12): [{id, label}]}], tiles(0~12): [{id, label, at}].
              한 칸에는 타일이 하나만 놓인다. 장면 move: {타일: 칸}, set: {칸이나 타일: 글자}, arrows: [[출발, 도착]].
              at 이 null 이면 아직 안 보이는 타일이고, move 에 null 을 주면 사라진다.
              묶음은 위에서 아래로 놓이고, 칸이 하나뿐인 묶음이 이어지면 옆으로 나란히 놓인다.
    graph     nodes(2~16): [{id, label, x, y}]. x 와 y 는 0~100, y 는 아래로 갈수록 크다.
              edges: [{id, from, to, label}], directed.
              장면 set: {id: 글자}, show·hide: [id]. 처음에는 모두 보인다. 나중에 나올 것은
              첫 장면에서 hide 한다. 점을 숨기면 그 점에 닿은 선도 같이 안 보인다.
    table     columns(2~4), rows(1~8). 장면 set: {"r0c1": 글자}, rows_shown(보이는 행 수).
              mark 는 칸 "r0c1", 행 "r0", 열 "c1".
    timeline  lanes(1~5): [이름], length(1~100), bars(1~20): [{id, lane, from, to, label}]. 같은 줄의 막대는
              겹치지 않는다.
              장면 now(여기까지 그린다). mark 는 막대 id.
    code      name, lines. 장면 mark: [줄 번호(1부터)], side(0~5): [{label, value}].
"""
# 위 설명은 prompts/topic.py 가 초안을 쓰는 모델에 그대로 보낸다. 고치면 만들어지는 글도 달라진다.

from __future__ import annotations

import json
import re
from collections import Counter
from pathlib import Path
from typing import Any, Callable

from apps.ai_pipeline.bulk import tone_problems

from .models import Topic

CONTENT_DIR = Path(__file__).parent / "content"

CARDS = (3, 5)
SCENES = (3, 10)
# 카드 한 장의 본문. 문단을 모두 더한 길이다.
BODY = (300, 1000)
LIMITS = {
    "title": 40,
    "topic_summary": 60,
    "card_summary": 100,
    "caption": 60,
    "speak": 100,
    "ask": 80,
    "answer": 350,
    "check": 60,
    "note": 60,
    "code_line": 60,
}
CODE_LINES = 16
# 시간 막대 그림의 폭에 들어가는 한글 글자 수. 360dp 폰에서 그림 폭 276dp 를 글자 폭 12dp 로 나눈 값이다.
BAR_ROOM = 23

# 번호 앞글자가 맡는 분야. 배우는 순서를 앞글자 셋에서 번갈아 가져온다.
AREAS = {
    "A": (Topic.Area.COMPUTER, Topic.Area.DATABASE, Topic.Area.SYSTEM),
    "B": (Topic.Area.NETWORK, Topic.Area.WEB, Topic.Area.SECURITY),
    "C": (Topic.Area.ALGORITHM, Topic.Area.CLOUD, Topic.Area.TOOL),
}
_CODE = re.compile(r"[ABC][0-9][0-9]")
_SLUG = re.compile(r"[a-z0-9]+(-[a-z0-9]+)*")
_CODE_SPAN = re.compile(r"`[^`]+`")


def order_of(code: str) -> int:
    """배우는 순서. A01 A02 A03 B01 B02 B03 C01 C02 C03 A04 ... 로 세 개씩 번갈아 간다.

    한 분야가 며칠 이어지면서도 질리지 않게 하려는 것이다.
    """
    number = int(code[1:]) - 1
    return number // 3 * 9 + "ABC".index(code[0]) * 3 + number % 3 + 1


def read_files() -> dict[str, Any]:
    """파일 이름(확장자 뺌) -> 내용. JSON 이 깨진 파일은 ValueError 로 이름을 알린다."""
    topics = {}
    for path in sorted(CONTENT_DIR.glob("*.json")):
        try:
            topics[path.stem] = json.loads(path.read_text(encoding="utf-8"))
        except ValueError as exc:
            raise ValueError(f"{path.name}: JSON 을 읽지 못했습니다 - {exc}") from exc
    return topics


def check_files(topics: dict[str, Any]) -> list[str]:
    """모든 파일의 문제. 파일끼리 번호가 겹치는 것까지 본다."""
    found = []
    for name, topic in topics.items():
        found += [f"{name}: {p}" for p in problems(topic)]
        if isinstance(topic, dict) and topic.get("slug") != name:
            found.append(f"{name}: slug 가 파일 이름과 다름({topic.get('slug')})")
    codes = Counter(str(t.get("code")) for t in topics.values() if isinstance(t, dict))
    found += [f"번호 {code} 가 {n}개 파일에 있음" for code, n in codes.items() if n > 1]
    return found


def problems(topic: Any) -> list[str]:
    """주제 하나의 문제 목록. 비어 있으면 통과다. 모양이 크게 틀려도 예외를 내지 않는다."""
    check = _Check()
    _topic(check, topic)
    return check.found


class _Check:
    """문제를 모으는 그릇. 메서드는 쓸 수 있는 값이면 그 값을, 아니면 빈 값을 돌려준다."""

    def __init__(self) -> None:
        self.found: list[str] = []

    def say(self, where: str, what: str) -> None:
        self.found.append(f"{where} {what}")

    def keys(self, where: str, value: Any, need: set[str], may: set[str] = frozenset()) -> dict:
        if not isinstance(value, dict):
            self.say(where, "가 객체가 아님")
            return {}
        for key in sorted(need - value.keys()):
            self.say(where, f"에 {key} 가 없음")
        # 이름을 잘못 적은 칸은 앱이 조용히 무시한다. 여기서 알린다.
        for key in sorted(value.keys() - need - may):
            self.say(where, f"에 모르는 칸 {key}")
        return value

    def items(self, where: str, value: Any, low: int = 0, high: int | None = None) -> list:
        if not isinstance(value, list):
            self.say(where, "가 목록이 아님")
            return []
        if len(value) < low or (high is not None and len(value) > high):
            count = f"{low}~{high}개여야" if high is not None else f"{low}개 이상이어야"
            self.say(where, f"가 {len(value)}개({count} 함)")
        return value

    def text(self, where: str, value: Any, limit: int | None = None, code: bool = False) -> str:
        """화면에 나오는 글. code 는 `코드` 표시를 그려 주는 자리인지다(모듈 머리말)."""
        if not isinstance(value, str) or not value.strip():
            self.say(where, "가 비었거나 글자가 아님")
            return ""
        if value != value.strip():
            self.say(where, "앞뒤에 빈칸이 있음")
        if limit and len(value) > limit:
            self.say(where, f"가 {limit}자를 넘음({len(value)}자)")
        for problem in tone_problems(value):
            self.say(where, problem)
        # 코드 안의 ** 는 글자다(`**/node_modules`). 빼고 본다.
        rest = _CODE_SPAN.sub("", value) if code else value
        if "`" in rest:
            self.say(where, "에 짝이 안 맞는 ` 가 있음" if code else "에는 ` 표시를 못 씀")
        if "**" in rest or "](" in rest:
            self.say(where, "에 화면이 모르는 표시가 있음(** 나 링크)")
        return value

    def label(self, where: str, value: Any) -> None:
        """그림 안의 글자. 빈 칸은 빈 글자로 적는다."""
        if value != "":
            self.text(where, value)

    def raw(self, where: str, value: Any, limit: int) -> None:
        """코드 한 줄. 말투와 앞뒤 빈칸은 안 본다."""
        if not isinstance(value, str):
            self.say(where, "이 글자가 아님")
        elif len(value) > limit:
            self.say(where, f"이 {limit}자를 넘음({len(value)}자)")
        elif "\n" in value:
            self.say(where, "에 줄바꿈이 있음")

    def number(
        self, where: str, value: Any, low: float, high: float, whole: bool = False
    ) -> float:
        kinds = int if whole else (int, float)
        if isinstance(value, bool) or not isinstance(value, kinds):
            self.say(where, "가 정수가 아님" if whole else "가 숫자가 아님")
            return low
        if not low <= value <= high:
            self.say(where, f"가 {value}({low}~{high} 여야 함)")
            # 아주 큰 정수를 그대로 돌려주면 뒤의 계산에서 OverflowError 가 난다.
            return low if value < low else high
        return value

    def one_of(self, where: str, value: Any, known: set) -> bool:
        # 목록이나 객체가 들어오면 집합에서 찾다가 예외가 난다. True 는 1 과 같아 따로 뺀다.
        if isinstance(value, (str, int)) and not isinstance(value, bool) and value in known:
            return True
        self.say(where, f"가 없는 것을 가리킴({value})")
        return False

    def pairs(self, where: str, value: Any) -> dict:
        """{이름: 값} 을 적는 칸."""
        if isinstance(value, dict):
            return value
        self.say(where, "가 객체가 아님")
        return {}

    def ids(self, where: str, rows: list[dict]) -> set[str]:
        """id 칸을 모은다. 글자가 아니거나 겹치면 알린다."""
        ids = [self.text(f"{where} {i + 1}번째 id", row.get("id")) for i, row in enumerate(rows)]
        for name, n in Counter(filter(None, ids)).items():
            if n > 1:
                self.say(where, f"에 id {name} 가 {n}번 나옴")
        return set(filter(None, ids))


def _topic(check: _Check, topic: Any) -> None:
    need = {"slug", "code", "area", "title", "summary", "words", "sources", "cards"}
    topic = check.keys("주제", topic, need)
    if not topic:
        return
    slug = check.text("slug", topic.get("slug"), 50)
    if slug and not _SLUG.fullmatch(slug):
        check.say("slug", "는 영어 소문자·숫자·붙임표만 씀")
    code = check.text("code", topic.get("code"))
    if code and (not _CODE.fullmatch(code) or code.endswith("00")):
        check.say("code", f"가 A01~C99 꼴이 아님({code})")
    elif code:
        check.one_of(f"area({code})", topic.get("area"), set(AREAS[code[0]]))
    check.text("title", topic.get("title"), LIMITS["title"])
    check.text("summary", topic.get("summary"), LIMITS["topic_summary"])
    for i, word in enumerate(check.items("words", topic.get("words"))):
        check.text(f"words {i + 1}번째", word)
    for i, source in enumerate(check.items("sources", topic.get("sources"), 1)):
        check.text(f"sources {i + 1}번째", source)
    for i, card in enumerate(check.items("cards", topic.get("cards"), *CARDS)):
        _card(check, f"카드 {i + 1}", card)


def _card(check: _Check, where: str, card: Any) -> None:
    need = {"title", "summary", "figure", "body", "ask", "answer", "checks", "terms"}
    card = check.keys(where, card, need)
    if not card:
        return
    check.text(f"{where} title", card.get("title"), LIMITS["title"], code=True)
    check.text(f"{where} summary", card.get("summary"), LIMITS["card_summary"], code=True)
    body = [
        check.text(f"{where} 본문 {i + 1}문단", p, code=True)
        for i, p in enumerate(check.items(f"{where} body", card.get("body"), 1))
    ]
    length = sum(map(len, body))
    if not BODY[0] <= length <= BODY[1]:
        check.say(where, f"본문이 {length}자({BODY[0]}~{BODY[1]}자여야 함)")
    check.text(f"{where} ask", card.get("ask"), LIMITS["ask"], code=True)
    check.text(f"{where} answer", card.get("answer"), LIMITS["answer"], code=True)
    for i, line in enumerate(check.items(f"{where} checks", card.get("checks"), 3, 3)):
        check.text(f"{where} checks {i + 1}번째", line, LIMITS["check"], code=True)
    for i, term in enumerate(check.items(f"{where} terms", card.get("terms"), 1, 5)):
        term = check.keys(f"{where} terms {i + 1}번째", term, {"term", "note"})
        check.text(f"{where} terms {i + 1}번째 term", term.get("term"), 100)
        check.text(f"{where} terms {i + 1}번째 note", term.get("note"), LIMITS["note"], code=True)
    _figure(check, f"{where} 그림", card.get("figure"))


# 장면 하나를 검사하는 함수. 앞 장면까지의 상태는 저마다 갖고 있다.
_Scene = Callable[[str, dict], None]


def _figure(check: _Check, where: str, figure: Any) -> None:
    kind = figure.get("kind") if isinstance(figure, dict) else None
    if not isinstance(kind, str) or kind not in KINDS:
        check.say(where, f"의 kind 를 모름({kind})")
        return
    start, may, scene_keys, build = KINDS[kind]
    check.keys(where, figure, {"kind", "alt", "scenes"} | start, may)
    check.text(f"{where} alt", figure.get("alt"))
    marks, look = build(check, where, figure)
    for i, scene in enumerate(check.items(f"{where} scenes", figure.get("scenes"), *SCENES)):
        at = f"{where} 장면 {i + 1}"
        scene = check.keys(at, scene, {"caption"}, {"mark", "speak"} | scene_keys)
        check.text(f"{at} caption", scene.get("caption"), LIMITS["caption"])
        if "speak" in scene:
            check.text(f"{at} speak", scene["speak"], LIMITS["speak"])
        # 옮긴 뒤의 모습에서 짚으므로 장면을 먼저 적용한다.
        look(at, scene)
        for mark in check.items(f"{at} mark", scene.get("mark", [])):
            check.one_of(f"{at} mark", mark, marks)


def _rows(check: _Check, where: str, value: Any, need: set[str], may: set[str] = frozenset()):
    return [check.keys(f"{where} {i + 1}번째", row, need, may) for i, row in enumerate(value)]


def _set(check: _Check, at: str, scene: dict, known: set[str]) -> None:
    """set: {id: 글자}."""
    for key, text in check.pairs(f"{at} set", scene.get("set", {})).items():
        if check.one_of(f"{at} set", key, known):
            check.label(f"{at} set {key}", text)


def _exchange(check: _Check, where: str, figure: dict) -> tuple[set, _Scene]:
    actors = check.items(f"{where} actors", figure.get("actors"), 2, 4)
    names = {check.text(f"{where} actors {i + 1}번째", name) for i, name in enumerate(actors)}
    if len(names) != len(actors):
        check.say(f"{where} actors", "에 같은 이름이 있음")

    def look(at: str, scene: dict) -> None:
        sends = check.items(f"{at} send", scene.get("send", []))
        for send in _rows(check, f"{at} send", sends, {"from", "to", "label"}, {"lost"}):
            check.one_of(f"{at} send from", send.get("from"), names)
            check.one_of(f"{at} send to", send.get("to"), names)
            check.text(f"{at} send label", send.get("label"))
            if send.get("from") == send.get("to"):
                check.say(f"{at} send", "의 from 과 to 가 같음")
            if not isinstance(send.get("lost", False), bool):
                check.say(f"{at} send lost", "가 참·거짓이 아님")

    return names, look


def _boxes(check: _Check, where: str, figure: dict) -> tuple[set, _Scene]:
    groups = check.items(f"{where} groups", figure.get("groups"), 1, 4)
    cells: list[dict] = []
    # 칸이 몇 번째 줄에 놓이나. 칸이 하나뿐인 묶음이 이어지면 앱이 한 줄에 나란히 놓는다.
    line_of: dict[Any, int] = {}
    line, before = -1, 0
    for group in _rows(check, f"{where} groups", groups, {"title", "cells"}):
        check.text(f"{where} groups title", group.get("title"))
        found = check.items(f"{where} cells", group.get("cells"), 1, 12)
        rows = _rows(check, f"{where} cells", found, {"id", "label"})
        if not before == len(rows) == 1:
            line += 1
        before = len(rows)
        line_of |= {str(row.get("id")): line for row in rows}
        cells += rows
    tiles = _rows(
        check, f"{where} tiles", check.items(f"{where} tiles", figure.get("tiles"), 0, 12),
        {"id", "label", "at"},
    )
    for row in [*cells, *tiles]:
        check.label(f"{where} {row.get('id')} label", row.get("label"))
    cell_ids = check.ids(f"{where} cells", cells)
    tile_ids = check.ids(f"{where} tiles", tiles)
    for name in sorted(cell_ids & tile_ids):
        check.say(where, f"의 칸과 타일이 id {name} 를 같이 씀")
    # 지금 짚을 수 있는 것. 칸과, 어느 칸에 놓여 있는 타일이다. 장면마다 고친다.
    visible = set(cell_ids)
    at_now: dict[str, str | None] = {}

    def put(here: str, tile: str, cell: Any) -> None:
        if cell is not None and not check.one_of(here, cell, cell_ids):
            return
        at_now[tile] = cell
        (visible.discard if cell is None else visible.add)(tile)

    def crowded(here: str) -> None:
        for cell, n in Counter(filter(None, at_now.values())).items():
            if n > 1:
                check.say(here, f"에서 칸 {cell} 에 타일이 {n}개 겹침")

    for tile in tiles:
        if isinstance(tile.get("id"), str):
            put(f"{where} 타일 {tile['id']} at", tile["id"], tile.get("at"))
    crowded(where)

    def look(at: str, scene: dict) -> None:
        for tile, cell in check.pairs(f"{at} move", scene.get("move", {})).items():
            if check.one_of(f"{at} move", tile, tile_ids):
                put(f"{at} move {tile}", tile, cell)
        crowded(at)
        _set(check, at, scene, cell_ids | tile_ids)
        for arrow in check.items(f"{at} arrows", scene.get("arrows", [])):
            ends = check.items(f"{at} arrows", arrow, 2, 2)
            known = [end for end in ends if check.one_of(f"{at} arrows", end, visible)]
            if len(known) == 2:
                first, last = (line_of[at_now.get(end) or end] for end in known)
                if (at_now.get(known[0]) or known[0]) == (at_now.get(known[1]) or known[1]):
                    check.say(f"{at} arrows", f"{arrow} 의 두 끝이 같은 자리")
                elif abs(first - last) > 1:
                    check.say(f"{at} arrows", f"{arrow} 가 사이에 있는 묶음 위를 지나감")

    return visible, look


def _graph(check: _Check, where: str, figure: dict) -> tuple[set, _Scene]:
    nodes = _rows(
        check, f"{where} nodes", check.items(f"{where} nodes", figure.get("nodes"), 2, 16),
        {"id", "label", "x", "y"},
    )
    edges = _rows(
        check, f"{where} edges", check.items(f"{where} edges", figure.get("edges")),
        {"id", "from", "to"}, {"label"},
    )
    node_ids = check.ids(f"{where} nodes", nodes)
    edge_ids = check.ids(f"{where} edges", edges)
    for name in sorted(node_ids & edge_ids):
        check.say(where, f"의 점과 선이 id {name} 를 같이 씀")
    spots: list[tuple[list[float], Any]] = []
    for node in nodes:
        check.text(f"{where} 점 {node.get('id')} label", node.get("label"))
        spot = [
            check.number(f"{where} 점 {node.get('id')} {axis}", node.get(axis), 0, 100)
            for axis in ("x", "y")
        ]
        # 앱(GraphFigure.kt)은 세로로 거의 안 떨어졌거나, 조금 떨어졌어도 가로 차이가 더 크면 같은 줄에
        # 놓는다. 같은 줄에서 가로로 15(360dp 폰에서 40dp 쯤)보다 가까우면 두 점이 겹친다.
        for (x, y), other in spots:
            across, down = abs(spot[0] - x), abs(spot[1] - y)
            if across < 15 and (down < 1 or down < 10 and down <= across):
                check.say(f"{where} 점 {node.get('id')}", f"가 점 {other} 와 너무 가까움")
        spots.append((spot, node.get("id")))
    for edge in edges:
        if edge.get("from") == edge.get("to"):
            check.say(f"{where} 선 {edge.get('id')}", "의 from 과 to 가 같음")
        check.one_of(f"{where} 선 {edge.get('id')} from", edge.get("from"), node_ids)
        check.one_of(f"{where} 선 {edge.get('id')} to", edge.get("to"), node_ids)
        if "label" in edge:
            check.text(f"{where} 선 {edge.get('id')} label", edge["label"])
    if not isinstance(figure.get("directed", False), bool):
        check.say(f"{where} directed", "가 참·거짓이 아님")
    ids = node_ids | edge_ids

    def look(at: str, scene: dict) -> None:
        _set(check, at, scene, ids)
        changed = []
        for key in ("show", "hide"):
            for name in check.items(f"{at} {key}", scene.get(key, [])):
                if check.one_of(f"{at} {key}", name, ids):
                    changed.append(name)
        if len(changed) != len(set(changed)):
            check.say(at, "의 show 와 hide 에 같은 것이 두 번 나옴")

    return ids, look


def _table(check: _Check, where: str, figure: dict) -> tuple[set, _Scene]:
    columns = check.items(f"{where} columns", figure.get("columns"), 2, 4)
    for i, name in enumerate(columns):
        check.text(f"{where} columns {i + 1}번째", name)
    rows = check.items(f"{where} rows", figure.get("rows"), 1, 8)
    for i, row in enumerate(rows):
        for cell in check.items(f"{where} rows {i + 1}번째", row, len(columns), len(columns)):
            check.label(f"{where} rows {i + 1}번째", cell)
    cells = {f"r{r}c{c}" for r in range(len(rows)) for c in range(len(columns))}
    marks = cells | {f"r{r}" for r in range(len(rows))} | {f"c{c}" for c in range(len(columns))}

    def look(at: str, scene: dict) -> None:
        _set(check, at, scene, cells)
        if "rows_shown" in scene:
            check.number(f"{at} rows_shown", scene["rows_shown"], 0, len(rows), whole=True)

    return marks, look


def _wide(label: str) -> float:
    """두 줄로 접었을 때 긴 줄의 폭을 한글 몇 글자인지로 어림한다. 띄어쓰기에서만 접힌다."""
    words = [
        sum(1 if "가" <= c <= "힣" else 0.75 if c.isupper() else 0.6 for c in word)
        for word in label.split() or [""]
    ]

    def line(part: list[float]) -> float:
        return sum(part) + 0.3 * (len(part) - 1)

    return min(max(line(words[:i]), line(words[i:])) for i in range(1, len(words) + 1))


def _timeline(check: _Check, where: str, figure: dict) -> tuple[set, _Scene]:
    lanes = check.items(f"{where} lanes", figure.get("lanes"), 1, 5)
    names = {check.text(f"{where} lanes {i + 1}번째", name) for i, name in enumerate(lanes)}
    if len(names) != len(lanes):
        check.say(f"{where} lanes", "에 같은 이름이 있음")
    length = check.number(f"{where} length", figure.get("length"), 1, 100)
    bars = _rows(
        check, f"{where} bars", check.items(f"{where} bars", figure.get("bars"), 1, 20),
        {"id", "lane", "from", "to", "label"},
    )
    ids = check.ids(f"{where} bars", bars)
    taken: dict[Any, list[tuple[float, float, str]]] = {}
    for bar in bars:
        here = f"{where} 막대 {bar.get('id')}"
        label = check.text(f"{here} label", bar.get("label"))
        start = check.number(f"{here} from", bar.get("from"), 0, length)
        end = check.number(f"{here} to", bar.get("to"), 0, length)
        if start >= end:
            check.say(here, f"의 from 이 to 보다 앞이 아님({start}, {end})")
        # 0.5 는 막대 양옆의 여백(6dp)이다.
        elif (_wide(label) + 0.5) * length > (end - start) * BAR_ROOM:
            check.say(here, "가 글자보다 짧음. 막대를 늘리거나 글자를 줄임")
        if check.one_of(f"{here} lane", bar.get("lane"), names):
            for s, e, other in taken.setdefault(bar["lane"], []):
                if start < e and s < end:
                    check.say(here, f"가 같은 줄의 {other} 와 겹침")
            taken[bar["lane"]].append((start, end, bar.get("id")))

    def look(at: str, scene: dict) -> None:
        if "now" in scene:
            check.number(f"{at} now", scene["now"], 0, length)

    return ids, look


def _code(check: _Check, where: str, figure: dict) -> tuple[set, _Scene]:
    check.raw(f"{where} name", figure.get("name"), LIMITS["title"])
    lines = check.items(f"{where} lines", figure.get("lines"), 1, CODE_LINES)
    for i, line in enumerate(lines):
        check.raw(f"{where} {i + 1}번째 줄", line, LIMITS["code_line"])

    def look(at: str, scene: dict) -> None:
        sides = check.items(f"{at} side", scene.get("side", []), 0, 5)
        for side in _rows(check, f"{at} side", sides, {"label", "value"}):
            check.text(f"{at} side label", side.get("label"))
            check.raw(f"{at} side value", side.get("value"), LIMITS["code_line"])

    return set(range(1, len(lines) + 1)), look


# 종류 -> (처음 모습에 꼭 있는 칸, 있어도 되는 칸, 장면에 쓸 수 있는 칸, 검사)
KINDS: dict[str, tuple[set, set, set, Callable]] = {
    "exchange": ({"actors"}, set(), {"send"}, _exchange),
    "boxes": ({"groups", "tiles"}, set(), {"move", "set", "arrows"}, _boxes),
    "graph": ({"nodes", "edges"}, {"directed"}, {"set", "show", "hide"}, _graph),
    "table": ({"columns", "rows"}, set(), {"set", "rows_shown"}, _table),
    "timeline": ({"lanes", "length", "bars"}, set(), {"now"}, _timeline),
    "code": ({"name", "lines"}, set(), {"side"}, _code),
}
