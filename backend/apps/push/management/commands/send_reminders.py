"""매시 정각에 돌리는 공부 알림.

사용:
    python manage.py send_reminders            # 지금 보낼 대상만 센다
    python manage.py send_reminders --apply    # 실제로 보낸다

기본이 세기만 하는 이유: 사람 폰에 가는 알림은 되돌릴 수 없다. 시험 삼아 돌리다 옵션을
빠뜨리면 아무 일도 안 일어나는 쪽이 낫다. 등록 방법은 DEPLOY.md "공부 알림".
"""

from __future__ import annotations

import logging

from django.core.management.base import BaseCommand, CommandError, CommandParser
from django.utils import timezone

from apps.learning import calendar_kst
from apps.push import fcm, reminders

logger = logging.getLogger(__name__)


class Command(BaseCommand):
    help = "이 시각에 받기로 한 폰에 공부 알림을 보낸다. --apply 없이는 세기만 한다."

    def add_arguments(self, parser: CommandParser) -> None:
        parser.add_argument("--apply", action="store_true", help="실제로 보낸다")

    def execute(self, *args, **options):
        # daily_cleanup 과 같은 이유다. CommandError 는 Sentry 가 처리 안 된 예외로 못 잡으므로
        # 오류 기록으로 한 번 남긴다(config/sentry.py).
        try:
            return super().execute(*args, **options)
        except CommandError:
            logger.error("공부 알림 실패", exc_info=True)
            raise

    def handle(self, *args, **options) -> None:
        now = timezone.now()
        if not options["apply"]:
            due, evening = reminders.targets(now)
            self.stdout.write(
                f"[미리 보기] {calendar_kst.to_kst(now).hour}시 후보 {due.count()}대, "
                f"22시 저녁 알림 후보 {evening.count()}대"
            )
            return
        swept = reminders.sweep(now)
        try:
            with fcm.Sender() as sender:
                counts = reminders.send_due(sender, now)
        except fcm.FcmUnavailable as exc:
            raise CommandError(f"{exc}. 다음 시각에 다시 돈다.") from exc
        except (fcm.FcmNotConfigured, fcm.FcmAuthError) as exc:
            raise CommandError(
                f"{exc}. DEPLOY.md 의 '공부 알림' 대로 FCM_SERVICE_ACCOUNT_JSON 을 확인한다."
            ) from exc
        self.stdout.write(
            f"보냄 {counts['sent']}, 건너뜀 {counts['skipped']}, 실패 {counts['failed']}, "
            f"지운 토큰 {counts['gone']}, 로그인 끝난 기기 {swept}"
        )
        # 둘 이상 실패하고 하나도 못 보냈으면 오류로 끝낸다. 실패는 경고로만 남아 Sentry 로 가지 않는데,
        # 보내는 내용이 틀렸거나 FCM 이 계속 막으면 그날 알림이 전부 조용히 사라진다. 하나는 넘긴다. 켠
        # 폰이 적은 동안 시각마다 대상이 한두 대라, 일시 장애나 망가진 토큰 하나로 매번 울린다.
        if counts["failed"] >= 2 and not counts["sent"]:
            raise CommandError(
                f"알림 {counts['failed']}건을 하나도 보내지 못했다. 경고 로그의 FCM 오류 코드를 보고, "
                "401·403 이면 DEPLOY.md 의 '공부 알림' 대로 FCM_SERVICE_ACCOUNT_JSON 을 확인한다."
            )
