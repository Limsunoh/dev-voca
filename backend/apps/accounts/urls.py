from django.urls import path

from .views import (
    AvatarPhotoFileView,
    AvatarPhotoView,
    EmailChangeConfirmView,
    EmailChangeRequestView,
    GoogleLoginView,
    LoginView,
    LogoutView,
    MeView,
    PasswordChangeView,
    PasswordResetConfirmView,
    PasswordResetRequestView,
    SignUpView,
    TokenRenewView,
)

app_name = "accounts"

urlpatterns = [
    path("signup/", SignUpView.as_view(), name="signup"),
    path("login/", LoginView.as_view(), name="login"),
    path("google/", GoogleLoginView.as_view(), name="google"),
    path("logout/", LogoutView.as_view(), name="logout"),
    # 로그인 이어 가기. 화면 서버(frontend/src/proxy.ts)가 하루에 한 번쯤 부른다.
    path("token/renew/", TokenRenewView.as_view(), name="token-renew"),
    path("me/", MeView.as_view(), name="me"),
    path(
        "email-change/",
        EmailChangeRequestView.as_view(),
        name="email-change",
    ),
    path(
        "email-change/confirm/",
        EmailChangeConfirmView.as_view(),
        name="email-change-confirm",
    ),
    path("password/", PasswordChangeView.as_view(), name="password"),
    # 비밀번호 재설정. 로그인 없이 부른다. Android 앱 로그인 화면이 쓴다(웹 화면은 없다).
    path("password-reset/", PasswordResetRequestView.as_view(), name="password-reset"),
    path(
        "password-reset/confirm/",
        PasswordResetConfirmView.as_view(),
        name="password-reset-confirm",
    ),
    path("photo/", AvatarPhotoView.as_view(), name="photo"),
    # 그림을 그대로 내려주는 자리. 위의 photo/ 와 달리 로그인이 필요 없다
    # (순위표가 남의 아바타를 그린다).
    # <uuid:> 라 형식이 안 맞는 값은 여기까지 오지도 않는다(404).
    path(
        "photo/<uuid:key>/",
        AvatarPhotoFileView.as_view(),
        name="photo-file",
    ),
]
