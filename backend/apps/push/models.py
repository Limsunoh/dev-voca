from __future__ import annotations

from django.conf import settings
from django.db import models
from django.db.models import Q

# 고를 수 있는 시각(한국 시간, 시). 새벽에 "오늘 공부" 를 알리면 막 시작한 날을 두고
# 말하게 되어 뜻이 이상해진다.
FIRST_HOUR = 6
LAST_HOUR = 23


class PushDevice(models.Model):
    """공부 알림을 켠 로그인 하나. 폰 하나에 한 줄이다.

    로그인 토큰 행이 아니라 그 로그인의 device 값에 묶는다. 토큰은 쓰는 동안 하루마다
    새 행으로 바뀌지만(LoginToken.renew) device 는 로그아웃할 때까지 그대로다. 이메일
    변경 링크가 같은 이유로 device 에 묶여 있다(accounts.views._link_device).

    FK 가 아니라서 로그아웃해도 이 줄이 바로 지워지지는 않는다. 보내는 쪽
    (reminders.send_due)이 살아 있는 토큰이 남은 줄에만 보내고, 매시 정각에 토큰이 하나도
    안 남은 줄을 지운다. 처리방침 3절의 "매시 정각에 하는 정리" 가 이 동작이다.

    받을 시각을 계정이 아니라 폰마다 두는 이유: 알림을 받는 것은 폰이다. 폰 둘에 로그인한
    사람이 한쪽에서 끄면 그 폰만 꺼지는 것이 자연스럽다.
    """

    user = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        related_name="push_devices",
        verbose_name="사용자",
    )
    # LoginToken.device 와 같은 값이다.
    device = models.CharField("로그인", max_length=64)
    # FCM 이 앱 설치마다 내주는 주소. 길이는 정해져 있지 않아 넉넉히 둔다.
    token = models.CharField("FCM 토큰", max_length=512, unique=True)
    hour = models.PositiveSmallIntegerField("받을 시각(시)")

    # 그 시각 알림을 마지막으로 처리한 날(한국 날짜). 크론이 같은 시각에 두 번 돌아도
    # 한 번만 보내고, 시각을 늦춰도 그날 두 번 받지 않는다.
    reminded_on = models.DateField("시각 알림 처리한 날", null=True, blank=True)
    # 22시 저녁 알림(연속 기록·복습)을 마지막으로 처리한 날. 처음엔 연속 알림만 있어 이름이 rescued 다.
    rescued_on = models.DateField("연속 알림 처리한 날", null=True, blank=True)

    created_at = models.DateTimeField("만든 때", auto_now_add=True)
    updated_at = models.DateTimeField("고친 때", auto_now=True)

    class Meta:
        verbose_name = "알림 기기"
        verbose_name_plural = "알림 기기"
        constraints = [
            models.UniqueConstraint(
                fields=["user", "device"], name="push_pushdevice_user_device_unique"
            ),
            models.CheckConstraint(
                condition=Q(hour__gte=FIRST_HOUR, hour__lte=LAST_HOUR),
                name="push_pushdevice_hour_range",
            ),
        ]
        indexes = [models.Index(fields=["hour"])]

    def __str__(self) -> str:
        return f"{self.user_id} {self.hour}시"
