"""개념 글의 초안을 Message Batches 로 뽑고, 다른 모델로 한 번 확인한다.

    python manage.py draft_topics status  --dir D:/backend/devvoca-content-topics
    python manage.py draft_topics submit  --stage draft --max-requests 6
    python manage.py draft_topics collect --wait
    python manage.py draft_topics submit  --stage check
    python manage.py draft_topics submit  --stage draft --codes A05 B07   지적을 붙여 다시 쓴다

결과는 작업 폴더(저장소 밖)에 쌓인다. 사람이 읽고 고쳐 apps/concepts/content/ 로 복사해야 앱에
들어갈 수 있다. 작업 폴더의 것을 지우면 submit 이 그 주제를 안 만든 것으로 보고 다시 보낸다.

비용 상한(--budget, 기본 80달러)을 넘을 것 같으면 보내지 않는다. 세는 법은 bulk_content 와 같다.
평균 비용을 모르는 단계는 한 번에 FIRST_RUN_MAX 개까지만 보낸다.
"""

from __future__ import annotations

import math
import os
from pathlib import Path

from django.core.management.base import CommandError, CommandParser

from apps.ai_pipeline import bulk, topics
from apps.ai_pipeline.prompts import topic as prompts
from apps.concepts import schema

from .bulk_content import _USAGE_FIELDS, at_least_one
from .bulk_content import Command as BulkCommand

FIRST_RUN_MAX = 6


class Command(BulkCommand):
    """보내기(_send)와 받기(do_collect)는 bulk_content 의 것을 그대로 쓴다."""

    help = "개념 글의 초안을 만들고 확인합니다(작업 폴더에 저장)."

    def add_arguments(self, parser: CommandParser) -> None:
        parser.add_argument("action", choices=["status", "submit", "collect"])
        parser.add_argument("--stage", choices=list(prompts.STAGES))
        parser.add_argument("--codes", nargs="+", default=[], help="이 주제만 보낸다(A05 B07)")
        parser.add_argument("--dir", default=os.getenv("TOPIC_DRAFT_DIR", ""))
        parser.add_argument("--budget", type=float, default=80.0)
        parser.add_argument("--max-requests", type=at_least_one, default=None)
        parser.add_argument("--wait", action="store_true", help="collect: 끝날 때까지 기다린다")

    def handle(self, *args, **options) -> None:
        if not options["dir"]:
            raise CommandError("작업 폴더가 필요합니다. --dir 또는 TOPIC_DRAFT_DIR 을 주세요.")
        if not (math.isfinite(options["budget"]) and options["budget"] > 0):
            raise CommandError("--budget 은 0 보다 큰 수여야 합니다.")
        self.ws = topics.TopicWorkspace(Path(options["dir"]))
        getattr(self, f"do_{options['action']}")(options)

    def do_submit(self, options) -> None:
        stage = options["stage"]
        if not stage:
            raise CommandError("--stage 가 필요합니다.")
        ready = self._chosen(stage, options["codes"]) or topics.waiting_codes(self.ws, stage)
        limit = options["max_requests"] or len(ready)
        if self.ws.avg_item_cost(topics.KIND, stage) is None:
            limit = min(limit, FIRST_RUN_MAX)
        codes = ready[:limit]
        if not codes:
            self.stdout.write("보낼 것이 없습니다.")
            return
        requests = topics.build(self.ws, stage, codes)
        batch_id, estimate = self._send(
            topics.KIND, stage, requests, [1] * len(codes), options["budget"]
        )
        self.stdout.write(
            f"보냄: {stage} {len(codes)}개({' '.join(codes)}), 예상 {estimate:.2f}달러, "
            f"안 보내고 남은 것 {len(ready) - len(codes)}개. batch {batch_id}"
        )

    def _chosen(self, stage: str, codes: list[str]) -> list[str]:
        """--codes 로 고른 주제. 초안이 있어도 다시 보낸다."""
        codes = list(dict.fromkeys(codes))
        waiting = topics.inflight(self.ws)
        for code in codes:
            if code not in prompts.TOPICS:
                raise CommandError(f"없는 번호입니다: {code}")
            if code in waiting:
                raise CommandError(f"{code} 는 이미 보내고 기다리는 중입니다.")
            if stage == "check" and self.ws.draft(code) is None:
                raise CommandError(f"{code} 는 초안이 없습니다.")
        return codes

    def _collect_one(self, client, record: dict) -> None:
        stage = record["stage"]
        for result in client.messages.batches.results(record["id"]):
            code = record["requests"][result.custom_id][0]
            if result.result.type != "succeeded":
                self.stderr.write(f"{code}: 실패({result.result.type})")
                continue
            message = result.result.message
            usage = {name: getattr(message.usage, name, 0) or 0 for name in _USAGE_FIELDS}
            payload = None
            try:
                payload = topics.read_answer(stage, message)
            except bulk.ResultError as exc:
                self.stderr.write(f"{code}: {exc}")
            # 못 쓰는 답도 값은 치렀으니 쓴 돈에 넣는다. 쓸 수 있는 답 하나의 평균을 낮추지 않게
            # 개수로는 안 센다.
            self.ws.add_usage(
                topics.KIND, stage, prompts.STAGES[stage]["model"], usage, items=int(payload is not None)
            )
            if payload is None:
                continue
            if stage == "draft":
                found = self.ws.save_draft(code, payload)
                self.stdout.write(f"{code}: 초안을 받음, 기계 검사 {len(found)}건")
            else:
                self.stdout.write(f"{code}: 지적 {self.ws.save_issues(code, payload)}건")
        self.ws.mark_collected(record["id"])

    def do_status(self, options) -> None:
        for code, topic in prompts.TOPICS.items():
            draft = self.ws.draft(code)
            if draft is None:
                continue
            issues = self.ws.issues(code)
            checked = "확인 전" if issues is None else f"지적 {len(issues)}건"
            found = schema.problems(draft)
            self.stdout.write(f"{code} {topic['slug']}: 기계 검사 {len(found)}건, {checked}")
            for problem in found:
                self.stdout.write(f"    {problem}")
        for name, slot in sorted(self.ws.usage().items()):
            average = slot["cost"] / slot["requests"]
            self.stdout.write(
                f"{name}: {slot['requests']}개 {slot['cost']:.2f}달러(하나에 {average:.3f})"
            )
        self.stdout.write(
            f"쓴 돈 {self.ws.spent():.2f} / 상한 {options['budget']:.2f}달러, "
            f"기다리는 것 예상 {self.ws.inflight_estimate():.2f}달러"
        )
