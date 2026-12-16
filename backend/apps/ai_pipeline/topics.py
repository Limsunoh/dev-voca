"""개념 글 초안의 작업 폴더와 요청 만들기.

bulk.py 와 같은 방식이다. 여기서는 요청 본문을 만들고 받은 글을 파일에 둘 뿐이고, 실제 호출은
draft_topics 명령이 한다.

    <dir>/batches.json, usage.json   bulk.Workspace 의 것. 비용 상한을 여기서 센다.
    <dir>/drafts/<slug>.json         초안. 사람이 고쳐 apps/concepts/content/ 로 복사한다.
    <dir>/checks/<slug>.json         그 초안에서 나온 지적. 초안을 새로 받으면 지운다.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from apps.ai_pipeline.prompts import topic as prompts
from apps.concepts import schema

from .bulk import (
    Request,
    ResultError,
    Workspace,
    _read_json,
    _write_json,
    parse_message,
    usage_cost,
)

KIND = "topic"
# 평균을 모를 때 한 요청의 입력을 이만큼으로 센다. 본보기 글 셋과 규칙이 4만 토큰 안팎이다.
WORST_INPUT = 60_000


class TopicWorkspace(Workspace):
    def estimate(
        self, kind: str, stage: str, keys_per_request: list[int], effort: str | None = None
    ) -> float:
        """부모는 prompts/bulk.py 의 단계만 안다. 평균을 모르면 max_tokens 를 다 쓴다고 센다."""
        average = self.avg_item_cost(kind, stage, effort)
        if average is None:
            cfg = prompts.STAGES[stage]
            usage = {"input_tokens": WORST_INPUT, "output_tokens": cfg["max_tokens"]}
            average = usage_cost(cfg["model"], usage)
        return average * sum(keys_per_request)

    def draft_path(self, code: str) -> Path:
        return self.root / "drafts" / f"{prompts.TOPICS[code]['slug']}.json"

    def check_path(self, code: str) -> Path:
        return self.root / "checks" / f"{prompts.TOPICS[code]['slug']}.json"

    def draft(self, code: str) -> dict | None:
        return _read_json(self.draft_path(code), None)

    def issues(self, code: str) -> list[dict] | None:
        """확인을 아직 안 받았으면 None, 지적이 없으면 빈 목록."""
        return _read_json(self.check_path(code), None)

    def save_draft(self, code: str, payload: dict) -> list[str]:
        """초안을 두고 기계 검사의 문제를 돌려준다. 문제가 있어도 사람이 고칠 수 있게 둔다."""
        topic = prompts.TOPICS[code]
        # 번호와 파일 이름은 목록이 정한다. 모델이 바꿔 적어도 엉뚱한 주제가 되지 않게 한다.
        payload |= {name: topic[name] for name in ("code", "slug", "area", "title")}
        _write_json(self.draft_path(code), payload, indent=2)
        self.check_path(code).unlink(missing_ok=True)
        return schema.problems(payload)

    def save_issues(self, code: str, payload: dict) -> int:
        _write_json(self.check_path(code), payload["issues"], indent=2)
        return len(payload["issues"])


def read_answer(stage: str, message: Any) -> dict:
    """받은 답을 읽는다. 글의 모양이 아니면 ResultError 다.

    다시 쓰기에서 고친 카드 한 장만 돌려주는 답이 올 수 있다. 그것으로 먼저 쓴 초안을 덮지 않는다.
    """
    payload = parse_message(message, loose=stage == "draft")
    name, least = ("cards", schema.CARDS[0]) if stage == "draft" else ("issues", 0)
    if not isinstance(payload.get(name), list) or len(payload[name]) < least:
        raise ResultError(f"{name} 가 없거나 모자람")
    return payload


def inflight(ws: TopicWorkspace) -> set[str]:
    """어느 단계든 결과를 기다리는 주제.

    다시 쓰기를 기다리는 동안 옛 초안을 확인으로 보내면, 옛 글의 지적이 새 글에 붙고 새 글은
    확인받은 것으로 보인다. 그래서 한 주제는 한 번에 한 단계만 보낸다.
    """
    return {code for stage in prompts.STAGES for code in ws.inflight_keys(KIND, stage)}


def waiting_codes(ws: TopicWorkspace, stage: str) -> list[str]:
    """이 단계에 보낼 주제. 이미 content/ 에 있거나 결과를 기다리는 것은 뺀다."""
    done = {topic["code"] for topic in schema.read_files().values()}
    done |= inflight(ws)
    if stage == "draft":
        # 지적만 남아 있으면 초안을 받아 이미 옮겨 간 주제다.
        return [
            c for c in prompts.TOPICS
            if c not in done and ws.draft(c) is None and ws.issues(c) is None
        ]
    return [
        c for c in prompts.TOPICS
        if c not in done and ws.draft(c) is not None and ws.issues(c) is None
    ]


def build(ws: TopicWorkspace, stage: str, codes: list[str]) -> list[Request]:
    if stage == "draft":
        system = prompts.draft_system()
        users = [_draft_user(ws, code) for code in codes]
    else:
        system = prompts.CHECK_SYSTEM
        users = [json.dumps(ws.draft(code), ensure_ascii=False) for code in codes]
    return [
        Request(f"topic-{stage}-{code}", _params(stage, system, user), [code])
        for code, user in zip(codes, users, strict=True)
    ]


def _draft_user(ws: TopicWorkspace, code: str) -> str:
    """초안이 이미 있으면 거기서 나온 지적을 붙여 고쳐 달라고 한다."""
    topic, before = prompts.TOPICS[code], ws.draft(code)
    if before is None:
        return prompts.draft_user(topic)
    issues = [f"{i['where']}: {i['problem']} -> {i['fix']}" for i in ws.issues(code) or []]
    return prompts.draft_user(topic, before, schema.problems(before), issues)


def _params(stage: str, system: str, user: str) -> dict:
    cfg = prompts.STAGES[stage]
    output: dict = {"effort": cfg["effort"]}
    if stage == "check":
        output["format"] = {"type": "json_schema", "schema": prompts.CHECK_SCHEMA}
    # 초안에는 format 을 걸지 않는다. 그림의 set·move 가 이름이 정해지지 않은 칸({id: 글자})을
    # 쓰는데 structured outputs 는 그런 칸을 받지 않는다. 대신 schema.problems 로 검사한다.
    return {
        "model": cfg["model"],
        "max_tokens": cfg["max_tokens"],
        "system": [{"type": "text", "text": system, "cache_control": {"type": "ephemeral"}}],
        "messages": [{"role": "user", "content": user}],
        "output_config": output,
    }
