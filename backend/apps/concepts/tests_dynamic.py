"""개념 글의 경계와 남용. 기본 동작은 tests.py 가 본다."""

from __future__ import annotations

import copy
import json
import tempfile
import threading
import urllib.error
import xml.etree.ElementTree as ET
from datetime import UTC, datetime
from io import StringIO
from pathlib import Path
from unittest import mock

from django.contrib.auth import get_user_model
from django.core.management import CommandError, call_command
from django.test import SimpleTestCase, TestCase, override_settings

from apps.accounts.tests import PASSWORD
from apps.vocab.models import Word

from . import audio, schema
from .management.commands import topic_audio
from .models import Topic
from .tests import BUCKET, URL, WithFiles, WithTopics, card, entry, topic


def with_scenes(kind: str, *scenes: dict, **figure) -> dict:
    """셋째 카드의 그림을 바꾼 주제. 장면 자막은 채워 준다."""
    drawn = card(kind)
    drawn["figure"] |= figure
    drawn["figure"]["scenes"] = [{"caption": "장면입니다.", **scene} for scene in scenes]
    return topic(cards=[card(), card(), drawn])


class SceneStateTest(SimpleTestCase):
    """장면은 앞 장면에 이어진다. 되돌리거나 다시 나오는 글을 막지도, 놓치지도 않는다."""

    def test_tiles_swap_in_one_scene(self):
        """한 장면에서 자리를 맞바꾸면 옮기는 도중에만 겹친다."""
        there, back = {"move": {"a": "m2", "b": "m1"}}, {"move": {"a": "m1", "b": "m2"}}
        self.assertEqual(schema.problems(with_scenes("boxes", there, back, there)), [])

    def test_tile_leaves_and_comes_back(self):
        out, back = {"move": {"a": None}}, {"move": {"a": "m1"}}
        self.assertEqual(schema.problems(with_scenes("boxes", out, back, out, back)), [])

    def test_tile_comes_back_to_a_taken_cell(self):
        """비운 자리에 남이 들어온 뒤 돌아오면, 움직이지 않은 장면을 사이에 두어도 잡는다."""
        data = with_scenes("boxes", {"move": {"a": None, "b": "m1"}}, {}, {"move": {"a": "m1"}})
        self.assertEqual(
            schema.problems(data), ["카드 3 그림 장면 3 에서 칸 m1 에 타일이 2개 겹침"]
        )

    def test_values_go_backwards(self):
        """지운 행을 다시 감추거나 시간을 되감는 글은 멀쩡한 글이다."""
        for kind, key in (("table", "rows_shown"), ("timeline", "now")):
            with self.subTest(kind=kind):
                scenes = [{key: 2}, {key: 0}, {key: 1}]
                self.assertEqual(schema.problems(with_scenes(kind, *scenes)), [])

    def test_values_out_of_range(self):
        for kind, key, values in (
            ("table", "rows_shown", (-1, 3, True, "1", float("nan"))),
            ("timeline", "now", (-1, 11, True, None, float("inf"))),
        ):
            for value in values:
                with self.subTest(kind=kind, value=value):
                    self.assertTrue(schema.problems(with_scenes(kind, {}, {key: value}, {})))

    def test_code_keeps_blank_lines_and_indent(self):
        data = with_scenes("code", {}, {"mark": [2]}, {}, lines=["def f():", "", "    return 1"])
        self.assertEqual(schema.problems(data), [])


class ReloadTest(WithFiles):
    """글을 고쳐 다시 넣기를 되풀이한다."""

    def test_edit_and_revert_stays_in_review(self):
        """고쳤다가 처음 글로 되돌려도 저절로 공개되지 않고, 번호(id)는 그대로다."""
        self.write(topic())
        self.load("B05", publish=True)
        before = Topic.objects.get().pk
        for title in ("고친 제목", "TCP와 UDP", "TCP와 UDP"):
            self.write(topic(title=title))
            self.load()
            saved = Topic.objects.get()
            self.assertEqual((saved.pk, saved.title, saved.is_reviewed), (before, title, False))

    def test_small_edit_inside_figure_is_a_change(self):
        """자막 한 글자, 참·거짓 하나도 다시 검수받는다."""
        original = topic()
        for path, value in ((("caption",), "보낸다."), (("send", 0, "lost"), True)):
            with self.subTest(path=path):
                self.write(original)
                self.load("B05", publish=True)
                edited = copy.deepcopy(original)
                here = edited["cards"][0]["figure"]["scenes"][0]
                for step in path[:-1]:
                    here = here[step]
                here[path[-1]] = value
                self.write(edited)
                self.load()
                self.assertFalse(Topic.objects.get().is_reviewed)

    def test_card_count_and_links_follow_the_file(self):
        """카드와 단어를 빼면 개수와 이어 둔 단어도 같이 빠진다."""
        packet = Word.objects.create(term="packet", meaning="조각", is_reviewed=True)
        socket = Word.objects.create(term="socket", meaning="소켓", is_reviewed=True)
        self.write(topic(cards=[card()] * 5, words=["socket"]))
        self.load()
        self.assertEqual(set(Topic.objects.get().words.all()), {packet, socket})
        self.write(topic(cards=[card(terms=("other",))] * 3))
        self.load()
        saved = Topic.objects.get()
        self.assertEqual((saved.card_count, saved.words.count()), (3, 0))

    def test_publish_with_dry_run_changes_nothing(self):
        """이미 있는 글을 고쳐 공개까지 미리 돌려 봐도 글, 공개 여부, 단어가 그대로다."""
        word = Word.objects.create(term="packet", meaning="조각", is_reviewed=True)
        self.write(topic())
        self.load()
        before = Topic.objects.values().get()
        self.write(topic(title="고친 제목", cards=[card(terms=("other",))] * 4))
        self.assertIn("바뀜, 공개", self.load("B05", publish=True, dry_run=True))
        self.assertEqual(Topic.objects.values().get(), before)
        self.assertEqual(list(Topic.objects.get().words.all()), [word])

    def test_broken_neighbour_blocks_publish(self):
        """번호를 하나만 적어도 다른 파일이 깨졌으면 공개하지 않는다."""
        self.write(topic())
        (self.folder / "broken.json").write_text('{"slug": ', encoding="utf-8")
        with self.assertRaisesMessage(CommandError, "broken.json"):
            self.load("B05", publish=True)
        self.assertFalse(Topic.objects.exists())

    def test_swapped_codes_swap_the_order(self):
        self.write(topic("B05", "one", title="하나"))
        self.write(topic("B06", "two", title="둘"))
        self.load("B05", "B06", publish=True)
        self.write(topic("B06", "one", title="하나"))
        self.write(topic("B05", "two", title="둘"))
        self.load("B05", "B06", publish=True)
        self.assertEqual([row["slug"] for row in self.client.get(URL).json()], ["two", "one"])


class ReadTest(WithFiles):
    """공개 조회. 단어와 주제의 상태가 나중에 바뀌어도 새지 않는다."""

    def setUp(self):
        super().setUp()
        self.word = Word.objects.create(term="Packet", meaning="조각", is_reviewed=True)
        self.write(topic())
        self.load("B05", publish=True)
        self.topic = Topic.objects.get()
        self.url = f"{URL}{self.topic.pk}/"
        self.word_url = f"/api/vocab/words/{self.word.pk}/"

    def word_ids(self) -> set:
        cards = self.client.get(self.url).json()["cards"]
        return {term["word_id"] for c in cards for term in c["terms"]}

    def test_word_hidden_shown_renamed_deleted(self):
        """다시 넣지 않아도 단어의 지금 상태를 따른다. 글은 남는다."""
        self.assertEqual(self.word_ids(), {self.word.pk})
        for change, expected in (
            ({"is_reviewed": False}, {None}),
            ({"is_reviewed": True}, {self.word.pk}),
            ({"term": "segment"}, {None}),
        ):
            with self.subTest(change=change):
                Word.objects.update(**change)
                self.assertEqual(self.word_ids(), expected)
        self.word.delete()
        self.assertEqual(self.word_ids(), {None})
        self.assertTrue(Topic.objects.filter(pk=self.topic.pk).exists())

    def test_unpublished_topic_disappears_everywhere(self):
        """공개했다가 내린 주제는 목록, 상세, 단어 상세에서 모두 사라진다. 관리자에게도."""
        self.assertEqual(
            self.client.get(self.word_url).json()["topics"],
            [{"id": self.topic.pk, "title": self.topic.title}],
        )
        Topic.objects.update(is_reviewed=False)
        staff = get_user_model().objects.create_user("editor", password=PASSWORD, is_staff=True)
        for login in (False, True):
            with self.subTest(staff=login):
                if login:
                    self.client.force_login(staff)
                self.assertEqual(self.client.get(URL).json(), [])
                self.assertEqual(self.client.get(self.url).status_code, 404)
                self.assertEqual(self.client.get(self.word_url).json()["topics"], [])

    def test_strange_ids_are_not_found(self):
        for pk in ("9" * 30, "-1", "0", "abc", "1.5", "%00", "tcp-vs-udp"):
            with self.subTest(pk=pk):
                self.assertEqual(self.client.get(f"{URL}{pk}/").status_code, 404)

    def test_word_api_cannot_write_topics(self):
        """topics 는 읽기만 한다. 관리자가 단어를 고치며 보내도 이어진 것이 안 바뀐다."""
        staff = get_user_model().objects.create_user("editor", password=PASSWORD, is_staff=True)
        self.client.force_login(staff)
        for topics in ([], [999], "x"):
            with self.subTest(topics=topics):
                res = self.client.patch(
                    self.word_url, {"topics": topics}, content_type="application/json"
                )
                self.assertEqual(res.status_code, 200)
                self.assertEqual([t["id"] for t in res.json()["topics"]], [self.topic.pk])

    def test_admin_opens_the_gate_but_not_the_text(self):
        """Admin 에서 공개는 바뀌고 글은 보내도 안 바뀐다."""
        boss = get_user_model().objects.create_superuser("boss", password=PASSWORD)
        self.client.force_login(boss)
        page = f"/admin/concepts/topic/{self.topic.pk}/change/"
        self.assertEqual(self.client.get(page).status_code, 200)
        self.client.post(page, {"title": "몰래 고침", "cards": "[]"})
        saved = Topic.objects.get()
        self.assertEqual((saved.is_reviewed, saved.title), (False, self.topic.title))
        self.assertEqual(saved.cards, self.topic.cards)


AUDIO = "/api/concepts/audio"


@override_settings(TOPIC_AUDIO_BUCKET=BUCKET)
class AudioGateTest(WithTopics):
    """카드 소리 주소의 경계. 버킷은 흉내 내고 audio.json 대신 색인을 넣는다."""

    def setUp(self):
        super().setUp()
        self.index = {"tcp-vs-udp": [entry(one) for one in self.topic.cards]}
        self.digests = [e["digest"] for e in self.index["tcp-vs-udp"]]
        self.clock = 1000.0
        for patch in (
            mock.patch.object(audio, "index", return_value=self.index),
            mock.patch.object(audio, "_rest_until", 0.0),
            mock.patch.object(audio.time, "monotonic", side_effect=lambda: self.clock),
        ):
            patch.start()
            self.addCleanup(patch.stop)
        audio._fetch.cache_clear()
        self.addCleanup(audio._fetch.cache_clear)

    def url(self, number: int = 1) -> str:
        return f"{AUDIO}/tcp-vs-udp/{number}-{self.digests[number - 1]}.mp3"

    def audios(self) -> list:
        return [c["audio"] for c in self.call("get", f"{URL}{self.topic.pk}/").json()["cards"]]

    def test_strange_names_are_not_found(self):
        """번호 0·10·01, 대문자, 하위 경로, 인코딩한 / 는 모두 404 이고 버킷을 부르지 않는다."""
        d = self.digests[0]
        urls = [
            f"{AUDIO}/tcp-vs-udp/0-{d}.mp3",
            f"{AUDIO}/tcp-vs-udp/10-{d}.mp3",
            f"{AUDIO}/tcp-vs-udp/01-{d}.mp3",
            f"{AUDIO}/tcp-vs-udp/-1-{d}.mp3",
            f"{AUDIO}/tcp-vs-udp/9-{d}.mp3",
            f"{AUDIO}/tcp-vs-udp/1-{d.upper()}.mp3",
            f"{AUDIO}/tcp-vs-udp/1-{d[:7]}.mp3",
            f"{AUDIO}/tcp-vs-udp/1-{d}0.mp3",
            f"{AUDIO}/tcp-vs-udp/1-{d}.MP3",
            f"{AUDIO}/tcp-vs-udp/1-{d}.mp3/",
            f"{AUDIO}/tcp-vs-udp/x/1-{d}.mp3",
            f"{AUDIO}/TCP-vs-udp/1-{d}.mp3",
            f"{AUDIO}/tcp-vs-udp%2F..%2Ftree/1-{d}.mp3",
            f"{AUDIO}/../tcp-vs-udp/1-{d}.mp3",
            f"{AUDIO}/tcp-vs-udp/1-{d}.mp3%00",
            f"{AUDIO}/tcp_vs_udp/1-{d}.mp3",
            f"{AUDIO}/tcp-vs-udp/1-{d}",
        ]
        with mock.patch.object(audio.Bucket, "get") as get:
            for url in urls:
                with self.subTest(url=url):
                    self.assertEqual(self.client.get(url).status_code, 404)
        get.assert_not_called()

    def test_only_get_reads(self):
        """쓰는 메서드는 405 다. 로그인 없이 GET 만 된다."""
        with mock.patch.object(audio.Bucket, "get", return_value=b"ID3"):
            self.assertEqual(self.client.get(self.url()).status_code, 200)
            for method in ("post", "put", "patch", "delete"):
                with self.subTest(method=method):
                    self.assertEqual(getattr(self.client, method)(self.url()).status_code, 405)

    def test_cached_file_stops_when_topic_is_unpublished(self):
        """받아 둔 소리라도 주제를 내리면 404 다. 캐시가 검수 게이트를 건너뛰지 않는다."""
        with mock.patch.object(audio.Bucket, "get", return_value=b"ID3"):
            self.assertEqual(self.client.get(self.url()).status_code, 200)
        Topic.objects.filter(pk=self.topic.pk).update(is_reviewed=False)
        self.assertEqual(self.client.get(self.url()).status_code, 404)

    def test_republished_with_new_caption_drops_old_sound(self):
        """자막을 고쳐 다시 공개하면 그 카드의 옛 소리는 상세에도 파일로도 안 나간다."""
        with mock.patch.object(audio.Bucket, "get", return_value=b"ID3"):
            self.client.get(self.url(2))
        path = self.folder / "tcp-vs-udp.json"
        changed = json.loads(path.read_text(encoding="utf-8"))
        changed["cards"][1]["figure"]["scenes"][0]["caption"] = "고친 자막입니다."
        self.write(changed)
        self.load()
        self.load("B05", publish=True)
        self.topic.refresh_from_db()
        self.assertTrue(self.topic.is_reviewed)
        audios = self.audios()
        self.assertEqual([a is None for a in audios], [False, True, False])
        self.assertEqual(self.client.get(self.url(2)).status_code, 404)

    def test_null_entry_in_the_middle(self):
        """색인 가운데 카드가 null 이면 그 카드만 null 이고 그 주소는 404 다."""
        self.index["tcp-vs-udp"][1] = None
        audios = self.audios()
        self.assertIsNone(audios[1])
        self.assertEqual(audios[2]["url"], self.url(3))
        with mock.patch.object(audio.Bucket, "get") as get:
            self.assertEqual(self.client.get(self.url(2)).status_code, 404)
        get.assert_not_called()

    def test_detail_stays_two_queries_and_never_calls_bucket(self):
        """소리 칸이 붙어도 상세는 쿼리 둘이고 버킷을 부르지 않는다."""
        with mock.patch.object(audio.Bucket, "get") as get, self.assertNumQueries(2):
            audios = self.audios()
        get.assert_not_called()
        self.assertTrue(all(audios))

    def test_audio_key_is_there_even_without_bucket(self):
        """버킷이 없으면 칸이 빠지지 않고 null 이다. 앱은 칸이 있다고 믿는다."""
        with self.settings(TOPIC_AUDIO_BUCKET={key: "" for key in BUCKET}):
            cards = self.call("get", f"{URL}{self.topic.pk}/").json()["cards"]
        self.assertEqual([("audio" in c, c["audio"]) for c in cards], [(True, None)] * 3)

    def test_rest_ends_on_time(self):
        """실패 뒤 30초 동안은 버킷을 안 부르고, 30초가 되면 다시 부른다. 실패를 캐시하지 않는다."""
        with mock.patch.object(audio.Bucket, "get", side_effect=TimeoutError) as get:
            with self.assertLogs("apps.concepts.audio", "ERROR"):
                self.assertEqual(self.client.get(self.url()).status_code, 503)
            self.clock += 29.99
            self.assertEqual(self.client.get(self.url()).status_code, 503)
        self.assertEqual(get.call_count, 1)
        self.clock += 0.01
        with mock.patch.object(audio.Bucket, "get", return_value=b"ID3") as get:
            res = self.client.get(self.url())
        self.assertEqual((res.status_code, res.content), (200, b"ID3"))
        get.assert_called_once()

    def test_kept_file_survives_a_later_failure(self):
        """받아 둔 파일은 다른 파일의 실패로 시작된 쉬는 동안에도, 쉬는 것이 끝난 뒤에도 그대로다."""
        with mock.patch.object(audio.Bucket, "get", return_value=b"one"):
            self.client.get(self.url(1))
        forbidden = urllib.error.HTTPError("u", 403, "Forbidden", {}, None)
        with mock.patch.object(audio.Bucket, "get", side_effect=forbidden) as get:
            with self.assertLogs("apps.concepts.audio", "ERROR"):
                self.assertEqual(self.client.get(self.url(2)).status_code, 503)
            self.assertEqual(self.client.get(self.url(1)).content, b"one")
            self.assertEqual(self.client.get(self.url(3)).status_code, 503)
            self.clock += audio.REST
            self.assertEqual(self.client.get(self.url(1)).content, b"one")
        self.assertEqual(get.call_count, 1)

    def test_404_then_bucket_down(self):
        """404 는 쉬지 않지만, 그 뒤 버킷이 멈추면 쉰다."""
        missing = urllib.error.HTTPError("u", 404, "Not Found", {}, None)
        with mock.patch.object(audio.Bucket, "get", side_effect=[missing, OSError("down")]) as get:
            with self.assertLogs("apps.concepts.audio", "ERROR"):
                self.client.get(self.url(1))
                self.client.get(self.url(2))
            self.assertEqual(self.client.get(self.url(3)).status_code, 503)
        self.assertEqual(get.call_count, 2)


@override_settings(TOPIC_AUDIO_BUCKET=BUCKET)
class AudioFetchThreadTest(SimpleTestCase):
    """같은 파일을 여러 스레드가 동시에 받는다. DB 없이 audio.fetch 만 부른다."""

    def setUp(self):
        audio._fetch.cache_clear()
        self.addCleanup(audio._fetch.cache_clear)
        patch = mock.patch.object(audio, "_rest_until", 0.0)
        patch.start()
        self.addCleanup(patch.stop)

    def run_threads(self, count: int = 8) -> list:
        results, gate = [None] * count, threading.Barrier(count)

        def work(i: int) -> None:
            gate.wait()
            try:
                results[i] = audio.fetch("topics/t/1-00000000.mp3")
            except Exception as exc:  # noqa: BLE001 - 어떤 예외도 새면 안 된다
                results[i] = exc

        threads = [threading.Thread(target=work, args=(i,)) for i in range(count)]
        for t in threads:
            t.start()
        for t in threads:
            t.join(10)
        return results

    def test_all_get_the_file_and_later_calls_use_the_cache(self):
        with mock.patch.object(audio.Bucket, "get", return_value=b"ID3") as get:
            self.assertEqual(self.run_threads(), [b"ID3"] * 8)
            calls = get.call_count
            audio.fetch("topics/t/1-00000000.mp3")
        self.assertGreaterEqual(calls, 1)
        self.assertEqual(get.call_count, calls)

    def test_failure_under_load_gives_none_not_exceptions(self):
        with (
            mock.patch.object(audio.Bucket, "get", side_effect=TimeoutError),
            self.assertLogs("apps.concepts.audio", "ERROR"),
        ):
            self.assertEqual(self.run_threads(), [None] * 8)
        self.assertGreater(audio._rest_until, 0)


def aws_example_bucket() -> audio.Bucket:
    """AWS 문서 SigV4 예제의 열쇠. 비밀값처럼 생긴 글자를 한 줄에 두지 않으려고 이어 붙인다."""
    bucket = audio.Bucket(
        "https://s3.amazonaws.com",
        "examplebucket",
        "AKIAIOSFODNN7" + "EXAMPLE",
        "wJalrXUtnFEMI/K7MDENG/bPxRfiCY" + "EXAMPLEKEY",
    )
    bucket.region = "us-east-1"
    return bucket


class BucketPutSignatureTest(SimpleTestCase):
    def test_matches_the_aws_put_example(self):
        """AWS 문서의 PUT Object 예제. $ 가 든 파일 이름의 인코딩과 본문 해시까지 맞는다."""
        body = b"Welcome to Amazon S3."
        extra = {
            "date": "Fri, 24 May 2013 00:00:00 GMT",
            "x-amz-storage-class": "REDUCED_REDUNDANCY",
        }
        with mock.patch.object(audio, "datetime", wraps=datetime) as clock:
            clock.now.return_value = datetime(2013, 5, 24, tzinfo=UTC)
            request = aws_example_bucket()._request("PUT", "test$file.text", body, extra)
        self.assertEqual(
            request.full_url, "https://examplebucket.s3.amazonaws.com/test%24file.text"
        )
        self.assertEqual(request.get_method(), "PUT")
        self.assertEqual(request.data, body)
        self.assertEqual(
            request.get_header("Authorization"),
            "AWS4-HMAC-SHA256 Credential=AKIAIOSFODNN7" "EXAMPLE/20130524/us-east-1/s3/aws4_request, "
            "SignedHeaders=date;host;x-amz-content-sha256;x-amz-date;x-amz-storage-class, "
            "Signature=98ad721746da40c64f1a55b78f14c238d841ea1380cd77a1b5971af0ece108bd",
        )

    def test_put_signs_the_content_type_it_sends(self):
        """올릴 때 보내는 Content-Type 이 서명에 들어 있다. 빠지면 버킷이 403 을 준다."""
        with mock.patch.object(audio.urllib.request, "urlopen") as urlopen:
            aws_example_bucket().put("topics/a/1-00000000.mp3", b"mp3", "audio/mpeg")
        request = urlopen.call_args.args[0]
        self.assertEqual(request.get_header("Content-type"), "audio/mpeg")
        self.assertIn("SignedHeaders=content-type;host;", request.get_header("Authorization"))
        self.assertEqual(urlopen.call_args.kwargs["timeout"], 30)


class AudioIndexFileTest(SimpleTestCase):
    """저장소의 audio.json 이 글 파일과 어긋나지 않는다. 자막만 바뀐 카드(지문 불일치)는 허용한다."""

    def test_index_matches_the_files(self):
        index = json.loads(audio.INDEX_PATH.read_text(encoding="utf-8"))
        files = {data["slug"]: data for data in schema.read_files().values()}
        matched = 0
        for slug, entries in index.items():
            with self.subTest(slug=slug):
                self.assertIn(slug, files)
                cards = files[slug]["cards"]
                self.assertLessEqual(len(entries), len(cards))
                for got, one in zip(entries, cards, strict=False):
                    if got is None:
                        continue
                    self.assertEqual(got["voice"], audio.voice_for(files[slug]["code"]))
                    self.assertRegex(got["digest"], r"^[0-9a-f]{8}$")
                    if got["digest"] != audio.digest(got["voice"], one):
                        continue
                    matched += 1
                    self.assertEqual(len(got["scenes"]), len(one["figure"]["scenes"]) + 1)
                    self.assertEqual(got["scenes"][0], 0.0)
                    self.assertEqual(got["scenes"], sorted(got["scenes"]))
        # 자막을 고친 카드는 어긋나도 되지만, 모두 어긋나면 지문 계산이 바뀐 것이다(MAKE 를 올렸으면
        # 소리를 다시 만들어 audio.json 을 같이 커밋한다). 그대로 두면 운영에서 소리가 모두 빠진다.
        if index:
            self.assertGreater(matched, 0)


class TopicAudioRunTest(WithFiles):
    """topic_audio 를 여러 번 돌린다. Azure 와 ffmpeg 는 흉내 내고 버킷은 put 만 본다."""

    CREDS = {
        "endpoint": "https://t3.x",
        "bucketName": "b",
        "accessKeyId": "i",
        "secretAccessKey": "s",
    }

    def setUp(self):
        super().setUp()
        work = tempfile.TemporaryDirectory()
        self.addCleanup(work.cleanup)
        self.work = Path(work.name)
        (self.work / "key.env").write_text("AZURE_SPEECH_KEY=k\nAZURE_SPEECH_REGION=koreacentral\n")
        for patch in (
            mock.patch.object(audio, "INDEX_PATH", self.work / "audio.json"),
            mock.patch.object(topic_audio.shutil, "which", return_value="ffmpeg"),
            mock.patch.object(topic_audio.Command, "_speak", return_value=b"\1\0" * 24000),
            mock.patch.object(topic_audio.Command, "_encode", return_value=b"mp3"),
        ):
            patch.start()
            self.addCleanup(patch.stop)
        audio.index.cache_clear()
        self.addCleanup(audio.index.cache_clear)

    def run_command(self, *codes, stdin=None, put=None, **options) -> mock.Mock:
        stdin = json.dumps(self.CREDS) if stdin is None else stdin
        put = put or mock.Mock()
        try:
            with (
                mock.patch("sys.stdin", StringIO(stdin)),
                mock.patch.object(audio.Bucket, "put", put),
            ):
                call_command(
                    "topic_audio",
                    *codes,
                    azure_env=str(self.work / "key.env"),
                    work=str(self.work),
                    stdout=StringIO(),
                    **options,
                )
        finally:
            audio.index.cache_clear()
        return put

    def saved(self) -> dict:
        return json.loads((self.work / "audio.json").read_text(encoding="utf-8"))

    def test_card_count_goes_down_then_up(self):
        """카드가 줄면 색인도 줄고, 다시 늘면 새 카드만 만든다."""
        self.write(topic(cards=[card(), card("boxes"), card("code"), card("graph"), card("table")]))
        self.assertEqual(self.run_command("B05").call_count, 5)
        five = self.saved()["tcp-vs-udp"]
        self.write(topic())
        self.assertEqual(self.run_command("B05").call_count, 0)
        self.assertEqual(self.saved()["tcp-vs-udp"], five[:3])
        self.write(topic(cards=[card(), card("boxes"), card("code"), card("graph")]))
        put = self.run_command("B05")
        self.assertEqual([c.args[0][:20] for c in put.call_args_list], ["topics/tcp-vs-udp/4-"])
        self.assertEqual(self.saved()["tcp-vs-udp"][3], five[3])

    def test_slug_change_makes_all_cards_again(self):
        """파일 이름을 바꾸면 버킷 주소가 달라지므로 카드를 모두 다시 올린다."""
        self.write(topic())
        self.run_command("B05")
        (self.folder / "tcp-vs-udp.json").unlink()
        self.write(topic(slug="tcp-and-udp"))
        put = self.run_command("B05")
        self.assertEqual(put.call_count, 3)
        self.assertTrue(
            all(c.args[0].startswith("topics/tcp-and-udp/") for c in put.call_args_list)
        )
        self.assertEqual(set(self.saved()), {"tcp-vs-udp", "tcp-and-udp"})

    def test_failure_partway_keeps_finished_topics(self):
        """둘째 주제를 올리다 실패해도 첫 주제는 적혀 있고, 다시 돌리면 남은 것만 올린다."""
        self.write(topic())
        self.write(topic("C05", "tree", title="트리"))

        def flaky(key, body, content_type):
            if key.startswith("topics/tree/2-"):
                raise urllib.error.URLError("down")

        with self.assertRaises(urllib.error.URLError):
            self.run_command("B05", "C05", put=mock.Mock(side_effect=flaky))
        self.assertEqual(list(self.saved()), ["tcp-vs-udp"])
        put = self.run_command("B05", "C05")
        self.assertEqual(put.call_count, 3)
        self.assertTrue(all(c.args[0].startswith("topics/tree/") for c in put.call_args_list))
        self.assertEqual(sorted(self.saved()), ["tcp-vs-udp", "tree"])

    def test_bad_stdin_stops_before_anything(self):
        """열쇠 JSON 이 비었거나 깨졌거나 칸이 빠졌으면 CommandError 이고 아무것도 안 올린다."""
        self.write(topic())
        good = {"endpoint": "https://t3.x", "bucketName": "b", "accessKeyId": "i", "secretAccessKey": "s"}
        wrong = [json.dumps(good | {name: value}) for name in good for value in (1, None, "")]
        for stdin in ("", "not json", "{}", '{"endpoint": "https://t3.x"}', "[]", "null", '"x"', *wrong):
            with self.subTest(stdin=stdin):
                put = mock.Mock()
                with self.assertRaisesMessage(CommandError, "버킷 열쇠"):
                    self.run_command("B05", stdin=stdin, put=put)
                put.assert_not_called()
                self.assertFalse((self.work / "audio.json").exists())

    def test_no_upload_leaves_index_and_bucket_alone(self):
        """--no-upload 는 표준 입력을 읽지 않고 audio.json 도 안 쓴다. mp3 는 남긴다."""
        self.write(topic())
        put = self.run_command("B05", stdin="not json", no_upload=True)
        put.assert_not_called()
        self.assertFalse((self.work / "audio.json").exists())
        self.assertEqual(len(list((self.work / "mp3").iterdir())), 3)

    def test_unknown_code_stops(self):
        self.write(topic())
        with self.assertRaisesMessage(CommandError, "Z99"):
            self.run_command("B05", "Z99")


class SpeakTest(SimpleTestCase):
    """topic_audio._speak. Azure 는 urlopen 을 흉내 내고 기다리는 시간은 재지 않는다."""

    def setUp(self):
        work = tempfile.TemporaryDirectory()
        self.addCleanup(work.cleanup)
        self.command = topic_audio.Command()
        self.command.url, self.command.key = "https://x.invalid/v1", "k"
        self.command.work = Path(work.name)
        (self.command.work / "scenes").mkdir()
        for name, target in (("sleep", topic_audio.time), ("urlopen", topic_audio.urllib.request)):
            patch = mock.patch.object(target, name)
            setattr(self, name, patch.start())
            self.addCleanup(patch.stop)

    def answer(self, *replies) -> None:
        """urlopen 이 차례로 낼 것. bytes 는 응답 본문, 정수는 그 코드의 HTTPError."""

        def make(reply):
            if isinstance(reply, tuple):
                code, wait = reply
                headers = {"Retry-After": wait} if wait is not None else {}
                return urllib.error.HTTPError("u", code, "x", headers, None)
            response = mock.MagicMock()
            response.__enter__.return_value.read.return_value = reply
            return response

        self.urlopen.side_effect = [make(r) for r in replies]

    @staticmethod
    def pcm(*samples: int) -> bytes:
        return topic_audio.array("h", samples).tobytes()

    def test_trims_silence_but_keeps_a_margin(self):
        pad = topic_audio.RATE // 20
        raw = self.pcm(*[0] * 3000, *[5000] * 10, *[0] * 6000)
        self.answer(raw)
        got = topic_audio.array("h", self.command._speak(audio.MALE, "자막"))
        self.assertEqual(len(got), pad + 10 + pad - 1)
        self.assertEqual(list(got[pad : pad + 10]), [5000] * 10)

    def test_quiet_is_silence(self):
        """문턱(300) 이하만 있으면 빈소리로 보고 멈춘다. 음수도 크기로 본다."""
        self.answer(self.pcm(300, -300, 0) * 100)
        with self.assertRaisesMessage(CommandError, "빈소리"):
            self.command._speak(audio.MALE, "자막")
        self.answer(self.pcm(0, -301, 0))
        self.assertEqual(
            topic_audio.array("h", self.command._speak(audio.MALE, "다른 자막"))[1], -301
        )

    def test_retry_after_values(self):
        """429 면 Retry-After 만큼, 숫자가 아니면 10초 기다렸다 다시 부른다."""
        for wait, slept in (
            ("2", 2),
            ("1.5", 10),
            ("Wed, 21 Oct 2015 07:28:00 GMT", 10),
            (None, 10),
        ):
            with self.subTest(wait=wait):
                self.sleep.reset_mock()
                self.answer((429, wait), self.pcm(1000))
                self.command._speak(audio.MALE, f"자막 {wait}")
                self.sleep.assert_called_once_with(slept)

    def test_gives_up_after_five_429s_and_on_other_errors(self):
        self.answer(*[(429, "0")] * 5)
        with self.assertRaisesMessage(CommandError, "429"):
            self.command._speak(audio.MALE, "자막")
        self.assertEqual(self.urlopen.call_count, 5)
        self.urlopen.reset_mock()
        self.answer((500, None))
        with self.assertRaisesMessage(CommandError, "500"):
            self.command._speak(audio.MALE, "다른 자막")
        self.assertEqual(self.urlopen.call_count, 1)

    def test_odd_byte_at_the_end_is_dropped(self):
        """16비트 소리인데 1바이트가 남아도 멈추지 않고 그 바이트만 버린다."""
        self.answer(self.pcm(1000, 2000) + b"\x10")
        self.assertEqual(list(topic_audio.array("h", self.command._speak(audio.MALE, "자막"))), [1000, 2000])

    def test_network_error_stops_with_a_message(self):
        """연결이 끊기거나 시간이 다 되면 다시 부르지 않고 CommandError 로 멈춘다."""
        for error in (urllib.error.URLError("down"), TimeoutError("slow")):
            with self.subTest(error=error):
                self.urlopen.reset_mock()
                self.urlopen.side_effect = error
                with self.assertRaisesMessage(CommandError, "닿지 못했습니다"):
                    self.command._speak(audio.MALE, f"자막 {error}")
                self.assertEqual(self.urlopen.call_count, 1)

    def test_saved_scene_is_not_asked_again(self):
        self.answer(self.pcm(1000))
        first = self.command._speak(audio.MALE, "자막")
        self.assertEqual(self.command._speak(audio.MALE, "자막"), first)
        self.assertEqual(self.urlopen.call_count, 1)

    def test_ssml_survives_markup_in_caption(self):
        """자막의 <, &, 따옴표가 SSML 을 깨지 않는다."""
        self.answer(self.pcm(1000))
        caption = "a < b && c > 'd' \"e\""
        self.command._speak(audio.FEMALE, caption)
        ssml = self.urlopen.call_args.args[0].data.decode()
        self.assertEqual("".join(ET.fromstring(ssml).itertext()), caption)


@override_settings(TOPIC_AUDIO_BUCKET=BUCKET)
class RealContentTest(TestCase):
    """저장소의 글 전부를 운영과 같은 명령으로 넣고 A 주제만 공개한 상태. 임시 폴더를 쓰지 않는다.

    글을 고치는 중이라 지문이 안 맞는 카드가 있을 수 있다. 기대값은 그때의 audio.json 과 글로 정한다.
    """

    def setUp(self):
        audio.index.cache_clear()
        self.addCleanup(audio.index.cache_clear)
        self.files = schema.read_files()
        public = sorted(d["code"] for d in self.files.values() if d["code"].startswith("A"))
        call_command("load_topics", stdout=StringIO())
        call_command("load_topics", *public, publish=True, stdout=StringIO())
        self.public = {d["slug"] for d in self.files.values() if d["code"] in public}
        self.topics = {t.slug: t for t in Topic.objects.all()}

    def test_only_published_topics_are_listed_and_opened(self):
        """검수 대기(B, C)는 목록에도 상세에도 없고, 공개한 주제는 모두 열린다."""
        self.assertTrue(self.public)
        self.assertLess(len(self.public), len(self.topics))
        listed = {row["slug"] for row in self.client.get(URL).json()}
        self.assertEqual(listed, self.public)
        for slug, one in self.topics.items():
            with self.subTest(slug=slug):
                got = self.client.get(f"{URL}{one.pk}/")
                self.assertEqual(got.status_code, 200 if slug in self.public else 404)

    def test_matching_cards_get_sound_and_hidden_topics_do_not(self):
        """지문이 맞는 카드만 audio 가 붙고 그 주소가 열린다. 검수 대기 주제의 소리는 지문이 맞아도 404."""
        index = audio.index()
        with_sound = 0
        with mock.patch.object(audio, "fetch", return_value=b"ID3") as fetch:
            for slug in sorted(self.public):
                cards = self.client.get(f"{URL}{self.topics[slug].pk}/").json()["cards"]
                entries = index.get(slug) or []
                self.assertEqual(len(cards), len(self.files[slug]["cards"]), slug)
                for number, (got, one) in enumerate(zip(cards, self.files[slug]["cards"]), 1):
                    with self.subTest(slug=slug, card=number):
                        e = entries[number - 1] if number <= len(entries) else None
                        if not e or e["digest"] != audio.digest(e["voice"], one):
                            self.assertIsNone(got["audio"])
                            continue
                        with_sound += 1
                        self.assertEqual(got["audio"]["scenes"], e["scenes"])
                        response = self.client.get(got["audio"]["url"])
                        self.assertEqual(response.status_code, 200)
                        self.assertEqual(response["Content-Type"], "audio/mpeg")
            self.assertGreater(with_sound, 0)
            fetch.reset_mock()
            hidden = 0
            for slug in sorted(set(index) - self.public):
                one = self.files[slug]["cards"][0]
                e = index[slug][0]
                if e is None or e["digest"] != audio.digest(e["voice"], one):
                    continue
                with self.subTest(hidden=slug):
                    url = f"{AUDIO}/{slug}/1-{e['digest']}.mp3"
                    self.assertEqual(self.client.get(url).status_code, 404)
                    hidden += 1
            self.assertGreater(hidden, 0)
            fetch.assert_not_called()
