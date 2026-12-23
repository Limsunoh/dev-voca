"""버킷에 없는 소리(404)를 열쇠마다 한 번만 기록하는 것(audio.fetch, audio._missing_logged)의 경계.

막을 것: 없는 파일 하나를 누를 때마다 Sentry 오류가 쌓이는 것. 지킬 것: 버킷은 매번 다시 불러 파일을
올리면 바로 나가고, 404 가 아닌 실패는 매번 기록하고 쉰다. 주소로 아무 열쇠나 만들어 기억을 키우지
못한다.
"""

from __future__ import annotations

import urllib.error
from unittest import mock

from django.test import SimpleTestCase, override_settings

from . import audio
from .models import Topic
from .tests import BUCKET, WithTopics, empty_audio_cache, entry

KEY = "topics/tcp-vs-udp/1-aaaaaaaa.mp3"
OTHER = "topics/tcp-vs-udp/2-bbbbbbbb.mp3"


def http_error(code: int) -> urllib.error.HTTPError:
    return urllib.error.HTTPError("u", code, "x", {}, None)


@override_settings(TOPIC_AUDIO_BUCKET=BUCKET)
class FetchMissingTest(SimpleTestCase):
    """fetch 를 바로 부른다. 시계는 고정해 쉬는 시간을 손으로 넘긴다."""

    def setUp(self):
        self.clock = 1000.0
        for patch in (
            mock.patch.object(audio, "_rest_until", 0.0),
            mock.patch.object(audio.time, "monotonic", side_effect=lambda: self.clock),
        ):
            patch.start()
            self.addCleanup(patch.stop)
        self.cache = empty_audio_cache(self)

    def test_same_missing_key_logs_once_but_asks_the_bucket_every_time(self):
        with mock.patch.object(audio.Bucket, "get", side_effect=http_error(404)) as get:
            with self.assertLogs("apps.concepts.audio", "ERROR") as logs:
                self.assertIsNone(audio.fetch(KEY))
            for _ in range(5):
                with self.assertNoLogs("apps.concepts.audio", "ERROR"):
                    self.assertIsNone(audio.fetch(KEY))
        self.assertEqual(get.call_count, 6)
        self.assertEqual(len(logs.records), 1)
        self.assertEqual(audio._rest_until, 0.0, "파일 하나 없는 것으로 버킷 전체를 쉬었다")

    def test_each_missing_key_is_logged_once(self):
        with mock.patch.object(audio.Bucket, "get", side_effect=http_error(404)):
            for key in (KEY, OTHER):
                with self.subTest(key=key), self.assertLogs("apps.concepts.audio", "ERROR"):
                    audio.fetch(key)
            with self.assertNoLogs("apps.concepts.audio", "ERROR"):
                audio.fetch(KEY)
                audio.fetch(OTHER)

    def test_other_failures_on_a_missing_key_are_still_logged_and_rest(self):
        """404 를 기록한 열쇠라도 버킷이 멈춘 것(500, 시간 초과)은 매번 기록하고 쉰다."""
        with mock.patch.object(audio.Bucket, "get", side_effect=http_error(404)):
            with self.assertLogs("apps.concepts.audio", "ERROR"):
                audio.fetch(KEY)
        for failure in (http_error(500), TimeoutError()):
            with self.subTest(failure=type(failure).__name__):
                with mock.patch.object(audio.Bucket, "get", side_effect=failure) as get:
                    with self.assertLogs("apps.concepts.audio", "ERROR"):
                        self.assertIsNone(audio.fetch(KEY))
                    # 쉬는 동안은 부르지도 기록하지도 않는다.
                    with self.assertNoLogs("apps.concepts.audio", "ERROR"):
                        self.assertIsNone(audio.fetch(KEY))
                    get.assert_called_once()
                self.clock += audio.REST + 1

    def test_file_uploaded_later_is_served_and_kept(self):
        """기록만 한 번이고 버킷은 계속 부르므로, 파일을 올리면 배포 없이 바로 나간다."""
        with mock.patch.object(audio.Bucket, "get", side_effect=http_error(404)):
            with self.assertLogs("apps.concepts.audio", "ERROR"):
                audio.fetch(KEY)
        with mock.patch.object(audio.Bucket, "get", return_value=b"ID3late") as get:
            self.assertEqual(audio.fetch(KEY), b"ID3late")
            self.assertEqual(audio.fetch(KEY), b"ID3late")
        get.assert_called_once()
        self.assertEqual((self.cache / KEY).read_bytes(), b"ID3late")

    def test_missing_key_during_rest_is_not_asked(self):
        """버킷이 쉬는 중이면 404 를 기록한 열쇠도 부르지 않는다. 쉬는 것이 먼저다."""
        with mock.patch.object(audio.Bucket, "get", side_effect=TimeoutError):
            with self.assertLogs("apps.concepts.audio", "ERROR"):
                audio.fetch(OTHER)
        with mock.patch.object(audio.Bucket, "get") as get:
            self.assertIsNone(audio.fetch(KEY))
        get.assert_not_called()
        self.assertEqual(audio._missing_logged, set())


@override_settings(TOPIC_AUDIO_BUCKET=BUCKET)
class MissingThroughViewTest(WithTopics):
    """주소로 부를 때. 기억하는 열쇠는 audio.json 과 맞는 것뿐이다."""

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
        empty_audio_cache(self)

    def url(self, slug: str, number: int, digest: str) -> str:
        return f"/api/concepts/audio/{slug}/{number}-{digest}.mp3"

    def test_made_up_keys_are_404_and_not_remembered(self):
        """지문이 틀렸거나 숨긴 주제면 버킷을 안 부르고 기억도 안 늘어난다."""
        hidden = self.index["virtual-memory"][0]["digest"]
        with mock.patch.object(audio.Bucket, "get", side_effect=http_error(404)) as get:
            for n in range(20):
                res = self.client.get(self.url("tcp-vs-udp", 1, f"{n:08x}"))
                self.assertEqual(res.status_code, 404)
            self.assertEqual(
                self.client.get(self.url("virtual-memory", 1, hidden)).status_code, 404
            )
        get.assert_not_called()
        self.assertEqual(audio._missing_logged, set())

    def test_repeated_presses_on_a_missing_card_log_once(self):
        url = self.url("tcp-vs-udp", 1, self.entries[0]["digest"])
        with mock.patch.object(audio.Bucket, "get", side_effect=http_error(404)) as get:
            with self.assertLogs("apps.concepts.audio", "ERROR"):
                self.assertEqual(self.client.get(url).status_code, 503)
            with self.assertNoLogs("apps.concepts.audio", "ERROR"):
                for _ in range(3):
                    self.assertEqual(self.client.get(url).status_code, 503)
        self.assertEqual(get.call_count, 4)
        self.assertEqual(len(audio._missing_logged), 1)
