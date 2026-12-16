"""설명의 "~봅니다" 말투를 막는 규칙. 지침에 실제로 들어가는지, 단계마다 걸리는지 확인한다."""

from __future__ import annotations

import json
import re
import tempfile
from io import StringIO
from pathlib import Path
from unittest import mock

from django.core.management import call_command
from django.test import SimpleTestCase, TestCase

from apps.ai_pipeline import bulk
from apps.ai_pipeline.prompts import bulk as prompts
from apps.vocab.models import Word

from .tests_bulk import PHRASE, WORD

LOOK = "코드 리뷰에서 자주 봅니다."
FINE = "코드 리뷰에 자주 나옵니다."
REVIEWS = ("review_meaning", "review_reading", "recheck")


class PromptTest(SimpleTestCase):
    def systems(self, kind: str) -> list[str]:
        return [prompts.enrich_system(kind), *(prompts.review_system(s, kind) for s in REVIEWS)]

    def test_rule_reaches_every_prompt_that_has_a_description(self):
        for kind, count in (("word", 1), ("sentence", 1), ("phrase", 0)):
            for system in self.systems(kind):
                with self.subTest(kind=kind, head=system[:40]):
                    self.assertEqual(system.count(prompts._NO_LOOK), count)

    def test_no_unfilled_placeholder(self):
        """f-string 으로 바뀐 규칙에 {이름} 이 글자 그대로 남으면 모델에 그대로 나간다."""
        for kind in ("word", "sentence", "phrase"):
            for system in self.systems(kind):
                self.assertIsNone(re.search(r"\{\w+\}|\{\{|\}\}", system))


class StageTest(TestCase):
    def setUp(self):
        self.ws = bulk.Workspace(Path(tempfile.mkdtemp()))

    def review(self, stage: str, item: dict, verdict: str = "ok", fixes: list | None = None) -> dict:
        payload = {"reviews": [{"key": item["key"], "verdict": verdict, "note": "", "fixes": fixes or []}]}
        return bulk.apply_review(self.ws, "word", stage, {item["key"]: item}, payload)

    def test_enrich_drops_only_the_bad_item(self):
        good, bad = dict(WORD, description=FINE), dict(WORD, key="w2", term="squash", description=LOOK)
        base = {i["key"]: i for i in (good, bad)}
        self.assertEqual(bulk.apply_enrich(self.ws, "word", base, {"items": [good, bad]}), (1, 1))
        self.assertIn("말투", self.ws.dropped("word")[0]["reason"])
        with mock.patch.object(bulk, "_LOOK_ENDING", re.compile(r"(?!)")):
            self.assertEqual(bulk.validate("word", bad), [], "다른 이유로 걸린 것이면 이 테스트는 규칙을 못 지킨다")

    def test_review_can_cure_but_not_introduce(self):
        """규칙 전에 채운 항목은 검수가 고치면 살고, 검수가 새로 넣으면 버려진다."""
        cure = [{"field": "description", "value": FINE}]
        spoil = [{"field": "description", "value": LOOK}]
        self.assertEqual(self.review("review_meaning", dict(WORD, description=LOOK), "fix", cure)["fix"], 1)
        self.assertEqual(self.review("review_meaning", dict(WORD, key="w2"), "fix", spoil)["drop"], 1)
        self.assertEqual(self.review("review_reading", dict(WORD, key="w3", description=LOOK))["drop"], 1)
        self.assertEqual(self.review("recheck", dict(WORD, key="w4", description=LOOK))["drop"], 1)

    def test_load_skips_bad_line_and_keeps_the_rest_unreviewed(self):
        path = self.ws.root / "final.jsonl"
        rows = [dict(WORD, description=LOOK), dict(WORD, key="w2", term="squash", description=FINE)]
        path.write_text("\n".join(json.dumps({**r, bulk.FINAL_MARK: True}) for r in rows), encoding="utf-8")
        err = StringIO()
        call_command("load_bulk_content", "word", str(path), stdout=StringIO(), stderr=err)
        self.assertEqual(list(Word.objects.values_list("term", "is_reviewed")), [("squash", False)])
        self.assertIn("말투", err.getvalue())

    def test_missing_description_does_not_crash(self):
        for extra in ({}, {"description": None}, {"description": ""}):
            self.assertEqual(bulk.validate("phrase", {**PHRASE, **extra}), [])


class SeedTest(TestCase):
    """시드 글에 이 말투가 다시 들어오지 않고, 두 번 돌려도 행이 그대로다."""

    def test_seed_twice_and_no_look_ending(self):
        from apps.vocab.models import Sentence

        fields = ("pk", "meaning", "description", "example_translation", "is_reviewed")
        s_fields = ("pk", "translation", "context", "description", "is_reviewed")
        snaps = []
        for args in ([], [], ["--reset"]):
            for name in ("seed_words", "seed_sentences"):
                call_command(name, *args, stdout=StringIO(), stderr=StringIO())
            snaps.append((
                list(Word.objects.order_by("pk").values_list(*fields)),
                list(Sentence.objects.order_by("pk").values_list(*s_fields)),
            ))
        self.assertTrue(snaps[0][0] and snaps[0][1])
        self.assertEqual(snaps[0], snaps[1])
        self.assertEqual(snaps[0], snaps[2])

        for name in ("seed_words_more", "seed_words_launch", "seed_exam_words", "seed_sentences_more"):
            call_command(name, stdout=StringIO(), stderr=StringIO())
        texts = [t for row in Word.objects.values_list("description", "example_translation") for t in row]
        texts += [t for row in Sentence.objects.values_list("description", "translation") for t in row]
        self.assertEqual([t for t in texts if bulk._LOOK_ENDING.search(t)], [])
