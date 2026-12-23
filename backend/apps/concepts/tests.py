"""개념 글 검사, 넣는 명령, API."""

from __future__ import annotations

import copy
import http.client
import json
import tempfile
import urllib.error
from datetime import UTC, datetime
from io import StringIO
from pathlib import Path
from unittest import mock

from django.contrib.auth import get_user_model
from django.core.management import CommandError, call_command
from django.test import SimpleTestCase, TestCase, override_settings

from apps.accounts.models import LoginToken
from apps.accounts.tests_app_contract import ContractCase
from apps.vocab.models import Word

from . import audio, schema
from .models import Topic

URL = "/api/concepts/topics/"

FIGURES = {
    "exchange": {
        "kind": "exchange",
        "alt": "컴퓨터와 서버가 주고받는 그림",
        "actors": ["컴퓨터", "서버"],
        "scenes": [
            {"caption": "보냅니다.", "send": [{"from": "컴퓨터", "to": "서버", "label": "SYN"}]},
            {
                "caption": "길에서 사라집니다.",
                "send": [{"from": "서버", "to": "컴퓨터", "label": "ACK", "lost": True}],
            },
            {"caption": "끝입니다.", "mark": ["서버"]},
        ],
    },
    "boxes": {
        "kind": "boxes",
        "alt": "종이를 책상에 올리는 그림",
        "groups": [
            {"title": "메모리", "cells": [{"id": "m1", "label": "1칸"}, {"id": "m2", "label": ""}]}
        ],
        "tiles": [{"id": "a", "label": "A", "at": "m1"}, {"id": "b", "label": "B", "at": None}],
        "scenes": [
            {"caption": "A 가 있습니다.", "mark": ["a", "m1"]},
            {"caption": "옮깁니다.", "move": {"a": "m2", "b": "m1"}, "set": {"m1": "새 칸"}},
            {"caption": "A 를 치웁니다.", "move": {"a": None}, "arrows": [["b", "m2"]]},
        ],
    },
    "graph": {
        "kind": "graph",
        "alt": "점 둘을 잇는 그림",
        "directed": True,
        "nodes": [
            {"id": "n1", "label": "1", "x": 50, "y": 0},
            {"id": "n2", "label": "2", "x": 0, "y": 100},
        ],
        "edges": [{"id": "e1", "from": "n1", "to": "n2"}],
        "scenes": [
            {"caption": "하나만 보입니다.", "hide": ["n2", "e1"]},
            {"caption": "둘입니다.", "show": ["n2", "e1"], "mark": ["e1"]},
            {"caption": "이름이 바뀝니다.", "set": {"n2": "둘"}},
        ],
    },
    "table": {
        "kind": "table",
        "alt": "주문 표",
        "columns": ["주문", "고객"],
        "rows": [["1", "민수"], ["2", ""]],
        "scenes": [
            {"caption": "한 줄입니다.", "rows_shown": 1},
            {"caption": "두 줄입니다.", "rows_shown": 2, "mark": ["r1", "c0", "r1c1"]},
            {"caption": "채웁니다.", "set": {"r1c1": "지영"}},
        ],
    },
    "timeline": {
        "kind": "timeline",
        "alt": "작업 둘의 시간 막대",
        "lanes": ["CPU"],
        "length": 10,
        "bars": [
            {"id": "p1", "lane": "CPU", "from": 0, "to": 4, "label": "P1"},
            {"id": "p2", "lane": "CPU", "from": 4, "to": 10, "label": "P2"},
        ],
        "scenes": [
            {"caption": "시작합니다.", "now": 0},
            {"caption": "P1 이 끝납니다.", "now": 4, "mark": ["p1"]},
            {"caption": "P2 가 끝납니다.", "now": 10},
        ],
    },
    "code": {
        "kind": "code",
        "alt": "Dockerfile 두 줄",
        "name": "Dockerfile",
        "lines": ["FROM python:3.12", "  RUN pip install"],
        "scenes": [
            {"caption": "첫 줄입니다.", "mark": [1]},
            {"caption": "둘째 줄입니다.", "mark": [2], "side": [{"label": "레이어", "value": "2"}]},
            {"caption": "끝입니다."},
        ],
    },
}


def card(kind: str = "exchange", terms: tuple[str, ...] = ("packet",)) -> dict:
    return {
        "title": "왜 세 번 주고받을까요?",
        "summary": "서로 들리는지 확인합니다.",
        "figure": copy.deepcopy(FIGURES[kind]),
        "body": ["가" * 200, "나" * 150 + " `SYN`"],
        "ask": "왜 세 번인가요?",
        "answer": "두 번으로는 한쪽이 들리는지 알 수 없습니다.",
        "checks": ["하나", "둘", "셋"],
        "terms": [{"term": term, "note": "뜻"} for term in terms],
    }


def topic(code: str = "B05", slug: str = "tcp-vs-udp", **changes) -> dict:
    return {
        "slug": slug,
        "code": code,
        "area": schema.AREAS[code[0]][0].value,
        "title": "TCP와 UDP",
        "summary": "보내는 방법 두 가지",
        "words": [],
        "sources": ["RFC 9293 3.5절"],
        "cards": [card(), card("boxes"), card("code")],
        **changes,
    }


class SchemaTest(SimpleTestCase):
    def test_every_kind_passes(self):
        self.assertEqual(set(FIGURES), set(schema.KINDS))
        for kind in FIGURES:
            with self.subTest(kind=kind):
                self.assertEqual(schema.problems(topic(cards=[card(kind)] * 3)), [])

    def assert_found(self, text: str, data) -> None:
        found = schema.problems(data)
        self.assertTrue(any(text in p for p in found), f"{text!r} 가 없음: {found}")

    def test_each_rule_bites(self):
        """카드 한 곳만 망가뜨리면 그 규칙의 문구가 나온다. 규칙을 하나 지우면 여기서 걸린다."""
        scene = ("figure", "scenes", 1)
        rules = [
            # 종류, 바꿀 자리, 넣을 값, 나와야 할 문구
            ("exchange", ("title",), "가" * 41, "40자를 넘음"),
            ("exchange", ("summary",), "서버에서 자주 봅니다.", "봅니다"),
            ("exchange", ("answer",), "좋습니다 \U0001f600", "이모지"),
            ("exchange", ("answer",), "ㅋㅋ", "낱자모"),
            ("exchange", ("ask",), "왜 `SYN 인가요?", "짝이 안 맞는"),
            ("exchange", ("checks", 0), "**하나**", "화면이 모르는 표시"),
            ("exchange", ("terms", 0, "note"), "[뜻](x)", "화면이 모르는 표시"),
            ("exchange", ("terms", 0, "term"), "", "term 가 비었거나"),
            ("exchange", ("body",), ["짧은 글"], "본문이"),
            ("exchange", ("body",), [], "1개 이상이어야 함"),
            ("exchange", ("checks",), ["하나"], "3~3개여야 함"),
            ("exchange", ("terms",), [], "1~5개여야 함"),
            ("exchange", ("figure", "scenes"), [{"caption": "하나"}], "3~10개여야 함"),
            ("exchange", ("figure", "kind"), "video", "kind 를 모름"),
            ("exchange", ("figure", "alt"), "", "alt 가 비었거나"),
            ("exchange", ("figure", "actors"), ["서버", "서버"], "같은 이름"),
            ("exchange", (*scene, "caption"), "가" * 61, "60자를 넘음"),
            ("exchange", (*scene, "caption"), "`SYN` 을 보냅니다.", "` 표시를 못 씀"),
            ("exchange", (*scene, "speak"), "가" * 101, "100자를 넘음"),
            ("exchange", (*scene, "speak"), "", "speak 가 비었거나"),
            ("exchange", (*scene, "marks"), ["서버"], "모르는 칸 marks"),
            ("exchange", (*scene, "mark"), ["없음"], "mark 가 없는 것을"),
            ("exchange", (*scene, "send", 0, "from"), "없음", "from 가 없는 것을"),
            ("exchange", (*scene, "send", 0, "to"), "서버", "from 과 to 가 같음"),
            ("exchange", (*scene, "send", 0, "to"), "없음", "to 가 없는 것을"),
            ("exchange", (*scene, "send", 0, "label"), "", "send label 가 비었거나"),
            ("exchange", (*scene, "send", 0, "lost"), "yes", "참·거짓이 아님"),
            ("boxes", ("figure", "tiles", 1, "id"), "a", "id a 가 2번"),
            ("boxes", ("figure", "tiles", 1, "id"), "m1", "id m1 를 같이 씀"),
            ("boxes", ("figure", "tiles", 0, "label"), None, "a label 가 비었거나"),
            ("boxes", ("figure", "tiles", 0, "label"), "자주 봅니다", "봅니다"),
            ("boxes", ("figure", "groups", 0, "title"), "", "groups title 가 비었거나"),
            ("boxes", (*scene, "set"), {"m1": "자주 봅니다"}, "봅니다"),
            ("boxes", (*scene, "move"), {"a": "없음"}, "없는 것을 가리킴"),
            ("boxes", (*scene, "move"), ["a"], "move 가 객체가 아님"),
            ("boxes", (*scene, "set"), ["m1"], "set 가 객체가 아님"),
            ("boxes", ("figure", "scenes", 0, "arrows"), [["a", "b"]], "arrows 가 없는 것을"),
            ("boxes", ("figure", "scenes", 2, "mark"), ["a"], "mark 가 없는 것을"),
            ("graph", ("figure", "edges", 0, "to"), "없음", "to 가 없는 것을"),
            ("graph", ("figure", "edges", 0, "to"), "n1", "from 과 to 가 같음"),
            ("graph", ("figure", "nodes", 1), {"id": "n2", "label": "2", "x": 36, "y": 9}, "너무 가까움"),
            ("graph", ("figure", "edges", 0, "from"), "없음", "from 가 없는 것을"),
            ("graph", ("figure", "edges", 0, "label"), "", "label 가 비었거나"),
            ("graph", ("figure", "edges", 0, "id"), "n1", "id n1 를 같이 씀"),
            ("graph", ("figure", "nodes", 0, "label"), "", "label 가 비었거나"),
            ("graph", ("figure", "nodes", 0, "y"), -1, "0~100 여야"),
            ("graph", ("figure", "nodes", 0, "x"), 101, "0~100 여야"),
            ("graph", ("figure", "directed"), "yes", "참·거짓이 아님"),
            ("graph", (*scene, "show"), ["없음"], "show 가 없는 것을"),
            ("graph", (*scene, "hide"), ["n2"], "같은 것이 두 번"),
            ("table", ("figure", "rows", 0), ["1"], "2~2개여야 함"),
            ("table", ("figure", "rows", 0, 0), 1, "비었거나 글자가 아님"),
            ("table", ("figure", "columns", 0), "", "columns 1번째 가 비었거나"),
            ("table", (*scene, "set"), {"r9c9": "x"}, "set 가 없는 것을"),
            ("table", (*scene, "rows_shown"), 1.5, "정수가 아님"),
            ("table", (*scene, "rows_shown"), 3, "0~2 여야"),
            ("timeline", ("figure", "bars", 1, "from"), 3, "겹침"),
            ("timeline", ("figure", "bars", 0, "to"), 0, "앞이 아님"),
            ("timeline", ("figure", "bars", 0, "label"), "", "label 가 비었거나"),
            ("timeline", ("figure", "bars", 0, "label"), "가나다라마바사아자차", "글자보다 짧음"),
            ("timeline", ("figure", "bars", 0, "label"), "새 값을 메모리에 있는 로그에 먼저 적고 답하기", "글자보다 짧음"),
            ("timeline", ("figure", "lanes"), ["CPU", "CPU"], "같은 이름"),
            ("timeline", ("figure", "bars", 0, "lane"), "GPU", "lane 가 없는 것을"),
            ("timeline", (*scene, "now"), 11, "0~10 여야"),
            ("code", ("figure", "lines", 0), "x" * 61, "60자를 넘음"),
            ("code", ("figure", "lines", 0), "a\nb", "줄바꿈"),
            ("code", ("figure", "name"), None, "name 이 글자가 아님"),
            ("code", (*scene, "mark"), [3], "없는 것을 가리킴"),
            ("code", (*scene, "mark"), [True], "없는 것을 가리킴"),
            ("code", (*scene, "side"), [{"label": "x"}], "value 가 없음"),
            ("code", (*scene, "side"), [{"label": "", "value": "2"}], "side label 가 비었거나"),
            ("code", (*scene, "side"), [{"label": "x", "value": 2}], "side value 이 글자가 아님"),
        ]
        for kind, path, value, text in rules:
            with self.subTest(kind=kind, path=path, text=text):
                bad = card(kind)
                here = bad
                for step in path[:-1]:
                    here = here[step]
                here[path[-1]] = value
                self.assert_found(text, topic(cards=[card(), card(), bad]))

    def test_topic_rules_bite(self):
        for change, text in (
            ({"area": "cloud"}, "area(B05)"),
            ({"code": "D01"}, "A01~C99 꼴"),
            ({"code": "B０５"}, "A01~C99 꼴"),
            ({"slug": "TCP_UDP"}, "slug 는"),
            ({"title": "`TCP`"}, "` 표시를 못 씀"),
            ({"summary": "가" * 61}, "60자를 넘음"),
            ({"sources": []}, "sources 가 0개(1개 이상이어야 함)"),
            ({"sources": [""]}, "sources 1번째 가 비었거나"),
            ({"words": [""]}, "words 1번째 가 비었거나"),
            ({"cards": [card()] * 2}, "3~5개여야 함"),
            ({"cards": [card()] * 6}, "3~5개여야 함"),
        ):
            with self.subTest(change=list(change), text=text):
                self.assert_found(text, topic() | change)

    def test_things_that_must_pass(self):
        """멀쩡한 글이 막히면 쓰는 쪽이 검사를 피해 이상하게 쓰게 된다."""
        emptied = card("boxes")
        emptied["figure"]["scenes"][1]["set"] = {"m1": ""}
        code = card("code")
        code["body"] = ["가" * 400 + " `**/node_modules` 는 적지 않습니다."]
        code["figure"]["scenes"][2]["side"] = []
        blank = card("table")
        blank["figure"]["scenes"][2]["set"] = {"r1c1": ""}
        self.assertEqual(schema.problems(topic(cards=[emptied, code, blank])), [])
        near = card("graph")
        near["figure"]["nodes"][1] |= {"x": 35, "y": 9}
        # 세로로 촘촘히 쌓은 점은 앱이 줄마다 벌려 그린다.
        near["figure"]["nodes"][0] |= {"x": 35, "y": 0}
        bars = card("timeline")
        # 막대 글자는 띄어쓰기에서 두 줄로 접힌다.
        bars["figure"]["bars"][0]["label"] = "디스크에서 페이지를 읽기"
        self.assertEqual(schema.problems(topic(cards=[near, bars, bars])), [])

    def test_arrow_must_not_cross_a_group(self):
        """화살표는 이웃한 묶음까지만. 칸이 하나뿐인 묶음끼리는 앱이 한 줄에 놓으므로 건너뛰어도 된다."""
        def arrow(groups: list[int], ends: list[str]) -> list[str]:
            data = card("boxes")
            data["figure"]["groups"] = [
                {"title": "묶음", "cells": [{"id": f"g{g}c{c}", "label": ""} for c in range(size)]}
                for g, size in enumerate(groups)
            ]
            data["figure"]["tiles"] = [{"id": "t", "label": "T", "at": "g0c0"}]
            data["figure"]["scenes"] = [
                {"caption": "하나"}, {"caption": "둘", "move": {"t": "g1c0"}}, {"caption": "셋", "arrows": [ends]},
            ]
            return schema.problems(topic(cards=[card(), card(), data]))

        self.assertEqual(arrow([2, 2, 2], ["g0c0", "g1c1"]), [])
        self.assertIn("사이에 있는 묶음 위를", arrow([2, 2, 2], ["g0c0", "g2c0"])[0])
        # 타일은 지금 놓인 칸(둘째 묶음)에서 잰다.
        self.assertEqual(arrow([2, 2, 2], ["t", "g2c0"]), [])
        self.assertIn("두 끝이 같은 자리", arrow([2, 2, 2], ["t", "g1c0"])[0])
        self.assertEqual(arrow([1, 1, 1], ["g0c0", "g2c0"]), [])
        self.assertEqual(arrow([1, 1, 1, 2], ["g0c0", "g3c0"]), [])
        self.assertIn("사이에 있는 묶음 위를", arrow([1, 2, 1], ["g0c0", "g2c0"])[0])

    def test_two_tiles_in_one_cell(self):
        """앞 장면까지 옮긴 결과로 본다. 장면 하나만 보면 안 보이는 실수다."""
        bad = card("boxes")
        bad["figure"]["scenes"][2] = {"caption": "겹칩니다.", "move": {"b": "m2"}}
        self.assert_found("타일이 2개 겹침", topic(cards=[card(), card(), bad]))

    def test_broken_shapes_do_not_crash(self):
        """초안을 만드는 쪽이 이상한 모양을 줘도 문제 목록으로 돌려준다."""
        for value in (None, [], "글", 3, {}, {"cards": "x"}):
            with self.subTest(value=value):
                self.assertTrue(schema.problems(value))
        good = topic(cards=[card(k) for k in FIGURES])
        for junk in (None, 5, 0, "x", [], {}, [None], [[]], {"x": None}):
            for path in self._paths(good):
                broken = copy.deepcopy(good)
                here = broken
                for step in path[:-1]:
                    here = here[step]
                here[path[-1]] = junk
                schema.problems(broken)

    def _paths(self, value, so_far=()):
        items = value.items() if isinstance(value, dict) else enumerate(value)
        for key, inner in items:
            yield (*so_far, key)
            if isinstance(inner, (dict, list)):
                yield from self._paths(inner, (*so_far, key))

    def test_huge_number_does_not_crash(self):
        for kind, path in (
            ("timeline", ("length",)), ("timeline", ("bars", 0, "to")), ("graph", ("nodes", 0, "x")),
        ):
            for value in (10**400, -(10**400)):
                with self.subTest(kind=kind, path=path):
                    bad = card(kind)
                    here = bad["figure"]
                    for step in path[:-1]:
                        here = here[step]
                    here[path[-1]] = value
                    self.assert_found("여야 함", topic(cards=[card(), card(), bad]))

    def test_bar_must_hold_its_label(self):
        """앱은 글자를 띄어쓰기에서 두 줄까지 접고, 그래도 안 들어가면 줄인다."""
        def fits(label: str, size: float) -> bool:
            data = card("timeline")
            data["figure"] |= {
                "lanes": ["CPU"], "length": 100,
                "bars": [{"id": "b", "lane": "CPU", "from": 0, "to": size, "label": label}],
                "scenes": [{"caption": "하나"}, {"caption": "둘"}, {"caption": "셋"}],
            }
            return schema.problems(topic(cards=[card(), card(), data])) == []

        for label, size in (
            ("쓰기", 11), ("P1", 8.1), ("SYN", 12), ("SYN ACK", 12), ("COMMIT", 22),
            ("가가가가가 가가가가가 가가가가가", 47), ("디스크에서 페이지를 읽기", 30),
        ):
            with self.subTest(label=label):
                self.assertTrue(fits(label, size))
                self.assertFalse(fits(label, size * 0.94))

    def test_order(self):
        codes = ["A01", "A02", "A03", "B01", "B02", "B03", "C01", "C02", "C03", "A04"]
        self.assertEqual([schema.order_of(c) for c in codes], list(range(1, 11)))
        # 번호가 A01~C99 로 꽉 차도 순서가 겹치거나 빠지지 않는다.
        everything = {schema.order_of(f"{s}{n:02}") for s in "ABC" for n in range(1, 100)}
        self.assertEqual(everything, set(range(1, 298)))


    def test_names_across_files(self):
        self.assertEqual(
            schema.check_files({"other": topic(), "tcp-vs-udp": topic()}),
            ["other: slug 가 파일 이름과 다름(tcp-vs-udp)", "번호 B05 가 2개 파일에 있음"],
        )
        self.assertTrue(schema.check_files({"x": topic() | {"code": ["B05"]}}))


class ContentTest(SimpleTestCase):
    def test_files(self):
        """저장소에 있는 글이 모두 검사를 통과한다. 번호와 파일 이름도 본다."""
        self.assertEqual(schema.check_files(schema.read_files()), [])


class WithFiles(TestCase):
    """content 폴더를 임시 폴더로 바꿔 놓고 명령을 돌린다."""

    def setUp(self):
        super().setUp()
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.folder = Path(folder.name)
        patch = mock.patch.object(schema, "CONTENT_DIR", self.folder)
        patch.start()
        self.addCleanup(patch.stop)

    def write(self, data: dict) -> None:
        path = self.folder / f"{data['slug']}.json"
        path.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")

    def load(self, *args, **options) -> str:
        out = StringIO()
        call_command("load_topics", *args, stdout=out, **options)
        return out.getvalue()


class LoadTopicsTest(WithFiles):
    def test_new_topic_waits_for_review(self):
        self.write(topic())
        self.load()
        saved = Topic.objects.get()
        self.assertFalse(saved.is_reviewed)
        self.assertEqual((saved.order, saved.card_count), (schema.order_of("B05"), 3))

    def test_publish_needs_codes(self):
        self.write(topic())
        with self.assertRaises(CommandError):
            self.load(publish=True)
        self.assertFalse(Topic.objects.exists())

    def test_publish_only_the_named_one(self):
        self.write(topic())
        self.write(topic("C05", "tree", title="트리"))
        self.load()
        self.load("B05", publish=True)
        self.assertEqual(list(Topic.objects.visible().values_list("slug", flat=True)), ["tcp-vs-udp"])

    def test_changed_text_goes_back_to_review(self):
        self.write(topic())
        self.load("B05", publish=True)
        self.load()
        self.assertTrue(Topic.objects.get().is_reviewed, "안 바뀐 글은 공개로 남는다")
        self.write(topic(title="TCP 와 UDP 의 차이"))
        self.load()
        saved = Topic.objects.get()
        self.assertEqual((saved.title, saved.is_reviewed), ("TCP 와 UDP 의 차이", False))

    def test_moving_in_the_order_stays_public(self):
        self.write(topic())
        self.load("B05", publish=True)
        self.write(topic("B07", area="web"))
        self.load()
        saved = Topic.objects.get()
        self.assertEqual((saved.order, saved.area, saved.is_reviewed), (schema.order_of("B07"), "web", True))

    def test_bad_file_stops_everything(self):
        self.write(topic())
        self.write(topic("C05", "tree", title=""))
        with self.assertRaisesMessage(CommandError, "tree: title"):
            self.load()
        self.assertFalse(Topic.objects.exists())

    def test_same_code_twice(self):
        self.write(topic())
        self.write(topic("B05", "other"))
        with self.assertRaisesMessage(CommandError, "번호 B05 가 2개 파일에 있음"):
            self.load()

    def test_unknown_code(self):
        self.write(topic())
        with self.assertRaisesMessage(CommandError, "B99"):
            self.load("B99")

    def test_dry_run_saves_nothing(self):
        self.write(topic())
        self.assertIn("새로 넣음", self.load(dry_run=True))
        self.assertFalse(Topic.objects.exists())

    def test_leftover_topic_is_reported(self):
        self.write(topic())
        self.load()
        (self.folder / "tcp-vs-udp.json").unlink()
        self.write(topic("C05", "tree"))
        self.assertIn("파일이 없는 주제가 DB 에 있음: tcp-vs-udp", self.load())

    def test_links_words(self):
        lower = Word.objects.create(term="get", meaning="얻다", is_reviewed=True)
        upper = Word.objects.create(term="GET", meaning="읽기 요청", is_reviewed=True)
        syn = Word.objects.create(term="Packet", meaning="조각", is_reviewed=True)
        extra = Word.objects.create(term="socket", meaning="소켓", is_reviewed=True)
        cards = [card(terms=("GET", "packet")), card(terms=("없는말",)), card()]
        self.write(topic(cards=cards, words=["socket"]))
        self.assertIn("단어장에 없는 말: 없는말", self.load())
        linked = set(Topic.objects.get().words.all())
        self.assertEqual(linked, {upper, syn, extra})
        self.assertNotIn(lower, linked)


class WithTopics(WithFiles, ContractCase):
    """공개 주제 둘과 검수 대기 하나가 있는 상태."""

    def setUp(self):
        super().setUp()
        self.word = Word.objects.create(term="packet", meaning="조각", is_reviewed=True)
        self.hidden = Word.objects.create(term="SYN", meaning="신호", is_reviewed=False)
        cards = [card(terms=("packet", "SYN", "없는말")), card("graph"), card("table")]
        self.write(topic("C05", "tree", title="트리"))
        self.write(topic(cards=cards))
        self.write(topic("A09", "virtual-memory", title="가상 메모리"))
        self.load()
        self.load("B05", "C05", publish=True)
        self.topic = Topic.objects.get(slug="tcp-vs-udp")


class TopicApiTest(WithTopics):
    def test_list_shows_public_topics_in_order(self):
        rows = self.call("get", URL).json()
        self.assertEqual([r["slug"] for r in rows], ["tcp-vs-udp", "tree"])
        self.assertEqual(rows[0]["area_label"], "네트워크")

    def test_list_is_one_query_without_cards(self):
        with self.assertNumQueries(1) as queries:
            self.call("get", URL)
        self.assertNotIn('"cards"', queries[0]["sql"])

    def test_detail_links_only_visible_words(self):
        with self.assertNumQueries(2):
            body = self.call("get", f"{URL}{self.topic.pk}/").json()
        self.assertEqual([c["figure"]["kind"] for c in body["cards"]], ["exchange", "graph", "table"])
        ids = {t["term"]: t["word_id"] for t in body["cards"][0]["terms"]}
        self.assertEqual(ids, {"packet": self.word.pk, "SYN": None, "없는말": None})

    def test_same_word_in_two_cases(self):
        """GET 과 get 이 한 주제에 같이 있으면 저마다 자기 단어로 간다."""
        upper = Word.objects.create(term="GET", meaning="읽기 요청", is_reviewed=True)
        lower = Word.objects.create(term="get", meaning="얻다", is_reviewed=True)
        cards = [card(terms=("GET", "get")), card(), card()]
        self.write(topic(cards=cards))
        self.load("B05", publish=True)
        body = self.call("get", f"{URL}{self.topic.pk}/").json()
        self.assertEqual([t["word_id"] for t in body["cards"][0]["terms"]], [upper.pk, lower.pk])

    def test_waiting_topic_is_not_found(self):
        waiting = Topic.objects.get(slug="virtual-memory")
        staff = get_user_model().objects.create_user("admin", password="x", is_staff=True)
        self.client.force_login(staff)
        self.assertEqual(self.client.get(f"{URL}{waiting.pk}/").status_code, 404)

    def test_dead_token_still_reads(self):
        res = self.client.get(URL, headers={"Authorization": "Token nope"})
        self.assertEqual(res.status_code, 200)
        self.assertFalse(LoginToken.objects.exists())

    def test_word_detail_links_only_visible_topics(self):
        Topic.objects.get(slug="virtual-memory").words.add(self.word)
        topics = self.call("get", f"/api/vocab/words/{self.word.pk}/").json()["topics"]
        self.assertEqual({t["title"] for t in topics}, {"TCP와 UDP", "트리"})

    def test_read_only(self):
        staff = get_user_model().objects.create_user("admin2", password="x", is_staff=True)
        self.client.force_login(staff)
        self.assertEqual(self.client.post(URL, {}).status_code, 405)
        self.assertEqual(self.client.delete(f"{URL}{self.topic.pk}/").status_code, 405)


BUCKET = {"endpoint": "https://t3.example.dev", "name": "box", "key_id": "id", "secret": "s"}


def empty_audio_cache(test: SimpleTestCase) -> Path:
    """소리를 두는 디스크 폴더를 시험마다 새 빈 폴더로 바꾼다. 다른 시험이 받아 둔 파일을 보지 않는다.

    디스크에 못 쓴 것과 버킷에 없는 열쇠를 기록했는지도 처음 상태로 돌린다. 앞 시험이 기록했으면 뒤
    시험에서 안 남는다.
    """
    folder = tempfile.TemporaryDirectory()
    test.addCleanup(folder.cleanup)
    for patch in (
        mock.patch.object(audio, "CACHE_DIR", Path(folder.name)),
        mock.patch.object(audio, "_disk_failed", False),
        mock.patch.object(audio, "_missing_logged", set()),
    ):
        patch.start()
        test.addCleanup(patch.stop)
    return Path(folder.name)


@override_settings(TOPIC_AUDIO_BUCKET=BUCKET)
class TopicAudioTest(WithTopics):
    """카드 소리. audio.json 을 흉내 내고 버킷은 부르지 않는다."""

    def setUp(self):
        super().setUp()
        self.index = {
            row.slug: [entry(one) for one in row.cards]
            for row in Topic.objects.filter(slug__in=["tcp-vs-udp", "virtual-memory"])
        }
        self.entries = self.index["tcp-vs-udp"]
        for patch in (
            mock.patch.object(audio, "index", return_value=self.index),
            mock.patch.object(audio, "_rest_until", 0.0),
        ):
            patch.start()
            self.addCleanup(patch.stop)
        self.cache = empty_audio_cache(self)

    def cards(self) -> list[dict]:
        return self.call("get", f"{URL}{self.topic.pk}/").json()["cards"]

    def url(self, number: int = 1) -> str:
        return f"/api/concepts/audio/tcp-vs-udp/{number}-{self.entries[number - 1]['digest']}.mp3"

    def test_detail_gives_url_and_scenes(self):
        self.assertEqual(
            self.cards()[0]["audio"], {"url": self.url(), "scenes": [0.0, 1.5, 3.0, 4.2]}
        )

    def test_changed_caption_drops_only_that_card(self):
        self.entries[1]["digest"] = "00000000"
        audios = [c["audio"] for c in self.cards()]
        self.assertIsNotNone(audios[0])
        self.assertIsNone(audios[1])

    def test_missing_cards_and_bucket_give_null(self):
        del self.entries[2:]
        self.assertIsNone(self.cards()[2]["audio"])
        for key in BUCKET:
            with self.subTest(key=key), self.settings(TOPIC_AUDIO_BUCKET={**BUCKET, key: ""}):
                self.assertEqual([c["audio"] for c in self.cards()], [None, None, None])

    def test_file_is_passed_through_and_kept(self):
        with mock.patch.object(audio.Bucket, "get", return_value=b"ID3data") as get:
            res = self.client.get(self.url(), HTTP_ACCEPT="audio/*")
            self.client.get(self.url())
        self.assertEqual(res.status_code, 200)
        self.assertEqual(res.content, b"ID3data")
        self.assertEqual(res["Content-Type"], "audio/mpeg")
        self.assertIn("immutable", res["Cache-Control"])
        key = f"topics/tcp-vs-udp/1-{self.entries[0]['digest']}.mp3"
        get.assert_called_once_with(key)
        kept = [p.name for p in (self.cache / key).parent.iterdir()]
        self.assertEqual(kept, [key.split("/")[-1]])
        self.assertEqual((self.cache / key).read_bytes(), b"ID3data")

    def test_file_on_disk_is_served_without_the_bucket(self):
        """디스크에 있는 소리는 버킷을 부르지 않고 준다. 작업자가 둘이라 다른 작업자가 둔 파일도 이렇게 읽는다."""
        key = self.cache / f"topics/tcp-vs-udp/1-{self.entries[0]['digest']}.mp3"
        key.parent.mkdir(parents=True)
        key.write_bytes(b"ID3disk")
        with mock.patch.object(audio.Bucket, "get") as get:
            res = self.client.get(self.url())
        self.assertEqual((res.status_code, res.content), (200, b"ID3disk"))
        get.assert_not_called()

    def test_disk_failure_still_serves_the_file(self):
        """디스크에 못 써도 이번 소리는 나간다. 다음 요청은 버킷에서 다시 받는다.

        기록은 작업자마다 처음 한 번만 남긴다. 요청마다 남기면 Sentry 무료 한도를 다 쓴다.
        """
        blocked = self.cache / "blocked"
        blocked.write_bytes(b"")
        with (
            mock.patch.object(audio, "CACHE_DIR", blocked),
            mock.patch.object(audio.Bucket, "get", return_value=b"ID3data") as get,
        ):
            with self.assertLogs("apps.concepts.audio", "ERROR"):
                res = self.client.get(self.url())
            with self.assertNoLogs("apps.concepts.audio", "ERROR"):
                self.client.get(self.url())
        self.assertEqual((res.status_code, res.content), (200, b"ID3data"))
        self.assertEqual(get.call_count, 2)
        self.assertEqual([p.name for p in self.cache.iterdir()], ["blocked"])

    def test_bucket_failure_rests_before_trying_again(self):
        """버킷이 실패하면 503 이고, 잠시 동안은 버킷을 다시 부르지 않는다."""
        with mock.patch.object(audio.Bucket, "get", side_effect=TimeoutError) as get:
            with self.assertLogs("apps.concepts.audio", "ERROR"):
                self.assertEqual(self.client.get(self.url()).status_code, 503)
            self.assertEqual(self.client.get(self.url(2)).status_code, 503)
        get.assert_called_once()

    def test_kept_files_are_served_while_resting(self):
        """버킷이 멈춰 쉬는 동안에도 이미 받아 둔 소리는 준다. 파일 하나가 없는 것은 쉬지 않는다."""
        with mock.patch.object(audio.Bucket, "get", return_value=b"ID3data"):
            self.client.get(self.url())
        missing = urllib.error.HTTPError("u", 404, "Not Found", {}, None)
        with mock.patch.object(audio.Bucket, "get", side_effect=missing) as get:
            with self.assertLogs("apps.concepts.audio", "ERROR"):
                self.assertEqual(self.client.get(self.url(2)).status_code, 503)
            with self.assertLogs("apps.concepts.audio", "ERROR"):
                self.assertEqual(self.client.get(self.url(3)).status_code, 503)
        self.assertEqual(get.call_count, 2)
        with mock.patch.object(audio.Bucket, "get", side_effect=http.client.IncompleteRead(b"")):
            with self.assertLogs("apps.concepts.audio", "ERROR"):
                self.assertEqual(self.client.get(self.url(2)).status_code, 503)
        self.assertEqual(self.client.get(self.url()).content, b"ID3data")

    def test_missing_file_is_logged_once_per_file(self):
        """버킷에 없는 파일은 누를 때마다 버킷을 다시 부르지만 기록은 파일마다 한 번이다."""
        missing = urllib.error.HTTPError("u", 404, "Not Found", {}, None)
        with mock.patch.object(audio.Bucket, "get", side_effect=missing) as get:
            with self.assertLogs("apps.concepts.audio", "ERROR"):
                self.assertEqual(self.client.get(self.url()).status_code, 503)
            with self.assertNoLogs("apps.concepts.audio", "ERROR"):
                self.assertEqual(self.client.get(self.url()).status_code, 503)
            with self.assertLogs("apps.concepts.audio", "ERROR"):
                self.assertEqual(self.client.get(self.url(2)).status_code, 503)
        self.assertEqual(get.call_count, 3)
        with mock.patch.object(audio.Bucket, "get", return_value=b"ID3back"):
            self.assertEqual(self.client.get(self.url()).content, b"ID3back")

    def test_other_files_are_not_found(self):
        digest = self.entries[0]["digest"]
        hidden = self.index["virtual-memory"][0]["digest"]
        urls = [
            "/api/concepts/audio/tcp-vs-udp/1-00000000.mp3",
            f"/api/concepts/audio/tcp-vs-udp/4-{digest}.mp3",
            f"/api/concepts/audio/tcp-vs-udp/2-{digest}.mp3",
            f"/api/concepts/audio/virtual-memory/1-{hidden}.mp3",
            f"/api/concepts/audio/nope/1-{digest}.mp3",
        ]
        with mock.patch.object(audio.Bucket, "get") as get:
            for url in urls:
                self.assertEqual(self.client.get(url).status_code, 404, url)
        get.assert_not_called()

    def test_caption_changed_after_audio_is_not_served(self):
        """색인은 그대로인데 글의 자막이 바뀌어 넣어졌으면 옛 소리를 주지 않는다."""
        cards = copy.deepcopy(self.topic.cards)
        cards[0]["figure"]["scenes"][0]["caption"] = "다른 자막"
        Topic.objects.filter(pk=self.topic.pk).update(cards=cards)
        with mock.patch.object(audio.Bucket, "get") as get:
            self.assertEqual(self.client.get(self.url()).status_code, 404)
        get.assert_not_called()


class BucketSignatureTest(SimpleTestCase):
    def test_matches_the_aws_example(self):
        """AWS 문서의 SigV4 예제(GET Object)와 같은 서명이 나온다. 지역만 예제에 맞춘다."""
        bucket = audio.Bucket(
            "https://s3.amazonaws.com",
            "examplebucket",
            # AWS 문서의 예제 열쇠. 비밀값처럼 생긴 글자를 한 줄에 두지 않으려고 나눠 적는다.
            "AKIAIOSFODNN7" + "EXAMPLE",
            "wJalrXUtnFEMI/K7MDENG/bPxRfiCY" + "EXAMPLEKEY",
        )
        bucket.region = "us-east-1"
        fixed = datetime(2013, 5, 24, tzinfo=UTC)
        with mock.patch.object(audio, "datetime", wraps=datetime) as clock:
            clock.now.return_value = fixed
            request = bucket._request("GET", "test.txt", extra={"range": "bytes=0-9"})
        self.assertEqual(request.full_url, "https://examplebucket.s3.amazonaws.com/test.txt")
        self.assertEqual(
            request.get_header("Authorization"),
            "AWS4-HMAC-SHA256 Credential=AKIAIOSFODNN7" "EXAMPLE/20130524/us-east-1/s3/aws4_request, "
            "SignedHeaders=host;range;x-amz-content-sha256;x-amz-date, "
            "Signature=f0e8bdb87c964420e857bd35b5d6ed310bd44f0170aba48dd91039c6036bdb41",
        )
        self.assertIsNone(request.data)


def entry(card: dict) -> dict:
    voice = audio.MALE
    return {"voice": voice, "digest": audio.digest(voice, card), "scenes": [0.0, 1.5, 3.0, 4.2]}


class TopicAudioCommandTest(WithFiles):
    """topic_audio 는 지문이 바뀐 카드만 다시 만들어 올린다. Azure 와 ffmpeg 는 흉내 낸다."""

    def setUp(self):
        super().setUp()
        work = tempfile.TemporaryDirectory()
        self.addCleanup(work.cleanup)
        self.work = Path(work.name)
        (self.work / "key.env").write_text("AZURE_SPEECH_KEY=k\nAZURE_SPEECH_REGION=koreacentral\n")
        command = "apps.concepts.management.commands.topic_audio"
        for patch in (
            mock.patch.object(audio, "INDEX_PATH", self.work / "audio.json"),
            mock.patch(f"{command}.shutil.which", return_value="ffmpeg"),
            mock.patch(f"{command}.Command._speak", return_value=b"\1\0" * 24000),
            mock.patch(f"{command}.Command._encode", return_value=b"mp3"),
        ):
            patch.start()
            self.addCleanup(patch.stop)
        audio.index.cache_clear()
        self.addCleanup(audio.index.cache_clear)

    def run_command(self) -> mock.Mock:
        keys = json.dumps(
            {"endpoint": "https://t3.x", "bucketName": "b", "accessKeyId": "i", "secretAccessKey": "s"}
        )
        with mock.patch("sys.stdin", StringIO(keys)), mock.patch.object(audio.Bucket, "put") as put:
            call_command(
                "topic_audio",
                "B05",
                azure_env=str(self.work / "key.env"),
                work=str(self.work),
                stdout=StringIO(),
            )
        audio.index.cache_clear()
        return put

    def test_only_changed_cards_are_made_again(self):
        self.write(topic())
        self.assertEqual(self.run_command().call_count, 3)
        first = audio.index()["tcp-vs-udp"]
        # B05 는 홀수라 남자 목소리다. 장면 셋, 장면마다 1초와 앞뒤 0.35초.
        self.assertEqual(first[0]["voice"], audio.MALE)
        self.assertEqual(first[0]["scenes"], [0.0, 1.7, 3.4, 5.1])

        changed = topic()
        changed["cards"][1]["figure"]["scenes"][0]["caption"] = "B 가 있습니다."
        self.write(changed)
        put = self.run_command()
        put.assert_called_once()
        self.assertTrue(put.call_args.args[0].startswith("topics/tcp-vs-udp/2-"))
        second = audio.index()["tcp-vs-udp"]
        self.assertEqual([second[0], second[2]], [first[0], first[2]])
        self.assertNotEqual(second[1]["digest"], first[1]["digest"])

    def test_speak_is_read_instead_of_the_caption(self):
        """장면에 speak 가 있으면 자막 대신 그것을 읽고, 지문도 그 말로 만든다."""
        plain = topic()
        spoken = topic()
        spoken["cards"][0]["figure"]["scenes"][0]["speak"] = "시퀀스 번호 백을 보냅니다."
        self.assertEqual(schema.check_files({"tcp-vs-udp": spoken}), [])
        voice = audio.MALE
        self.assertNotEqual(audio.digest(voice, spoken["cards"][0]), audio.digest(voice, plain["cards"][0]))
        self.assertEqual(audio.digest(voice, spoken["cards"][1]), audio.digest(voice, plain["cards"][1]))
        # speak 를 그대로 두고 자막만 고쳐도 지문이 바뀐다. 화면과 다른 말이 나가지 않는다.
        recaptioned = topic()
        recaptioned["cards"][0]["figure"]["scenes"][0] |= {
            "caption": "번호 101 을 보냅니다.",
            "speak": "시퀀스 번호 백을 보냅니다.",
        }
        self.assertNotEqual(audio.digest(voice, recaptioned["cards"][0]), audio.digest(voice, spoken["cards"][0]))

        self.write(spoken)
        command = "apps.concepts.management.commands.topic_audio"
        with mock.patch(f"{command}.Command._speak", return_value=b"\1\0" * 24000) as speak:
            self.run_command()
        said = [call.args[1] for call in speak.call_args_list]
        self.assertIn("시퀀스 번호 백을 보냅니다.", said)
        self.assertNotIn(plain["cards"][0]["figure"]["scenes"][0]["caption"], said)

    def test_voice_follows_the_number(self):
        self.assertEqual([audio.voice_for(c) for c in ("A01", "A02", "C99")], [audio.MALE, audio.FEMALE, audio.MALE])
