"""개념 소리를 디스크에 두는 것(audio.fetch, audio._keep)의 경계와 남용.

버킷은 흉내 내고, 디스크는 시험마다 새 빈 폴더(empty_audio_cache)를 쓴다.
"""

from __future__ import annotations

import errno
import hashlib
import threading
import urllib.error
from pathlib import Path
from unittest import mock

from django.test import SimpleTestCase, override_settings

from apps.vocab.models import LearningItemQuerySet

from . import audio
from .models import Topic
from .tests import BUCKET, WithTopics, empty_audio_cache, entry

AUDIO = "/api/concepts/audio"
CACHE_CONTROL = "public, max-age=31536000, immutable"


def payload(key: str, size: int = 256 * 1024) -> bytes:
    """키마다 다른 내용. 다른 파일의 내용이 섞이거나 잘리면 바로 드러난다.

    \\r\\n 과 0x1a 처럼 글자 모드에서 바뀌는 바이트를 일부러 넣는다.
    """
    seed = hashlib.sha256(key.encode()).digest() + b"\r\n\x1a\x00"
    return b"ID3" + (seed * (size // len(seed) + 1))[:size]


def files_in(folder: Path) -> list[str]:
    """폴더 아래 모든 파일의 상대 경로. 조각 파일이 남았는지 본다."""
    return sorted(p.relative_to(folder).as_posix() for p in folder.rglob("*") if p.is_file())


@override_settings(TOPIC_AUDIO_BUCKET=BUCKET)
class DiskViewTest(WithTopics):
    """주소로 부를 때. 디스크에 파일이 있어도 게이트와 응답 모양은 그대로여야 한다."""

    def setUp(self):
        super().setUp()
        self.index = {
            row.slug: [entry(one) for one in row.cards]
            for row in Topic.objects.filter(slug__in=["tcp-vs-udp", "virtual-memory", "tree"])
        }
        self.clock = 1000.0
        for patch in (
            mock.patch.object(audio, "index", return_value=self.index),
            mock.patch.object(audio, "_rest_until", 0.0),
            mock.patch.object(audio.time, "monotonic", side_effect=lambda: self.clock),
        ):
            patch.start()
            self.addCleanup(patch.stop)
        self.cache = empty_audio_cache(self)

    def digest(self, number: int = 1, slug: str = "tcp-vs-udp") -> str:
        return self.index[slug][number - 1]["digest"]

    def url(self, number: int = 1, slug: str = "tcp-vs-udp") -> str:
        return f"{AUDIO}/{slug}/{number}-{self.digest(number, slug)}.mp3"

    def key(self, number: int = 1, slug: str = "tcp-vs-udp") -> str:
        return audio.object_key(slug, number, self.digest(number, slug))

    def seed(self, number: int = 1, slug: str = "tcp-vs-udp", data: bytes = b"ID3disk") -> Path:
        """버킷을 거치지 않고 디스크에 파일을 둔다. 다른 작업자가 둔 것과 같다."""
        path = self.cache / self.key(number, slug)
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(data)
        return path

    def assert_sound(self, res, data: bytes) -> None:
        self.assertEqual(res.status_code, 200)
        self.assertEqual(res.content, data)
        self.assertEqual(res["Content-Type"], "audio/mpeg")
        self.assertEqual(res["Content-Length"], str(len(data)))
        self.assertEqual(res["Cache-Control"], CACHE_CONTROL)

    # 응답 모양

    def test_bucket_and_disk_answers_are_byte_identical(self):
        """버킷에서 받은 첫 응답과 디스크에서 준 둘째 응답의 본문·헤더가 같고, 바이트가 바뀌지 않는다."""
        data = payload(self.key())
        with mock.patch.object(audio.Bucket, "get", return_value=data) as get:
            first = self.client.get(self.url(), HTTP_ACCEPT="audio/*")
            second = self.client.get(self.url())
        get.assert_called_once_with(self.key())
        self.assert_sound(first, data)
        self.assert_sound(second, data)
        self.assertEqual(
            {h: first[h] for h in ("Content-Type", "Content-Length", "Cache-Control")},
            {h: second[h] for h in ("Content-Type", "Content-Length", "Cache-Control")},
        )
        self.assertEqual((self.cache / self.key()).read_bytes(), data)
        self.assertEqual(files_in(self.cache), [self.key()])

    def test_each_card_gets_its_own_file(self):
        """카드마다 다른 파일에 두고, 다른 카드의 내용을 주지 않는다."""
        with mock.patch.object(audio.Bucket, "get", side_effect=payload):
            for number in (1, 2, 3):
                self.client.get(self.url(number))
        with mock.patch.object(audio.Bucket, "get") as get:
            for number in (3, 1, 2):
                with self.subTest(card=number):
                    self.assert_sound(self.client.get(self.url(number)), payload(self.key(number)))
        get.assert_not_called()
        self.assertEqual(files_in(self.cache), sorted(self.key(n) for n in (1, 2, 3)))

    # 검수 게이트

    def test_disk_file_of_unpublished_topic_is_not_found(self):
        """디스크에 파일이 있어도 주제를 내리면 404 이고 버킷도 디스크도 소용없다."""
        self.seed()
        with mock.patch.object(audio.Bucket, "get") as get:
            self.assertEqual(self.client.get(self.url()).status_code, 200)
            Topic.objects.filter(pk=self.topic.pk).update(is_reviewed=False)
            self.assertEqual(self.client.get(self.url()).status_code, 404)
        get.assert_not_called()

    def test_disk_file_of_never_published_topic_is_not_found(self):
        """검수 대기 주제(virtual-memory)의 파일이 디스크에 있고 지문이 맞아도 404 다."""
        self.assertFalse(Topic.objects.get(slug="virtual-memory").is_reviewed)
        self.seed(slug="virtual-memory")
        with mock.patch.object(audio.Bucket, "get") as get:
            self.assertEqual(self.client.get(self.url(slug="virtual-memory")).status_code, 404)
        get.assert_not_called()

    def test_gate_test_bites_without_review_filter(self):
        """위 시험이 게이트를 실제로 지키는지. visible() 이 검수를 안 보면 같은 요청이 200 이 된다."""
        self.seed(slug="virtual-memory")
        with (
            mock.patch.object(LearningItemQuerySet, "visible", lambda qs: qs.all()),
            mock.patch.object(audio.Bucket, "get") as get,
        ):
            res = self.client.get(self.url(slug="virtual-memory"))
        self.assertEqual((res.status_code, res.content), (200, b"ID3disk"))
        get.assert_not_called()

    def test_disk_file_with_old_caption_is_not_found(self):
        """자막이 바뀌어 지문이 달라지면, 옛 지문 이름의 파일이 디스크에 있어도 404 다."""
        old = self.url()
        self.seed()
        cards = [dict(c) for c in self.topic.cards]
        cards[0] = {**cards[0], "figure": {**cards[0]["figure"]}}
        cards[0]["figure"]["scenes"] = [
            {**s, "caption": "바뀐 자막입니다."} for s in cards[0]["figure"]["scenes"]
        ]
        Topic.objects.filter(pk=self.topic.pk).update(cards=cards)
        with mock.patch.object(audio.Bucket, "get") as get:
            self.assertEqual(self.client.get(old).status_code, 404)
        get.assert_not_called()

    def test_disk_file_of_dropped_index_entry_is_not_found(self):
        """색인에서 카드가 빠지거나(null) 버킷 설정이 비면 디스크 파일이 있어도 404 다."""
        self.seed(2)
        url = self.url(2)
        self.index["tcp-vs-udp"][1] = None
        self.assertEqual(self.client.get(url).status_code, 404)
        self.index["tcp-vs-udp"][1] = entry(self.topic.cards[1])
        with self.settings(TOPIC_AUDIO_BUCKET={**BUCKET, "secret": ""}):
            self.assertEqual(self.client.get(url).status_code, 404)

    def test_disk_file_with_wrong_digest_name_is_not_served(self):
        """디스크에 다른 지문 이름의 파일을 둬도 주소로는 지금 지문만 열린다."""
        wrong = self.cache / audio.object_key("tcp-vs-udp", 1, "00000000")
        wrong.parent.mkdir(parents=True)
        wrong.write_bytes(b"ID3wrong")
        with mock.patch.object(audio.Bucket, "get") as get:
            self.assertEqual(self.client.get(f"{AUDIO}/tcp-vs-udp/1-00000000.mp3").status_code, 404)
        get.assert_not_called()

    # 버킷 실패와 쉬는 동안

    def test_resting_serves_disk_and_refuses_missing(self):
        """쉬는 동안 디스크에 있는 것은 200, 없는 것은 503 이고 버킷은 한 번만 불린다."""
        self.seed(1, data=b"ID3one")
        with mock.patch.object(audio.Bucket, "get", side_effect=TimeoutError) as get:
            with self.assertLogs("apps.concepts.audio", "ERROR"):
                self.assertEqual(self.client.get(self.url(2)).status_code, 503)
            self.assert_sound(self.client.get(self.url(1)), b"ID3one")
            self.assertEqual(self.client.get(self.url(3)).status_code, 503)
            self.assertEqual(self.client.get(self.url(2)).status_code, 503)
        get.assert_called_once()
        self.assertEqual(files_in(self.cache), [self.key(1)])

    def test_failures_leave_nothing_on_disk(self):
        """404·멈춤·끊김 어느 것도 디스크에 파일을 남기지 않는다. 실패를 디스크에 기억하지 않는다."""
        failures = [
            urllib.error.HTTPError("u", 404, "Not Found", {}, None),
            urllib.error.HTTPError("u", 500, "Error", {}, None),
            ConnectionResetError(),
        ]
        for failure in failures:
            with self.subTest(failure=type(failure).__name__):
                with (
                    mock.patch.object(audio.Bucket, "get", side_effect=failure),
                    self.assertLogs("apps.concepts.audio", "ERROR"),
                ):
                    self.assertEqual(self.client.get(self.url()).status_code, 503)
                self.clock += audio.REST
        self.assertEqual(files_in(self.cache), [])
        with mock.patch.object(audio.Bucket, "get", return_value=b"ID3back") as get:
            self.assert_sound(self.client.get(self.url()), b"ID3back")
        get.assert_called_once()

    # 디스크에 못 쓸 때

    def assert_served_without_keeping(self) -> None:
        """두 번 불러 두 번 다 200 이고 버킷을 두 번 부른다. 조각 파일이 남지 않는다.

        기록은 첫 번째만 남고 두 번째는 안 남는다(작업자마다 한 번).
        """
        data = payload(self.key())
        with mock.patch.object(audio.Bucket, "get", return_value=data) as get:
            with self.assertLogs("apps.concepts.audio", "ERROR"):
                first = self.client.get(self.url())
            with self.assertNoLogs("apps.concepts.audio", "ERROR"):
                second = self.client.get(self.url())
        for res in (first, second):
            self.assert_sound(res, data)
        self.assertEqual(get.call_count, 2)
        leftovers = [name for name in files_in(self.cache) if f"{self.digest()}.mp3." in name]
        self.assertEqual(leftovers, [])

    def test_cannot_make_folder(self):
        """폴더를 못 만들면(권한) 소리는 나가고 기록이 남는다."""
        with mock.patch.object(Path, "mkdir", side_effect=PermissionError(errno.EACCES, "denied")):
            self.assert_served_without_keeping()

    def test_parent_folder_is_a_file(self):
        """주제 폴더 자리에 파일이 있으면 읽기도 쓰기도 실패하지만 200 이다."""
        (self.cache / "topics").write_bytes(b"")
        self.assert_served_without_keeping()
        self.assertEqual(files_in(self.cache), ["topics"])

    def test_disk_full_in_the_middle_of_writing(self):
        """쓰다가 디스크가 차면 반쯤 쓴 조각을 지우고, 진짜 이름에는 아무것도 두지 않는다."""
        real = Path.write_bytes

        def half_then_full(path: Path, data: bytes) -> int:
            real(path, data[: len(data) // 2])
            raise OSError(errno.ENOSPC, "No space left on device")

        with mock.patch.object(Path, "write_bytes", half_then_full):
            self.assert_served_without_keeping()
        self.assertEqual(files_in(self.cache), [])

    def test_replace_fails_before_anyone_kept_it(self):
        """바꿔 넣기가 실패하고 진짜 파일도 없으면 조각을 지우고 기록한다."""
        with mock.patch.object(audio.os, "replace", side_effect=PermissionError(errno.EACCES, "x")):
            self.assert_served_without_keeping()
        self.assertEqual(files_in(self.cache), [])

    def test_unreadable_kept_file_falls_back_to_bucket(self):
        """디스크 파일을 읽을 수 없으면 버킷에서 받아 준다. 500 이 아니다."""
        self.seed()
        data = payload(self.key())
        with (
            mock.patch.object(Path, "read_bytes", side_effect=PermissionError(errno.EACCES, "x")),
            mock.patch.object(audio.Bucket, "get", return_value=data) as get,
        ):
            self.assert_sound(self.client.get(self.url()), data)
        get.assert_called_once()

    def test_directory_in_place_of_the_file(self):
        """파일 이름 자리에 폴더가 있으면 읽기도 바꿔 넣기도 실패하지만 200 이고 조각이 안 남는다.

        파일이 아니므로 다른 스레드가 둔 것으로 보지 않고 기록한다.
        """
        (self.cache / self.key()).mkdir(parents=True)
        self.assert_served_without_keeping()
        self.assertTrue((self.cache / self.key()).is_dir())


@override_settings(TOPIC_AUDIO_BUCKET=BUCKET)
class DiskRaceThreadTest(SimpleTestCase):
    """한 작업자 안의 여러 스레드가 같은 파일을 동시에 받는다. DB 없이 audio.fetch 만 부른다."""

    KEY = "topics/t/1-00000000.mp3"

    def setUp(self):
        self.cache = empty_audio_cache(self)
        patch = mock.patch.object(audio, "_rest_until", 0.0)
        patch.start()
        self.addCleanup(patch.stop)

    def test_reader_never_gets_a_half_written_file(self):
        """한 스레드가 반쯤 쓴 순간 다른 스레드가 읽어도 온전한 내용을 받는다.

        쓰는 스레드를 반에서 멈춰 두고 읽으므로 스레드 타이밍과 무관하게 같은 결과다.
        """
        data = payload(self.KEY, 1024 * 1024)
        half, read_done = threading.Event(), threading.Event()
        writer: dict = {}
        real = Path.write_bytes

        def slow_write(path: Path, content: bytes) -> int:
            if threading.get_ident() != writer.get("id"):
                return real(path, content)
            with open(path, "wb") as f:
                f.write(content[: len(content) // 2])
                f.flush()
                half.set()
                read_done.wait(10)
                f.write(content[len(content) // 2 :])
            return len(content)

        results: dict = {}

        def write_first() -> None:
            writer["id"] = threading.get_ident()
            results["writer"] = audio.fetch(self.KEY)

        with (
            mock.patch.object(Path, "write_bytes", slow_write),
            mock.patch.object(audio.Bucket, "get", return_value=data),
        ):
            thread = threading.Thread(target=write_first)
            thread.start()
            self.assertTrue(half.wait(10))
            try:
                results["reader"] = audio.fetch(self.KEY)
            finally:
                read_done.set()
                thread.join(10)
        self.assertEqual(len(results["reader"]), len(data))
        self.assertEqual(results["reader"], data)
        self.assertEqual(results["writer"], data)
        self.assertEqual((self.cache / self.KEY).read_bytes(), data)
        self.assertEqual(files_in(self.cache), [self.KEY])

    def test_many_threads_many_files(self):
        """스레드 16개가 파일 12개를 같은 순서로 받는다. 모두 온전하고 조각이 안 남는다."""
        keys = [f"topics/t/{n % 5 + 1}-{n:08x}.mp3" for n in range(12)]
        count, results = 16, {}
        gate = threading.Barrier(count)

        def work(i: int) -> None:
            gate.wait()
            got = []
            for key in keys:
                try:
                    got.append(audio.fetch(key) == payload(key))
                except Exception as exc:  # noqa: BLE001 - 어떤 예외도 새면 안 된다
                    got.append(exc)
            results[i] = got

        with mock.patch.object(audio.Bucket, "get", side_effect=payload):
            threads = [threading.Thread(target=work, args=(i,)) for i in range(count)]
            for t in threads:
                t.start()
            for t in threads:
                t.join(30)
        self.assertEqual(results, {i: [True] * len(keys) for i in range(count)})
        self.assertEqual(files_in(self.cache), sorted(keys))
        for key in keys:
            self.assertEqual((self.cache / key).read_bytes(), payload(key))
