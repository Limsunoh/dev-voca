"""개념 글의 경계와 남용. 기본 동작은 tests.py 가 본다."""

from __future__ import annotations

import copy

from django.contrib.auth import get_user_model
from django.core.management import CommandError
from django.test import SimpleTestCase

from apps.accounts.tests import PASSWORD
from apps.vocab.models import Word

from . import schema
from .models import Topic
from .tests import URL, WithFiles, card, topic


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
        self.assertEqual(schema.problems(data), ["카드 3 그림 장면 3 에서 칸 m1 에 타일이 2개 겹침"])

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
