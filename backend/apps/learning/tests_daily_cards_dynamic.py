"""방금 뽑은 묶음을 판 객체에 붙여 다시 읽지 않는 것(_draw_chunk 의 _drawn, learn_targets)의 경계.

지킬 것 둘:

    - 응답의 카드(learning)는 늘 저장된 묶음(learned_ids 의 그 구간)과 같다. 저장된 목록이 Admin
      저장 따위로 어긋나 있으면 방금 뽑은 단어와 저장된 구간이 다르다. 그때는 붙여 둔 것을 쓰지
      않고 저장된 구간을 읽어야 한다. 문제는 저장된 구간에서 나가기 때문이다.
    - 검수가 취소된 단어는 카드로 나가지 않는다. 붙여 두는 것은 한 요청 안에서뿐이라, 다음 요청은
      DB 에서 visible() 로 다시 읽는다.
"""

from __future__ import annotations

from unittest import mock

from apps.vocab.models import Word

from . import calendar_kst, daily_study
from .models import DailyPreview, DailyStudy
from .tests_daily_draw_dynamic import _StudyCase, answer_through_http, chunk_ids
from .tests_daily_learn_http import answer_id_of
from .tests_daily_study import START_URL


def ignores_saved_ids(study: DailyStudy) -> list[Word]:
    """사보타주용 learn_targets. 묶음 id 를 맞춰 보지 않고 붙여 둔 단어를 그대로 준다."""
    ids = daily_study._study_scope(study)
    if not ids:
        return []
    drawn = getattr(study, "_drawn", None)
    return list(drawn[1]) if drawn is not None else daily_study._words_in_order(ids)


def card_ids(data: dict) -> list[int]:
    return [c["id"] for c in data["learning"]]


class MisalignedSavedListTest(_StudyCase):
    """저장된 learned_ids 의 길이가 묶음 수와 안 맞는 판. 방금 뽑은 단어와 저장된 구간이 다르다."""

    def spare_id(self, study: DailyStudy) -> int:
        return (
            Word.objects.visible().exclude(pk__in=study.learned_ids).values_list("pk", flat=True)[0]
        )

    def test_boundary_answer_cards_follow_the_saved_list_when_it_is_longer(self):
        token = self.start()["token"]
        token = answer_through_http(self.client, token, answer_id_of(token))["token"]
        study = self.study()
        DailyStudy.objects.filter(pk=study.pk).update(
            learned_ids=[*study.learned_ids, self.spare_id(study)]
        )

        data = answer_through_http(self.client, token, answer_id_of(token))

        saved = self.study()
        self.assertEqual(len(saved.learned_ids), 5)
        self.assertEqual(card_ids(data), chunk_ids(saved, 1), "카드가 저장된 묶음과 다르다")

    def test_get_cards_follow_the_saved_list_when_it_is_shorter(self):
        """GET 이 뽑는 길(뽑기가 빠진 판). 저장된 목록이 짧으면 구간이 한 칸 당겨진다."""
        self.start()
        study = self.study()
        DailyStudy.objects.filter(pk=study.pk).update(
            answered=2, step=2, question=None, learned_ids=study.learned_ids[:1]
        )

        data = self.client.get(START_URL).json()

        saved = self.study()
        self.assertEqual(saved.issued_chunks, 2)
        self.assertEqual(len(saved.learned_ids), 3)
        self.assertEqual(card_ids(data), chunk_ids(saved, 1))

    def test_the_id_check_is_what_keeps_them_together(self):
        """사보타주. 묶음 id 를 맞춰 보지 않으면 위 시험이 실패해야 한다."""
        with mock.patch.object(daily_study, "learn_targets", side_effect=ignores_saved_ids):
            with self.assertRaises(AssertionError):
                self.test_boundary_answer_cards_follow_the_saved_list_when_it_is_longer()


class ReviewGateTest(_StudyCase):
    """검수 안 된 단어가 카드로 나가는가."""

    def setUp(self):
        super().setUp()
        # 안 본 단어 후보에 검수 안 된 것을 잔뜩 섞는다. 걸러지지 않으면 거의 반드시 뽑힌다.
        Word.objects.bulk_create(
            Word(term=f"hidden{i}", meaning="숨김", description="검수 전", is_reviewed=False)
            for i in range(300)
        )
        self.hidden = set(Word.objects.filter(is_reviewed=False).values_list("pk", flat=True))

    def assert_cards_ok(self, data: dict, where: str) -> None:
        ids = card_ids(data)
        self.assertFalse(set(ids) & self.hidden, f"{where}: 검수 안 된 단어가 카드로 나갔다")
        if ids:
            saved = self.study()
            self.assertEqual(ids, chunk_ids(saved, saved.answered // saved.chunk_size), where)

    def test_whole_short_study_never_shows_unreviewed_cards(self):
        """시작부터 끝까지 답하고, 답마다 GET 을 섞는다. 카드는 늘 저장된 묶음이고 검수된 것뿐이다."""
        data = self.start()
        self.assert_cards_ok(data, "시작")
        token = data["token"]
        seen_cards = 0
        while token:
            data = answer_through_http(self.client, token, answer_id_of(token))
            self.assert_cards_ok(data, f"답 {self.study().answered}")
            seen_cards += len(data["learning"])
            token = data["token"]
            if token:
                state = self.client.get(START_URL).json()
                self.assert_cards_ok(state, f"GET {self.study().answered}")
        self.assertEqual(seen_cards, 6, "경계 답 셋이 카드를 싣지 않았다")
        self.assertTrue(self.study().is_done)

    def test_preview_word_unreviewed_before_start_is_not_a_card(self):
        """미리 뽑아 둔 첫 묶음의 단어가 시작 전에 검수 취소되면 시작 카드에 없다."""
        visible = list(Word.objects.visible().values_list("pk", flat=True)[:2])
        DailyPreview.objects.create(user=self.user, day=calendar_kst.today(), word_ids=visible)
        Word.objects.filter(pk=visible[0]).update(is_reviewed=False)
        self.hidden.add(visible[0])

        data = self.start()

        self.assert_cards_ok(data, "시작")
        self.assertEqual(len(data["learning"]), 2)
        self.assertIn(visible[1], card_ids(data))

    def test_word_unreviewed_after_the_draw_is_gone_on_the_next_request(self):
        """경계 답이 뽑은 뒤 검수가 취소되면, 다음 GET 의 카드에서 빠진다. 붙여 둔 것은 그 요청뿐이다."""
        token = self.start()["token"]
        token = answer_through_http(self.client, token, answer_id_of(token))["token"]
        drawn = card_ids(answer_through_http(self.client, token, answer_id_of(token)))
        self.assertEqual(len(drawn), 2)
        Word.objects.filter(pk=drawn[0]).update(is_reviewed=False)

        state = self.client.get(START_URL).json()

        self.assertEqual(card_ids(state), drawn[1:])

    def test_visible_filter_is_what_drops_it(self):
        """사보타주. 다시 읽을 때 visible() 을 빼면 위 시험이 실패해야 한다."""

        def no_gate(ids):
            found = {w.pk: w for w in Word.objects.filter(pk__in=ids)}
            return [found[pk] for pk in ids if pk in found]

        with mock.patch.object(daily_study, "_words_in_order", side_effect=no_gate):
            with self.assertRaises(AssertionError):
                self.test_word_unreviewed_after_the_draw_is_gone_on_the_next_request()
