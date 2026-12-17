"""Android 앱이 읽는 응답의 모양을 고정한다 - 개념 주제(concepts).

읽는 법은 apps/accounts/tests_app_contract.py 머리에 있다.
"""

from __future__ import annotations

from unittest import mock

from django.test import override_settings

from apps.accounts.tests_app_contract import ListOf, Nullable

from . import audio
from .tests import BUCKET, URL, WithTopics, entry

# GET /api/concepts/topics/. 쪽으로 나뉘지 않는다. area 는 늘 수 있다.
TOPIC_ROW = {
    "id": int,
    "slug": str,
    "area": str,
    "area_label": str,
    "title": str,
    "summary": str,
    "card_count": int,
}
# 여기 없는 칸이 하나 더 있다: figure. kind 마다 칸이 달라 모양은 schema.py 머리에 적었다. 앱은
# 모르는 kind 면 그림 없이 글만 보인다.
CARD = {
    "title": str,
    "summary": str,
    "body": ListOf(str),
    "ask": str,
    "answer": str,
    "checks": ListOf(str),
    "terms": ListOf({"term": str, "note": str, "word_id": Nullable(int)}),
    # 소리가 없거나 자막과 안 맞으면 null 이다. scenes 는 장면마다 시작 초와 끝, 장면 수 + 1 개.
    "audio": Nullable({"url": str, "scenes": ListOf(float)}),
}


class TopicContractTest(WithTopics):
    def test_list(self):
        self.assert_shape(self.call("get", URL).json(), ListOf(TOPIC_ROW))

    @override_settings(TOPIC_AUDIO_BUCKET=BUCKET)
    def test_detail(self):
        # 첫 카드만 소리가 있다. null 과 값 두 모양을 같이 본다.
        index = {"tcp-vs-udp": [entry(self.topic.cards[0])]}
        with mock.patch.object(audio, "index", return_value=index):
            body = self.call("get", f"{URL}{self.topic.pk}/").json()
        self.assertIsNotNone(body["cards"][0]["audio"])
        self.assertIsNone(body["cards"][1]["audio"])
        for found in body["cards"]:
            self.assertIsInstance(found.pop("figure"), dict)
        self.assert_shape(body, {**TOPIC_ROW, "cards": ListOf(CARD)})
