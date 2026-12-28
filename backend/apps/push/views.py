"""앱이 공부 알림을 켜고 끄는 API. 이 요청을 보낸 폰(로그인 하나)의 설정만 다룬다."""

from __future__ import annotations

from django.db import transaction
from rest_framework import serializers, status
from rest_framework.exceptions import PermissionDenied
from rest_framework.permissions import IsAuthenticated
from rest_framework.request import Request
from rest_framework.response import Response
from rest_framework.views import APIView

from apps.accounts.models import LoginToken, User

from .models import FIRST_HOUR, LAST_HOUR, PushDevice


class TokenSerializer(serializers.Serializer):
    token = serializers.CharField(max_length=512)


class SettingSerializer(TokenSerializer):
    hour = serializers.IntegerField(min_value=FIRST_HOUR, max_value=LAST_HOUR)


def _device(request: Request) -> str:
    """이 요청의 로그인(LoginToken.device).

    관리자 화면 세션으로 부르면 토큰이 없다. 알림을 받을 폰이 없으니 거절한다.
    """
    if not isinstance(request.auth, LoginToken):
        raise PermissionDenied("앱에서만 쓸 수 있습니다.")
    return request.auth.device


def _save_token(user: User, device: str, token: str, hour: int | None = None) -> None:
    """이 로그인의 줄에 토큰을 적는다. hour 를 주면 켜거나 시각을 바꾸고, 안 주면 있는 줄의 토큰만
    바꾼다. 같은 토큰을 가진 다른 줄은 지운다.

    한 폰에서 로그아웃하고 다른 계정으로 로그인하면 FCM 토큰은 그대로다. 앞 계정의 줄은
    매시 정리 때 지워지지만 그 전에 새 계정이 알림을 켜면 unique 에 걸린다. 그 폰의 알림은
    지금 로그인한 계정이 받는 것이 맞으므로 앞 줄을 지운다.
    """
    with transaction.atomic():
        PushDevice.objects.filter(token=token).exclude(user=user, device=device).delete()
        if hour is None:
            PushDevice.objects.filter(user=user, device=device).update(token=token)
        else:
            PushDevice.objects.update_or_create(
                user=user, device=device, defaults={"token": token, "hour": hour}
            )


class PushView(APIView):
    """GET: 이 폰의 알림 시각(꺼져 있으면 null). PUT: 켜거나 시각을 바꾼다. DELETE: 끈다."""

    permission_classes = [IsAuthenticated]

    def get(self, request: Request) -> Response:
        row = PushDevice.objects.filter(user=request.user, device=_device(request)).first()
        return Response({"hour": row.hour if row else None})

    def put(self, request: Request) -> Response:
        device = _device(request)
        data = SettingSerializer(data=request.data)
        data.is_valid(raise_exception=True)
        _save_token(
            request.user, device, data.validated_data["token"], hour=data.validated_data["hour"]
        )
        return Response({"hour": data.validated_data["hour"]})

    def delete(self, request: Request) -> Response:
        PushDevice.objects.filter(user=request.user, device=_device(request)).delete()
        return Response(status=status.HTTP_204_NO_CONTENT)


class PushTokenView(APIView):
    """PUT: FCM 토큰만 새로 적는다. 앱이 켤 때마다 부른다. 알림이 꺼져 있으면 아무 일도 없다.

    받을 시각을 돌려준다. null 이면 이 로그인의 줄이 없다는 뜻이다. 그 폰에서 비밀번호를 바꿔 로그인이
    새로 됐거나, FCM 이 토큰을 바꿔 옛 토큰의 줄이 지워졌으면 그렇다. 앱은 로그아웃하지 않았으면
    기억해 둔 시각으로 다시 켠다(앱 저장소 PushSetting.refresh).

    FCM 토큰은 앱을 다시 깔거나 데이터를 지우면 바뀌고, 그 밖에도 FCM 이 가끔 바꾼다. 켤 때마다
    지금 값을 적어 두면 옛 토큰으로 보내다 실패하는 일이 줄어든다(Firebase 의 토큰 관리 권장).
    """

    permission_classes = [IsAuthenticated]

    def put(self, request: Request) -> Response:
        device = _device(request)
        data = TokenSerializer(data=request.data)
        data.is_valid(raise_exception=True)
        row = PushDevice.objects.filter(user=request.user, device=device).first()
        if row is None:
            return Response({"hour": None})
        _save_token(request.user, device, data.validated_data["token"])
        return Response({"hour": row.hour})
