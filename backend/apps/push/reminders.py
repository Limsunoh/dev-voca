"""누구에게 어떤 공부 알림을 보낼지 고르고 보낸다. send_reminders 명령이 매시 정각에 부른다.

하루에 두 번까지 간다.

- 고른 시각: 그날 상황에 맞는 문구 하나. 연속 기록이 걸려 있으면 그것, 일일공부를 안
  끝냈으면 그것, 다 했는데 복습이 한 판(20개) 이상 쌓였으면 그것이다. 해당이 없으면 안 보낸다.
- 22시: 고른 시각이 22시보다 이르고, 연속 기록이 걸려 있는데 아직 안 했으면 한 번 더.

"연속" 은 꾸준함 순위표와 같은 "점수가 남은 날"(DailyScore.total > 0)이 어제까지 며칠
이어졌나다. 앱 화면에는 아직 이 숫자가 없고 알림 문구에만 나온다.
"""

from __future__ import annotations

from collections import Counter
from dataclasses import dataclass
from datetime import date, datetime, timedelta

from django.db.models import Exists, OuterRef, QuerySet
from django.utils import timezone

from apps.accounts.models import LoginToken
from apps.learning import calendar_kst, review
from apps.learning.models import DailyScore, DailyStudy

from . import fcm
from .models import PushDevice

RESCUE_HOUR = 22
# 이틀부터 "연속" 이라 부른다. 하루는 그냥 어제 한 것이다.
STREAK_MIN = 2
# ponytail: 연속을 세려고 사람마다 이만큼의 날을 읽는다. 400일 넘게 이어지면 400 에서 멈춘다.
STREAK_LOOKBACK_DAYS = 400


@dataclass(frozen=True)
class Note:
    title: str
    body: str


def note_for(user_id: int, today: date) -> Note | None:
    """고른 시각에 보낼 문구. 보낼 것이 없으면 None."""
    scored_today, streak = _streak(user_id, today)
    if streak >= STREAK_MIN and not scored_today:
        return Note(
            f"{streak}일 연속 공부 중",
            "오늘도 일일공부나 한 판으로 점수를 얻으면 연속 기록이 이어집니다.",
        )
    finished = DailyStudy.objects.filter(
        user_id=user_id, day=today, finished_at__isnull=False
    ).exists()
    if not finished:
        return Note("오늘의 일일공부", "오늘 일일공부를 아직 끝내지 않았습니다.")
    due = review.count_due(user_id)
    if due >= review.ROUND_SIZE:
        return Note("복습", f"복습할 단어·문장이 {due}개 쌓였습니다.")
    return None


def rescue_for(user_id: int, today: date) -> Note | None:
    """22시에 한 번 더 보낼 문구. 연속 기록이 걸려 있고 오늘 아직 안 했을 때만."""
    scored_today, streak = _streak(user_id, today)
    if streak < STREAK_MIN or scored_today:
        return None
    return Note(
        "연속 기록이 곧 끊깁니다",
        f"{streak}일 연속 기록입니다. 자정 전에 일일공부나 한 판으로 점수를 얻으면 이어집니다.",
    )


def _streak(user_id: int, today: date) -> tuple[bool, int]:
    """(오늘 점수가 남았나, 어제까지 점수가 남은 날이 며칠 이어졌나).

    DailyScore.total 을 그대로 쓴다. 순위표의 SQL 식(leaderboards._DAY_TOTAL)과 같은 규칙이고,
    한 사람의 날 몇백 개라 파이썬으로 세도 된다.
    """
    rows = DailyScore.objects.filter(
        user_id=user_id,
        day__gte=today - timedelta(days=STREAK_LOOKBACK_DAYS),
        day__lte=today,
    )
    scored = {row.day for row in rows if row.total > 0}

    streak = 0
    day = today - timedelta(days=1)
    while day in scored:
        streak += 1
        day -= timedelta(days=1)
    return today in scored, streak


def live_devices(moment: datetime) -> QuerySet[PushDevice]:
    """그 로그인의 토큰이 아직 살아 있는 기기. 로그아웃했거나 30일 안 쓴 로그인은 빠진다."""
    return PushDevice.objects.filter(Exists(_live_tokens(moment)))


def sweep(moment: datetime) -> int:
    """로그인이 끝난 기기의 줄을 지운다. 처리방침 3절의 "매시 정각에 하는 정리" 가 이것이다.

    발송과 따로 둔다. FCM 열쇠가 틀리거나 구글에 못 닿아 보내지 못하는 시각에도 지우기는 돈다.
    """
    deleted, _ = PushDevice.objects.exclude(Exists(_live_tokens(moment))).delete()
    return deleted


def _live_tokens(moment: datetime) -> QuerySet[LoginToken]:
    # 정지한 계정(is_active=False)은 인증에서 막혀 앱이 알림을 끄지도 못한다. 보내지도 않는다.
    return LoginToken.objects.filter(
        user_id=OuterRef("user_id"),
        device=OuterRef("device"),
        created__gte=moment - LoginToken.LIFETIME,
        user__is_active=True,
    )


def targets(moment: datetime) -> tuple[QuerySet[PushDevice], QuerySet[PushDevice]]:
    """이 시각에 고른 시각 알림을 받을 기기와 22시 연속 알림 후보. 미리 보기와 발송이 같이 쓴다."""
    hour = calendar_kst.to_kst(moment).hour
    devices = live_devices(moment)
    rescue = devices.filter(hour__lt=RESCUE_HOUR) if hour == RESCUE_HOUR else devices.none()
    return devices.filter(hour=hour), rescue


def send_due(sender: fcm.Sender, now: datetime | None = None) -> Counter:
    """지금 시각에 보낼 알림을 보낸다. 건수를 돌려준다(sent, gone, failed, skipped)."""
    moment = now or timezone.now()
    today = calendar_kst.to_kst(moment).date()
    counts: Counter = Counter()

    due, rescue = targets(moment)
    jobs = [(row, note_for, "reminded_on") for row in due]
    jobs += [(row, rescue_for, "rescued_on") for row in rescue]

    for row, pick, done_field in jobs:
        # 처리한 날을 먼저 적고, 적은 쪽만 보낸다. 같은 시각에 명령이 두 번 돌아도 한 번만 간다.
        claimed = (
            PushDevice.objects.filter(pk=row.pk)
            .exclude(**{done_field: today})
            .update(**{done_field: today})
        )
        if not claimed:
            continue
        note = pick(row.user_id, today)
        if note is None:
            counts["skipped"] += 1
            continue
        result = sender.send(row.token, note.title, note.body)
        if result == fcm.GONE:
            # 보내는 사이 앱이 새 토큰을 적었으면 그 줄은 살린다.
            PushDevice.objects.filter(pk=row.pk, token=row.token).delete()
        counts[result] += 1
    return counts
