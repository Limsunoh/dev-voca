"""개념 글 초안 명령의 시험. 실제 API 는 부르지 않는다(tests_bulk.py 의 가짜 batch)."""

from __future__ import annotations

import json
import re
import tempfile
from io import StringIO
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

import anthropic
import httpx
from django.core.management import call_command
from django.core.management.base import CommandError
from django.test import SimpleTestCase

from apps.ai_pipeline import topics
from apps.ai_pipeline.management.commands.draft_topics import FIRST_RUN_MAX, Command
from apps.ai_pipeline.prompts import topic as prompts
from apps.concepts import schema
from apps.concepts.models import Topic
from apps.concepts.tests import topic as good_topic

from .tests_bulk import FakeBatches, _message

ISSUE = {"where": "카드 1 본문 1문단", "kind": "fact", "problem": "틀림", "fix": "이렇게"}


class TopicListTest(SimpleTestCase):
    def test_list_is_whole(self):
        codes = [f"{s}{n:02}" for s in "ABC" for n in range(1, 37)]
        self.assertEqual(list(prompts.TOPICS), codes)
        self.assertEqual(len({t["slug"] for t in prompts.TOPICS.values()}), 108)
        for code, topic in prompts.TOPICS.items():
            with self.subTest(code=code):
                self.assertIn(Topic.Area(topic["area"]), schema.AREAS[code[0]])
                self.assertIn(topic["figure"], schema.KINDS)
                self.assertTrue(schema.CARDS[0] <= int(topic["cards"]) <= schema.CARDS[1])
                self.assertLessEqual(len(topic["title"]), schema.LIMITS["title"])
                # 제목은 화면에 나온다. "JOIN 을" 처럼 조사가 떨어지면 안 된다.
                self.assertNotRegex(topic["title"], r"[A-Za-z0-9] (은|는|이|가|을|를|와|과)( |$)")

    def test_list_matches_files(self):
        """목록과 이미 쓴 글이 어긋나면 이미 있는 주제를 또 만들어 돈을 쓴다."""
        for slug, topic in schema.read_files().items():
            with self.subTest(slug=slug):
                listed = prompts.TOPICS[topic["code"]]
                for name in ("slug", "area", "title"):
                    self.assertEqual(listed[name], topic[name])

    def test_prompt_has_the_rules_and_examples(self):
        system = prompts.draft_system()
        self.assertIn(schema.__doc__, system)
        for slug in prompts.EXAMPLES:
            self.assertIn(f'"slug": "{slug}"', system)
        # 본보기 셋에 그림 여섯 종류가 다 있어야 모델이 안 나온 종류를 지어내지 않는다.
        kinds = {
            card["figure"]["kind"]
            for slug in prompts.EXAMPLES
            for card in schema.read_files()[slug]["cards"]
        }
        self.assertEqual(kinds, set(schema.KINDS))


class DraftTopicsTest(SimpleTestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.dir = Path(tmp.name)
        self.ws = topics.TopicWorkspace(self.dir)
        self.batches = FakeBatches(self.answer)
        self.answers: dict[str, SimpleNamespace] = {}
        client = SimpleNamespace(messages=SimpleNamespace(batches=self.batches))
        patch = mock.patch.object(Command, "get_client", return_value=client)
        patch.start()
        self.addCleanup(patch.stop)
        # content/ 에 글이 들어온 주제는 보낼 것에서 빠진다. 어느 주제가 병합됐느냐에 따라 시험이
        # 갈리지 않게, content/ 에는 초안의 예시 셋만 있는 것으로 둔다.
        files = schema.read_files()
        examples = {slug: files[slug] for slug in prompts.EXAMPLES}
        only_examples = mock.patch.object(schema, "read_files", return_value=examples)
        only_examples.start()
        self.addCleanup(only_examples.stop)

    def answer(self, custom_id, params):
        _, stage, code = custom_id.split("-")
        if custom_id in self.answers:
            return self.answers[custom_id]
        if stage == "check":
            return _message({"issues": [ISSUE]})
        return _message(good_topic(code, prompts.TOPICS[code]["slug"]))

    def run_command(self, *args) -> str:
        out = StringIO()
        call_command("draft_topics", *args, "--dir", str(self.dir), stdout=out, stderr=out)
        return out.getvalue()

    def sent(self, at: int = -1) -> list[str]:
        return [r["custom_id"] for r in self.batches.created[at]]

    def test_draft_check_and_rewrite(self):
        self.run_command("submit", "--stage", "draft", "--codes", "A05", "B07")
        self.run_command("collect")
        draft = self.ws.draft("A05")
        # 번호·이름·제목은 모델이 무엇을 적었든 목록의 것이다.
        self.assertEqual((draft["slug"], draft["title"]), ("process-vs-thread", "프로세스와 스레드"))
        self.assertIsNone(self.ws.issues("A05"))

        self.run_command("submit", "--stage", "check")
        self.assertEqual(self.sent(), ["topic-check-A05", "topic-check-B07"])
        self.run_command("collect")
        self.assertEqual(self.ws.issues("A05"), [ISSUE])
        self.assertIn("지적 1건", self.run_command("status"))

        self.run_command("submit", "--stage", "draft", "--codes", "A05")
        user = self.batches.created[-1][0]["params"]["messages"][0]["content"]
        self.assertIn("카드 1 본문 1문단: 틀림 -> 이렇게", user)
        self.assertIn('"slug": "process-vs-thread"', user)
        self.run_command("collect")
        # 새로 쓴 글은 다시 확인받는다.
        self.assertIsNone(self.ws.issues("A05"))
        self.assertEqual(topics.waiting_codes(self.ws, "check"), ["A05"])

    def test_old_draft_is_not_checked_while_rewriting(self):
        """옛 글의 지적이 새 글에 붙으면 새 글은 확인받은 것으로 보인다. 어느 쪽을 먼저 보내든 막는다."""
        self.run_command("submit", "--stage", "draft", "--codes", "A05")
        self.run_command("collect")
        self.run_command("submit", "--stage", "draft", "--codes", "A05")
        self.assertIn("보낼 것이 없습니다", self.run_command("submit", "--stage", "check"))
        self.run_command("collect")
        self.run_command("submit", "--stage", "check")
        with self.assertRaisesRegex(CommandError, "기다리는 중"):
            self.run_command("submit", "--stage", "draft", "--codes", "A05")

    def test_moved_draft_is_not_made_again(self):
        """확인까지 받은 초안을 다른 worktree 로 옮겨도 또 만들지 않는다."""
        self.run_command("submit", "--stage", "draft", "--codes", "A05")
        self.run_command("collect")
        self.run_command("submit", "--stage", "check")
        self.run_command("collect")
        self.ws.draft_path("A05").unlink()
        self.assertNotIn("A05", topics.waiting_codes(self.ws, "draft"))

    def test_broken_draft_is_named(self):
        self.run_command("submit", "--stage", "draft", "--codes", "A05")
        self.run_command("collect")
        self.ws.draft_path("A05").write_text("{,}", encoding="utf-8")
        with self.assertRaisesRegex(RuntimeError, "process-vs-thread.json"):
            self.run_command("status")

    def test_lost_reply_is_not_sent_twice(self):
        """응답만 끊긴 묶음을 다시 보내면 앞의 것은 값만 나가고 어디에도 안 잡힌다."""
        tries = mock.Mock(side_effect=anthropic.APIConnectionError(request=mock.Mock()))
        with mock.patch.object(self.batches, "create", tries):
            with self.assertRaisesRegex(CommandError, "보냈는지 알 수 없습니다"):
                self.run_command("submit", "--stage", "draft", "--codes", "A05")
        self.assertEqual(tries.call_count, 1)
        Command.get_client.assert_called_once_with(max_retries=0)
        self.assertEqual(self.ws.batches(), [])

    def test_busy_server_is_not_a_lost_reply(self):
        """429 와 529 는 서버가 안 받은 것이다. Console 을 뒤지지 않고 그냥 다시 보내면 된다."""
        for status, text in ((429, "받지 않았습니다"), (529, "받지 않았습니다"), (503, "보냈는지 알 수 없습니다")):
            response = httpx.Response(status, request=httpx.Request("POST", "https://test"))
            error = anthropic.APIStatusError("x", response=response, body=None)
            with self.subTest(status=status), mock.patch.object(self.batches, "create", side_effect=error):
                with self.assertRaisesRegex(CommandError, text):
                    self.run_command("submit", "--stage", "draft", "--codes", "A05")

    def test_what_gets_sent(self):
        """이미 쓴 글, 초안이 있는 것, 기다리는 것은 빼고 첫 묶음은 작게 보낸다."""
        self.run_command("submit", "--stage", "draft")
        first = self.sent()
        self.assertEqual(len(first), FIRST_RUN_MAX)
        self.assertEqual(len(set(first)), FIRST_RUN_MAX)
        self.run_command("submit", "--stage", "draft", "--max-requests", "2")
        self.assertFalse(set(first) & set(self.sent()))
        self.run_command("collect")
        self.run_command("submit", "--stage", "draft")
        everything = [c for batch in self.batches.created for r in batch for c in [r["custom_id"]]]
        self.assertEqual(len(everything), len(set(everything)))
        written = {f"topic-draft-{t['code']}" for t in schema.read_files().values()}
        self.assertEqual(
            set(everything), {f"topic-draft-{code}" for code in prompts.TOPICS} - written
        )
        self.run_command("collect")
        self.assertIn("보낼 것이 없습니다", self.run_command("submit", "--stage", "draft"))

    def test_request_shape(self):
        self.run_command("submit", "--stage", "draft", "--codes", "A05")
        draft = self.batches.created[-1][0]["params"]
        self.assertEqual(draft["model"], "claude-opus-5-5")
        self.assertNotIn("format", draft["output_config"])
        self.run_command("collect")
        self.run_command("submit", "--stage", "check")
        check = self.batches.created[-1][0]["params"]
        self.assertEqual(check["model"], "claude-sonnet-5-5")
        self.assertEqual(check["output_config"]["format"]["schema"], prompts.CHECK_SCHEMA)
        self.assertEqual(json.loads(check["messages"][0]["content"]), self.ws.draft("A05"))

    def test_draft_may_come_wrapped(self):
        wrapped = _message({})
        body = json.dumps(good_topic("A05", "x"), ensure_ascii=False)
        wrapped.content[0].text = f"초안입니다.\n```json\n{body}\n```"
        self.answers["topic-draft-A05"] = wrapped
        self.run_command("submit", "--stage", "draft", "--codes", "A05")
        self.assertIn("A05: 초안을 받음, 기계 검사 0건", self.run_command("collect"))

    def test_unusable_answer_costs_but_leaves_no_draft(self):
        self.answers["topic-draft-A05"] = _message({}, stop_reason="max_tokens")
        broken = _message({})
        broken.content[0].text = "죄송하지만 쓸 수 없습니다."
        self.answers["topic-draft-A06"] = broken
        self.run_command("submit", "--stage", "draft", "--codes", "A05", "A06")
        said = self.run_command("collect")
        self.assertIn("A05: max_tokens", said)
        self.assertIn("A06: JSON 이 아님", said)
        self.assertGreater(self.ws.spent(), 0)
        # 쓸 수 있는 답이 아직 없으니 평균도 모른다. 싼 거부 하나로 평균을 잡으면 상한이 샌다.
        self.assertIsNone(self.ws.avg_item_cost("topic", "draft"))
        self.assertEqual(self.ws.inflight_estimate(), 0)
        waiting = topics.waiting_codes(self.ws, "draft")
        self.assertTrue({"A05", "A06"} <= set(waiting))

    def test_failed_rewrite_keeps_the_old_draft(self):
        """다시 쓰기가 잘리면 먼저 쓴 글과 지적이 그대로 남아야 다음에 또 고칠 수 있다."""
        for stage in ("draft", "check"):
            self.run_command("submit", "--stage", stage, "--codes", "A05")
            self.run_command("collect")
        before = self.ws.draft("A05")
        self.answers["topic-draft-A05"] = _message({}, stop_reason="max_tokens")
        self.run_command("submit", "--stage", "draft", "--codes", "A05")
        self.run_command("collect")
        self.assertEqual(self.ws.draft("A05"), before)
        self.assertEqual(self.ws.issues("A05"), [ISSUE])

    def test_answer_that_is_not_a_topic_keeps_the_old_draft(self):
        """고친 카드 한 장만 오거나 파일에 못 쓰는 답이 와도 그 주제만 실패로 두고 나머지를 받는다."""
        for stage in ("draft", "check"):
            self.run_command("submit", "--stage", stage, "--codes", "A05")
            self.run_command("collect")
        before, average = self.ws.draft("A05"), self.ws.avg_item_cost("topic", "draft")
        half = json.dumps(before | {"summary": "@"}).replace("@", "\\ud83d")
        for text in (
            "{}", '{"error": "cannot"}', json.dumps({"cards": before["cards"][:1]}), '{"cards": "x"}',
            half, '{"cards": [' + "9" * 5000 + "]}", '{"cards": ' + "[" * 200_000 + "}",
        ):
            with self.subTest(text=text[:30]):
                self.answers["topic-draft-A05"] = _message({})
                self.answers["topic-draft-A05"].content[0].text = text
                self.run_command("submit", "--stage", "draft", "--codes", "A05", "A06")
                said = self.run_command("collect")
                self.assertIn("A06: 초안을 받음", said)
                self.assertEqual(self.ws.draft("A05"), before)
                self.assertEqual(self.ws.issues("A05"), [ISSUE])
                self.assertGreater(self.ws.avg_item_cost("topic", "draft"), average)

    def test_unusable_answers_raise_the_average(self):
        """셋 중 하나만 쓸 수 있으면 하나에 세 배가 든 셈이다. 상한도 그 값으로 잰다."""
        for code, reason in (("A06", "refusal"), ("A07", "max_tokens")):
            self.answers[f"topic-draft-{code}"] = _message({}, stop_reason=reason)
        self.run_command("submit", "--stage", "draft", "--codes", "A05", "A06", "A07")
        self.run_command("collect")
        spent = self.ws.spent()
        self.assertAlmostEqual(self.ws.avg_item_cost("topic", "draft"), spent)
        args = ("submit", "--stage", "draft", "--codes", "A08", "A10", "--budget")
        with self.assertRaisesRegex(CommandError, "비용 상한"):
            self.run_command(*args, str(spent * 3 - 1e-6))
        self.run_command(*args, str(spent * 3 + 1e-6))

    def test_cut_results_are_read_again(self):
        """결과를 읽다 끊기면 묶음을 닫지 않는다. 닫으면 값을 치른 나머지 초안을 잃는다."""
        self.run_command("submit", "--stage", "draft", "--codes", "A05", "A06", "A07")
        whole = list(self.batches.results("b1"))
        whole[0].result = SimpleNamespace(type="errored")

        def cut(_batch_id):
            yield from whole[:2]
            raise httpx.ReadError("끊김")

        with mock.patch.object(self.batches, "results", cut):
            self.assertIn("다음에 다시", self.run_command("collect"))
        self.assertEqual(topics.inflight(self.ws), {"A05", "A06", "A07"})
        with mock.patch.object(self.batches, "results", return_value=whole):
            self.run_command("collect")
        self.assertIsNotNone(self.ws.draft("A07"))
        # 서버가 실패로 돌려준 것은 초안이 없으니 다음에 다시 보낸다.
        self.assertIsNone(self.ws.draft("A05"))
        self.assertIn("A05", topics.waiting_codes(self.ws, "draft"))

    def test_bad_draft_is_kept_with_its_problems(self):
        bad = good_topic("A05", "x")
        bad["cards"][0]["checks"] = ["하나"]
        self.answers["topic-draft-A05"] = _message(bad)
        self.run_command("submit", "--stage", "draft", "--codes", "A05")
        self.assertIn("기계 검사 1건", self.run_command("collect"))
        self.run_command("submit", "--stage", "draft", "--codes", "A05")
        user = self.batches.created[-1][0]["params"]["messages"][0]["content"]
        must, maybe = user.split("따져 볼 것")
        self.assertIn("- 카드 1 checks 가 1개(3~3개여야 함)", must)
        self.assertIn("- 없음", maybe)

    def test_budget_counts_spent_waiting_and_new(self):
        """평균을 모를 때는 하나에 0.76달러(입력 6만, 출력 6만 4천 토큰)로 센다."""
        with self.assertRaisesRegex(CommandError, "비용 상한 1.00달러"):
            self.run_command("submit", "--stage", "draft", "--codes", "A05", "A06", "--budget", "1")
        self.assertEqual(self.batches.created, [])
        self.run_command("submit", "--stage", "draft", "--codes", "A05", "--budget", "1")
        with self.assertRaisesRegex(CommandError, "기다리는 batch 0.76"):
            self.run_command("submit", "--stage", "draft", "--codes", "A06", "--budget", "1")
        self.run_command("collect")
        # 이제 평균(0.007달러)을 안다.
        self.run_command("submit", "--stage", "draft", "--codes", "A06", "--budget", "1")
        self.ws.add_usage("topic", "draft", "claude-opus-5-5", {"output_tokens": 100_000}, items=0)
        with self.assertRaisesRegex(CommandError, re.escape("쓴 돈 1.01")):
            self.run_command("submit", "--stage", "draft", "--codes", "A07", "--budget", "1")

    def test_refuses(self):
        for args, text in (
            (["submit"], "--stage 가 필요"),
            (["submit", "--stage", "draft", "--codes", "Z99"], "없는 번호"),
            (["submit", "--stage", "check", "--codes", "A05"], "초안이 없습니다"),
            (["status", "--budget", "nan"], "--budget"),
            (["submit", "--stage", "draft", "--max-requests", "0"], "--max-requests"),
            (["submit", "--stage", "draft", "--max-requests", "-1"], "--max-requests"),
        ):
            with self.subTest(args=args), self.assertRaisesRegex(CommandError, text):
                self.run_command(*args)
        self.run_command("submit", "--stage", "draft", "--codes", "A05")
        with self.assertRaisesRegex(CommandError, "기다리는 중"):
            self.run_command("submit", "--stage", "draft", "--codes", "A05")
        with self.assertRaisesRegex(CommandError, "작업 폴더"):
            call_command("draft_topics", "status", "--dir", "")
