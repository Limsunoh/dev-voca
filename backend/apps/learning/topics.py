"""개념 주제를 어디까지 봤는지, 그리고 일일공부 끝에 무슨 주제를 낼지.

주제의 글은 apps.concepts 에 있다. 여기는 사람마다 다른 것만 다룬다.
"""

from __future__ import annotations

from datetime import date

from django.utils import timezone

from apps.concepts.models import Topic

from .models import DailyStudy, TopicProgress


def pick(user_id: int, count: int) -> list[int]:
    """일일공부 끝에 낼 주제 번호. 공개된 주제가 모자라면 있는 만큼만 준다.

    일일공부에 한 번 나온 주제는 공개된 주제가 모두 한 번씩 나올 때까지 다시 안 낸다.
    끝까지 안 봤어도 나온 것으로 센다(보다 만 것은 익히기에서 잇는다). 안 나온 것이
    먼저고, 다 나왔으면 나온 지 오래된 것부터다.

    아직 안 나온 것끼리는 익히기에서 보다 만 것(최근에 본 것부터), 안 본 것(배우는 순서),
    다 본 것(마친 지 오래된 것부터) 순이다. 나온 것끼리는 나온 때만으로 갈린다.
    """
    seen = {p.topic_id: p for p in TopicProgress.objects.filter(user_id=user_id)}
    # 마지막으로 나온 (날, 그날 목록의 자리). 30분 과정에서 한 바퀴가 그날 둘 사이에서
    # 끝나면, 날만으로는 앞 바퀴의 끝과 새 바퀴의 처음을 가르지 못해 한 주제가 또 나온다.
    # 예: 그날 [3, 1] 이면 3 은 앞 바퀴의 끝, 1 은 새 바퀴의 처음이다. 아래 정렬이 안 나온
    # 것을 늘 앞에 놓으므로 자리가 뒤일수록 늦게 나온 것이다. 그 정렬을 바꾸면 여기도 본다.
    # ponytail: 그 사람의 일일공부를 날마다 한 줄씩 모두 읽는다. 한 해 365줄이라 괜찮다.
    shown: dict[int, tuple[date, int]] = {}
    for day, ids in DailyStudy.objects.filter(user_id=user_id).values_list("day", "topics_shown"):
        for place, topic_id in enumerate(ids):
            shown[topic_id] = max((day, place), shown.get(topic_id, (day, place)))

    def rank(topic_id: int) -> tuple[tuple[date, int], int, float]:
        last_shown = shown.get(topic_id, (date.min, 0))
        progress = seen.get(topic_id)
        if progress is None:
            return last_shown, 1, 0.0
        if progress.done_at is None:
            return last_shown, 0, -progress.updated_at.timestamp()
        return last_shown, 2, progress.done_at.timestamp()

    # 정렬이 안정적이라 안 본 것끼리는 배우는 순서(Topic.Meta.ordering)가 그대로 남는다.
    # ponytail: 공개 주제의 번호를 모두 읽는다. 수백 개라 괜찮다. 수천 개가 되면 쿼리로 고른다.
    ids = Topic.objects.visible().values_list("pk", flat=True)
    return sorted(ids, key=rank)[:count]


def rewind(user_id: int, topic_ids: list[int]) -> None:
    """전에 끝까지 본 주제를 첫 카드로 돌린다. 다시 낼 때 한 번만 부른다.

    그 뒤로는 본 카드가 다시 쌓이므로, 보다가 앱이 꺼져도 그 자리에서 이어진다.
    """
    TopicProgress.objects.filter(
        user_id=user_id, topic_id__in=topic_ids, done_at__isnull=False
    ).update(card=0)


def rows(user_id: int, topic_ids: list[int]) -> list[dict]:
    """일일공부 화면이 그릴 주제 목록. 그 사이 비공개가 된 주제는 빠진다."""
    if not topic_ids:
        return []
    cards = dict(
        TopicProgress.objects.filter(
            user_id=user_id, topic_id__in=topic_ids
        ).values_list("topic_id", "card")
    )
    found = Topic.objects.visible().only("title", "card_count").in_bulk(topic_ids)
    return [
        {
            "id": pk,
            "title": found[pk].title,
            "card_count": found[pk].card_count,
            # 이어서 볼 카드(0 부터). 본 뒤에 글이 짧아졌으면 마지막 카드다.
            "card": min(cards.get(pk, 0), found[pk].card_count - 1),
        }
        for pk in topic_ids
        if pk in found
    ]


def save_place(user_id: int, topic: Topic, card: int, done: bool) -> TopicProgress:
    """본 카드를 적는다. done 이 아니어도 전에 마친 기록은 지우지 않는다.

    마친 주제를 다시 넘겨 볼 때마다 "마침" 이 풀리면 일일공부가 그 주제를 또 고른다.
    """
    values = {"card": min(card, topic.card_count - 1)}
    if done:
        values["done_at"] = timezone.now()
    progress, _created = TopicProgress.objects.update_or_create(
        user_id=user_id, topic=topic, defaults=values
    )
    # 이미 있던 기록은 주제를 모른 채 온다. 응답을 만들 때 글 전체를 다시 읽지 않게 한다.
    progress.topic = topic
    return progress
