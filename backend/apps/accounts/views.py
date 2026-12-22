"""계정 API.

토큰을 응답 본문으로 돌려준다. 이 토큰은 브라우저가 아니라 Next 서버가
받아 httpOnly 쿠키에 넣는다. 브라우저 자바스크립트가 토큰을 읽을 수 없어야
XSS 하나로 계정을 빼앗기지 않는다.

그래서 이 API 는 브라우저가 직접 부르지 않는다. 단어·문장·문제풀기와 같은
경로(Next 중계)를 쓴다.
"""

from __future__ import annotations

import logging
import math
import uuid

from config.exceptions import wait_text
from django.conf import settings
from django.contrib import admin
from django.contrib.auth import get_user_model
from django.contrib.auth.hashers import make_password
from django.contrib.auth.models import AbstractBaseUser
from django.db import IntegrityError, transaction
from django.db.models import QuerySet
from django.http import Http404, HttpRequest, HttpResponse
from django.utils import timezone
from rest_framework import exceptions, status
from rest_framework.parsers import FormParser, MultiPartParser
from rest_framework.permissions import AllowAny, IsAuthenticated
from rest_framework.request import Request
from rest_framework.response import Response
from rest_framework.views import APIView

from .email_change import (
    InvalidToken as InvalidEmailChangeToken,
)
from .email_change import (
    build_mail as build_email_change_mail,
)
from .email_change import (
    email_mark,
)
from .email_change import (
    make_token as make_email_change_token,
)
from .email_change import (
    read_token as read_email_change_token,
)
from .google import GoogleAuthError, fetch_google_user, verify_google_credential
from .mail import MailNotConfigured, send_account_mail
from .models import AVATAR_PHOTO, TERMS_VERSION, LoginToken, User, free_display_name
from .password_reset import (
    InvalidCode,
    build_code_mail,
    build_google_guide_mail,
    issue_code,
    use_code,
)
from .serializers import (
    PLAIN_EMAIL_MESSAGE,
    AvatarPhotoSerializer,
    EmailChangeRequestSerializer,
    LoginSerializer,
    PasswordChangeSerializer,
    PasswordResetConfirmSerializer,
    PasswordResetRequestSerializer,
    SignUpSerializer,
    UserSerializer,
    check_new_password,
)
from .throttles import (
    AdminLoginThrottle,
    AdminLoginTotalThrottle,
    AvatarPhotoThrottle,
    EmailChangeConfirmThrottle,
    EmailChangeThrottle,
    EmailChangeTotalThrottle,
    EmailHourlyThrottle,
    EmailRateThrottle,
    GoogleIpThrottle,
    LoginIpThrottle,
    PasswordChangeThrottle,
    PasswordResetConfirmEmailThrottle,
    PasswordResetConfirmIpThrottle,
    PasswordResetEmailThrottle,
    PasswordResetIpThrottle,
    PasswordResetTotalThrottle,
    ProfileUpdateThrottle,
    SignUpIpThrottle,
    issue_admin_device,
)

logger = logging.getLogger(__name__)


def _link_device(request: Request) -> str:
    """이메일 변경 링크의 대조값에 섞을 값. 신청한 기기의 로그인(LoginToken.device)이다.

    링크는 그 로그인이 살아 있는 동안만 통한다. 그 기기에서 로그아웃하거나,
    비밀번호·이메일을 바꿔 토큰이 모두 지워지면 죽는다. 다른 기기의 로그인·
    로그아웃과는 상관없다. 확인 뷰는 이 계정에 남은 토큰마다 대조값을 만들어
    맞는 것이 있는지 본다(email_change.email_mark). 처리방침이 "로그아웃·비밀번호
    변경을 하면 대기 중인 링크는 무효" 라고 적고 있다.

    토큰 값이 아니라 device 를 쓰는 이유: 토큰은 쓰는 동안 하루마다 바뀐다
    (LoginToken.renew). 토큰 값에 묶으면 링크를 누르기 전에 토큰이 바뀌어 죽는다.

    관리자 화면 세션으로 신청하면 들고 온 토큰이 없다. 그때는 이 계정의 토큰
    하나를 쓰고, 없으면 만든다. 빈 값으로 만든 링크는 토큰이 다 지워진 뒤에
    다시 맞아떨어진다. 회원 행을 잠그는 것은 토큰이 없는 계정이 동시에 두 번
    신청할 때 토큰을 둘 만들지 않으려는 것이다. 확인 뷰도 같은 행을 잠근다.
    이 경우 링크는 세션 로그아웃으로는 안 죽고, 고른 그 토큰이 지워질 때 죽는다.
    직원 계정에만 있는 길이다.
    """
    if isinstance(request.auth, LoginToken):
        return request.auth.device

    with transaction.atomic():
        LoginToken.lock_member(request.user.pk)
        tokens = LoginToken.objects.filter(user=request.user)
        return (
            tokens.values_list("device", flat=True).first()
            or LoginToken.objects.create(user=request.user).device
        )


def _auth_response(user: AbstractBaseUser, created: bool = False) -> Response:
    """새 토큰과 사용자 정보를 함께 돌려준다.

    두 번 왕복하지 않으려고 묶는다. 로그인 직후 화면이 바로 이름을
    보여줘야 하는데, 토큰만 주면 곧바로 내 정보를 또 물어야 한다.

    부를 때마다 토큰을 새로 낸다. 있던 것을 돌려주면 폰과 PC 가 같은
    토큰을 갖게 되어, 한쪽 로그아웃이 다른 쪽까지 끊는다(LoginToken).
    """
    token = LoginToken.objects.create(user=user)
    return Response(
        {"token": token.key, "user": UserSerializer(user).data},
        status=status.HTTP_201_CREATED if created else status.HTTP_200_OK,
    )


class FirstThrottleWins:
    """처음 막힌 제한에서 멈춘다. 쓰는 쪽은 먼저 막아야 할 제한을 throttle_classes 맨 앞에 둔다.

    DRF 는 하나가 막아도 나머지 제한을 모두 돌리고, 통과한 쪽은 기록을 남긴다. 그러면
    IP 제한에 막힌 요청도 피해자 이메일의 횟수를 채워 그 계정을 잠그고, 이메일을 바꿔
    가며 보내면 캐시 표에 행이 쌓인다(넘쳐도 살아 있는 행은 안 지우지만 표가 커진다,
    config/throttle_cache.py 의 _cull).
    가입·로그인·비밀번호 재설정은 접속 IP 제한을, 이메일 변경은 계정 제한을 맨 앞에 둔다
    (계정에 막힌 요청이 서비스 전체 통을 채우지 않게).

    반대 방향은 남는다. 앞의 제한은 통과해 기록을 남겼는데 뒤의 제한에 막히면, 앞의 횟수는
    이미 한 번 쓴 것이다. 이메일 변경 전체 통이 찬 동안 세 번 시도한 사람은, 통이 풀린 뒤
    그 한 시간 동안 자기 몫(5회)이 두 번만 남는다.
    """

    def check_throttles(self, request: Request) -> None:
        for throttle in self.get_throttles():
            if not throttle.allow_request(request, self):
                self.throttled(request, throttle.wait())


class SignUpView(FirstThrottleWins, APIView):
    """이메일 가입. 가입과 동시에 로그인된다.

    같은 이메일을 반복해서 두드리는 것은 이메일로, 이메일을 바꿔 가며 계정을
    찍어 내는 것은 접속 IP 로 막는다(apps.accounts.throttles 머리말).
    """

    permission_classes = [AllowAny]
    throttle_classes = [SignUpIpThrottle, EmailRateThrottle]

    def post(self, request: Request) -> Response:
        serializer = SignUpSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        user = serializer.save()
        return _auth_response(user, created=True)


class LoginView(FirstThrottleWins, APIView):
    """이메일 로그인.

    시도 제한이 없으면 한 계정의 비밀번호를 무한히 추측할 수 있다(이메일로
    센다). 여러 계정에 같은 비밀번호를 대보는 것은 접속 IP 로 센다.
    백엔드가 공개 도메인이라 Next 중계를 건너뛰고 직접 두드릴 수 있다.
    """

    permission_classes = [AllowAny]
    throttle_classes = [LoginIpThrottle, EmailRateThrottle, EmailHourlyThrottle]

    def post(self, request: Request) -> Response:
        serializer = LoginSerializer(data=request.data, context={"request": request})
        serializer.is_valid(raise_exception=True)
        return _auth_response(serializer.validated_data["user"])


def admin_login(request: HttpRequest) -> HttpResponse:
    """Admin 로그인 화면. 비밀번호를 내는 요청만 센다. 기기 쿠키 없는 시도는 먼저 전체 한
    통(AdminLoginTotalThrottle)으로, 그다음 이메일당(AdminLoginThrottle) 센다.

    Django Admin 은 로그인 시도를 세지 않아 관리자 비밀번호를 무한히 대볼 수 있다.
    관리자는 회원 이메일을 보고 콘텐츠를 공개하는 계정이다. config/urls.py 가 이
    함수를 admin/ 보다 앞에 둬서 같은 주소를 가로챈다.

    로그인에 성공하면 기기 쿠키를 준다. 다음부터 그 브라우저의 시도는 이메일 통이 아니라
    기기 통으로 세어, 남이 이메일 통을 채워도 막히지 않는다(AdminLoginThrottle).
    """
    if request.method == "POST":
        # 전체 통을 먼저 본다. 이메일 통이 먼저면 이메일을 바꿔 가며 보내는 요청이 이메일 통에
        # 행을 하나씩 남긴 뒤에야 막힌다(AdminLoginTotalThrottle 주석).
        for throttle in (AdminLoginTotalThrottle(), AdminLoginThrottle()):
            if not throttle.allow_request(request, None):
                wait = throttle.wait()
                seconds = math.ceil(wait) if wait is not None else None
                response = HttpResponse(
                    f"시도가 너무 많습니다. {wait_text(seconds)} 뒤에 다시 해주세요.",
                    status=429,
                    content_type="text/plain; charset=utf-8",
                )
                if seconds is not None:
                    response["Retry-After"] = str(seconds)
                return response
    response = admin.site.login(request)
    # 성공하면 다음 화면으로 보낸다(302). Admin 폼은 staff 가 아니면 로그인시키지 않는다.
    # 이미 로그인한 채 틀린 비밀번호를 내면 로그인 상태는 그대로이고 폼을 다시 그린다(200).
    if (
        request.method == "POST"
        and response.status_code == 302
        and request.user.is_authenticated
        and request.user.is_staff
    ):
        issue_admin_device(response, request.POST.get("username", ""))
    return response


class GoogleLoginView(APIView):
    """구글 로그인. 계정이 있으면 그대로 들어오고, 없으면 동의를 확인해 만든다.

    화면이 구글 버튼에서 받은 신분 토큰(credential)을, 또는 구글 화면을 다녀온
    코드(code)를 넘긴다(_google_user). 사용자 정보를 그대로 받지 않는 이유:
    그러면 누구든 남의 이메일을 적어 보내 그 계정으로 들어올 수 있다. 어느
    쪽이든 구글에 되물어 확인한다.

    이미 그 이메일로 계정이 있으면 새로 만들지 않고 붙는다. 안 묶으면
    같은 사람의 학습 기록이 두 계정으로 갈린다.

    알려진 한계: 구글은 "이 사람이 그 구글 계정의 주인" 임을 확인해줄
    뿐, 우리 DB 에 있던 그 행을 누가 만들었는지는 보증하지 않는다. 가입에
    메일 확인 절차가 없어서, 남의 주소로 미리 가입해두고 진짜 주인이
    구글로 들어오기를 기다리는 것이 가능하다. 그러면 두 사람이 같은
    계정을 쓰게 된다.

    막으려면 가입할 때 메일로 주소를 확인해야 한다. 토큰만 끊는 식으로는
    안 된다. 먼저 가입한 쪽은 비밀번호를 알고 있어 곧바로 다시 받는다.
    반대로 두 방법을 번갈아 쓰는 정상 사용자는 구글로 들어올 때마다 다른
    기기에서 로그아웃된다. 얻는 것 없이 잃기만 한다.

    메일 확인을 붙이기 전까지는 이 한계를 안고 간다.
    """

    permission_classes = [AllowAny]
    # 접속 IP 로 센다. 웹은 Next 가 넘긴 IP, 앱은 Railway 앞단이 붙인 IP 다(throttles 참고).
    throttle_classes = [GoogleIpThrottle]

    @staticmethod
    def _google_user(data: dict) -> dict | Response:
        """구글에 확인받은 사용자 정보. 확인하지 못하면 400 응답.

        두 길이 있다.
        - credential: 구글 버튼이 브라우저에 준 신분 토큰. 화면 아래 계정 창
          (FedCM)으로 페이지를 떠나지 않고 로그인한 경우다. nonce 는 버튼을 그릴
          때 화면이 정해 쿠키에 둔 비밀값이고, 토큰 안에는 그 해시가 들어 있다
          (verify_google_credential).
        - code: 구글 화면으로 갔다 돌아온 경우(구글 스크립트를 못 쓰는 브라우저).
          Next 서버가 구글이 준 코드를 넘긴다.
        """
        bad = Response(
            {"detail": "구글 로그인 정보가 없습니다."},
            status=status.HTTP_400_BAD_REQUEST,
        )
        try:
            if "credential" in data:
                credential = data.get("credential")
                nonce = data.get("nonce")
                if not isinstance(credential, str) or not credential.strip():
                    return bad
                if not isinstance(nonce, str) or not nonce.strip():
                    return bad
                return verify_google_credential(credential.strip(), nonce.strip())

            code = data.get("code")
            redirect_uri = data.get("redirect_uri")
            if not isinstance(code, str) or not code.strip():
                return bad
            if not isinstance(redirect_uri, str) or not redirect_uri.strip():
                return Response(
                    {"detail": "구글 로그인 정보가 올바르지 않습니다."},
                    status=status.HTTP_400_BAD_REQUEST,
                )
            return fetch_google_user(code.strip(), redirect_uri.strip())
        except GoogleAuthError as exc:
            return Response({"detail": str(exc)}, status=status.HTTP_400_BAD_REQUEST)

    def post(self, request: Request) -> Response:
        if not isinstance(request.data, dict):
            return Response(
                {"detail": "요청 형식이 올바르지 않습니다."},
                status=status.HTTP_400_BAD_REQUEST,
            )

        info = self._google_user(request.data)
        if isinstance(info, Response):
            return info

        User = get_user_model()

        # 가입·이메일 변경과 같은 규칙(serializers.ensure_plain_email). 여기만 열려 있으면
        # 닮은 글자 주소로 계정을 만들어 진짜 주소의 이메일 로그인을 500 으로 만들 수 있다.
        # 구글 계정 주소는 ASCII 라 정상 사용자가 걸릴 일은 없다. 소문자로 바꾸기 전에
        # 본다 - 켈빈 기호(U+212A)는 .lower() 를 거치면 ASCII 의 k 가 되어 검사를 지나친다.
        if not info["email"].isascii():
            return Response(
                {"detail": PLAIN_EMAIL_MESSAGE},
                status=status.HTTP_400_BAD_REQUEST,
            )

        # 이메일은 저장할 때 소문자로 내려가므로 여기서도 맞춘다.
        email = info["email"].lower()

        # 이미 있는 계정은 동의 값 없이 그대로 로그인한다. 로그인 화면의 구글
        # 버튼에는 체크박스가 없다.
        user = User.objects.filter(email=email).first()
        created = False

        if user is None:
            # 새 계정인데 동의 값이 없으면 만들지 않는다. 화면이 이 값을 보고
            # 가입 화면으로 안내한다. 만들어 두고 나중에 받으면, 동의하지 않은
            # 사람의 계정과 이메일이 우리에게 남는다.
            if not (
                request.data.get("terms_agreed") is True
                and request.data.get("disclosure_agreed") is True
                and request.data.get("age_confirmed") is True
            ):
                return Response(
                    {"code": "consent_required"},
                    status=status.HTTP_400_BAD_REQUEST,
                )

            agreed_at = timezone.now()

            # make_password(None) 로 비밀번호를 못 쓰는 값으로 넣는다. 만든 뒤
            # 따로 설정하면 그 사이에 password 가 빈 문자열인 행이 존재하고,
            # 그 상태로 로그인을 시도하면 400 이 아니라 500 이 난다.
            # 이름이 부딪히면 다시 뽑아 재시도한다. 뽑는 사이 다른 요청이 같은
            # 이름을 먼저 가져갈 수 있고, 그때 그냥 두면 IntegrityError 가
            # 그대로 올라가 500 이 된다. 사용자는 구글 로그인이 왜 안 되는지
            # 알 수 없다.
            #
            # 두 번째는 이름을 비워 부른다. 그러면 save() 가 학습자1234 꼴로
            # 지어 넣어 부딪힐 여지가 거의 없다.
            for wanted in (info["name"], ""):
                try:
                    user, created = User.objects.get_or_create(
                        email=email,
                        defaults={
                            # 구글이 준 이름을 첫 이름으로 쓴다. 이미 그 이름을
                            # 쓰는 사람이 있으면 뒤에 번호를 붙인다 - 동명이인
                            # 때문에 가입 자체가 막히면 안 된다.
                            "display_name": free_display_name(wanted),
                            "google_picture": info["picture"],
                            "password": make_password(None),
                            "terms_agreed_at": agreed_at,
                            "terms_version": TERMS_VERSION,
                            "age_confirmed_at": agreed_at,
                        },
                    )
                    break
                except IntegrityError:
                    continue
            else:
                # 이메일은 적지 않는다. 로그는 오래 남고 여러 곳으로 복사된다.
                logger.warning("구글 로그인에서 이름을 정하지 못했습니다.")
                return Response(
                    {"detail": "잠시 후 다시 시도해주세요."},
                    status=status.HTTP_400_BAD_REQUEST,
                )

        # 사진은 로그인할 때마다 갱신한다. 구글에서 사진을 바꾸면 옛 주소가
        # 죽어서 깨진 그림이 남는다.
        #
        # 이름은 덮어쓰지 않는다. 사용자가 우리 화면에서 바꾼 이름이
        # 다음 로그인에 구글 이름으로 되돌아가면, 바꾼 것이 사라진 것처럼
        # 보이고 이유도 알 수 없다.
        if not created and user.google_picture != info["picture"]:
            user.google_picture = info["picture"]
            user.save(update_fields=["google_picture"])

        if not user.is_active:
            return Response(
                {"detail": "사용할 수 없는 계정입니다."},
                status=status.HTTP_400_BAD_REQUEST,
            )

        return _auth_response(user, created=created)


class LogoutView(APIView):
    """로그아웃. 이 요청이 들고 온 기기의 토큰만 지운다.

    쿠키만 지우고 토큰을 남겨두면, 그 사이 토큰이 새어나간 경우 계속
    쓸 수 있다. 서버에서도 무효로 만든다.

    같은 device 를 다 지운다. 이어 가기(LoginToken.renew)로 바뀐 직전 토큰이
    유예 시간 동안 살아 있어서, 들고 온 토큰만 지우면 그것이 남는다.

    계정의 토큰을 다 지우지 않는 이유: 폰에서 로그아웃했다고 PC 까지
    끊기면 안 된다. 다른 기기를 다 끊고 싶으면 비밀번호를 바꾼다.

    request.auth 가 토큰이 아닌 경우는 관리자 화면 세션으로 이 주소를
    부른 것이다(SessionAuthentication). 지울 토큰이 없다.
    """

    permission_classes = [IsAuthenticated]

    def post(self, request: Request) -> Response:
        if isinstance(request.auth, LoginToken):
            LoginToken.end_login(request.user.pk, request.auth.device)
        return Response(status=status.HTTP_204_NO_CONTENT)


class TokenRenewView(APIView):
    """로그인 이어 가기. 화면 서버(Next 의 proxy)가 하루에 한 번쯤 부른다.

    앱이 이 백엔드를 직접 부르게 되면(CLAUDE.md "Apple 이나 네이티브 앱") 앱도 이것을
    쓰면 된다. 하루가 안 된 토큰은 그대로 돌려주므로 실행할 때마다 불러도 된다.

    토큰은 발급 30일에 끝난다. 이것이 없으면 매일 쓰는 사람도 로그인하고 30일째에
    로그아웃된다. 하루가 지난 토큰으로 부르면 새 토큰을 내준다. 판단은
    LoginToken.renew 에 있다.

    issued_at 은 돌려준 토큰의 발급 시각(초)이다. 화면 서버가 쿠키에 같이 적어 두고
    다음 이어 가기를 언제 부를지 정한다. 매번 묻지 않으려는 것이다.

    관리자 화면 세션(SessionAuthentication)은 이어 갈 토큰이 없다.
    """

    permission_classes = [IsAuthenticated]

    def post(self, request: Request) -> Response:
        if not isinstance(request.auth, LoginToken):
            return Response(
                {"detail": "토큰으로 로그인한 요청만 이어 갈 수 있습니다."},
                status=status.HTTP_400_BAD_REQUEST,
            )
        token = request.auth.renew()
        if token is None:
            raise exceptions.AuthenticationFailed("로그인이 끝났습니다. 다시 로그인해주세요.")
        return Response({"token": token.key, "issued_at": int(token.created.timestamp())})


class PasswordChangeView(APIView):
    """비밀번호 변경. 비밀번호가 없는 계정(구글로만 가입)은 거절한다.

    다른 기기의 토큰을 끊고 지금 기기만 새 토큰을 받는다.

    끊는 이유: 비밀번호를 바꾸는 이유가 보통 "누가 내 계정에 들어와
    있다" 다. 비밀번호만 바꾸고 토큰을 남기면 그 사람이 이미 받아둔
    토큰으로 계속 들어오므로 바꾼 이유가 해결되지 않는다. 쓰는 동안은
    토큰이 계속 이어져서(TokenRenewView) 저절로 풀리지도 않는다.

    지금 기기를 남기는 이유: 바꾸자마자 401 이 되면 화면이 로그인으로
    튕긴다. 사용자는 비밀번호가 바뀐 건지 실패한 건지 알 수 없고, 새
    비밀번호로 다시 로그인해보기 전까지는 확인할 방법이 없다.

    그래서 이 계정의 토큰을 모두 지우고 새로 하나 만든다.

    새 토큰은 Next 서버가 받아 쿠키를 덮어쓴다. 응답 모양을 로그인과
    같게 두어 그쪽이 같은 코드로 처리하게 한다("created" 칸만 하나 더 있다).
    """

    permission_classes = [IsAuthenticated]
    throttle_classes = [PasswordChangeThrottle]

    def post(self, request: Request) -> Response:
        serializer = PasswordChangeSerializer(
            data=request.data, context={"user": request.user}
        )
        serializer.is_valid(raise_exception=True)
        # 비밀번호를 먼저 저장한다. 토큰을 먼저 끊으면, 저장이 실패했을 때
        # 비밀번호는 그대로인데 모든 기기가 로그아웃된 상태로 남는다.
        serializer.save()

        # 이 계정의 토큰을 지금 요청이 들고 온 것까지 전부 지운다.
        # 남겨두고 재사용하면 "다른 기기를 끊었다" 가 성립하지 않는다.
        # 지금 기기는 바로 아래에서 새 토큰을 받는다. User.save 도 이미 끊었다 - 새 토큰은
        # 반드시 save 뒤에 낸다(먼저 내면 save 가 함께 지운다).
        LoginToken.end_all(request.user.pk)
        response = _auth_response(request.user)
        # 첫 비밀번호를 정할 수 있던 때의 칸이다. 이제 늘 False 지만 폰에 깔린 앱이 읽는
        # 응답이라 빼지 않는다(CLAUDE.md 의 Kotlin 앱 절).
        response.data["created"] = False
        return response


def _resettable_users() -> QuerySet[User]:
    """재설정을 받을 수 있는 계정. 관리자는 뺀다(password_reset 머리말의 "관리자 계정")."""
    return User.objects.filter(is_active=True, is_staff=False, is_superuser=False)


# 숫자를 받은 적이 없을 때, 틀렸을 때, 시간이 지났을 때 모두 이 문구다. 나누면 그 이메일로
# 숫자를 받았는지가 드러난다(password_reset.use_code).
RESET_CODE_WRONG = "숫자가 맞지 않거나 쓸 수 없게 되었습니다. 다시 확인하거나 새 숫자를 받아 주세요."


class PasswordResetRequestView(FirstThrottleWins, APIView):
    """비밀번호 재설정 숫자 받기. 로그인 없이 이메일만 받는다(password_reset.py 머리말).

    가입된 이메일이든 아니든 같은 답을 준다. 메일은 가입된 계정에만 간다. 비밀번호가 없는
    계정에는 숫자 대신 구글로 로그인하라는 안내가 간다. 관리자 계정은 없는 계정과 같다.

    메일은 입력한 값이 아니라 계정에 적힌 주소로 보낸다. 대소문자나 "ſ" 같은 글자로 다르게
    적어도 같은 계정으로 찾히는데(email__iexact), 그 값으로 보내면 남의 주소로 갈 수 있다.
    """

    permission_classes = [AllowAny]
    # 접속 IP 가 맨 앞이다. IP 에 막힌 요청이 남의 이메일 통을 채우지 않게 한다. 서비스
    # 전체 통은 메일을 보낼 때만 센다(아래 post, PasswordResetTotalThrottle).
    throttle_classes = [PasswordResetIpThrottle, PasswordResetEmailThrottle]

    def post(self, request: Request) -> Response:
        serializer = PasswordResetRequestSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        email = serializer.validated_data["email"]

        user = _resettable_users().filter(email__iexact=email).first()
        if user is not None:
            total = PasswordResetTotalThrottle()
            if not total.allow_request(request, self):
                self.throttled(request, total.wait())
            if user.has_usable_password():
                subject, body = build_code_mail(code=issue_code(user))
            else:
                subject, body = build_google_guide_mail()
            # 실패를 숨기지 않는다. 숨기면 오지 않을 메일을 기다린다(EmailChangeRequestView 와 같다).
            # 가입된 이메일에서만 날 수 있는 답이지만, 가입 여부는 가입 API 로도 알 수 있다.
            try:
                send_account_mail(to=user.email, subject=subject, body=body)
            except MailNotConfigured:
                logger.exception("비밀번호 재설정 메일을 보내지 못했습니다")
                return Response(
                    {"detail": "지금은 메일을 보낼 수 없습니다. 잠시 후 다시 시도해주세요."},
                    status=status.HTTP_503_SERVICE_UNAVAILABLE,
                )
            except OSError:
                logger.exception("비밀번호 재설정 메일 발송에 실패했습니다")
                return Response(
                    {"detail": "메일을 보내지 못했습니다. 잠시 후 다시 시도해주세요."},
                    status=status.HTTP_502_BAD_GATEWAY,
                )

        return Response(
            {"detail": "가입된 이메일이면 메일을 보냈습니다. 메일함을 확인해 주세요."},
            status=status.HTTP_202_ACCEPTED,
        )


class PasswordResetConfirmView(FirstThrottleWins, APIView):
    """재설정 숫자를 넣고 새 비밀번호를 정한다. 맞으면 로그인 응답을 그대로 준다.

    비밀번호를 저장하면 User.save 가 이 계정의 로그인을 모두 끊는다. 숫자를 넣은 기기만 새
    토큰을 받는다. 비밀번호를 잊었다는 것은 누가 바꿔 놓았을 수도 있다는 뜻이라, 다른 기기의
    로그인을 남기지 않는다(PasswordChangeView 와 같다).
    """

    permission_classes = [AllowAny]
    throttle_classes = [PasswordResetConfirmIpThrottle, PasswordResetConfirmEmailThrottle]

    def post(self, request: Request) -> Response:
        serializer = PasswordResetConfirmSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        email = serializer.validated_data["email"]
        code = serializer.validated_data["code"]
        new_password = serializer.validated_data["new_password"]

        user = _resettable_users().filter(email__iexact=email).first()
        # 비밀번호가 없는 계정은 숫자를 받지 않는다. 여기서 한 번 더 막는 것은 관리자가 그
        # 사이에 비밀번호를 지운 경우다. 첫 비밀번호 만들기를 열지 않는다(PasswordChangeSerializer).
        if user is None or not user.has_usable_password():
            raise exceptions.ValidationError({"code": [RESET_CODE_WRONG]})

        with transaction.atomic():
            # 회원 행을 먼저 잠근다. 이메일 변경 확인·계정 삭제가 회원 → 숫자 순서로 잠그는데
            # (User.save 가 숫자를 지운다), 여기서 숫자를 먼저 잠그면 서로 기다리다 교착이 난다.
            LoginToken.lock_member(user.pk)
            try:
                reset = use_code(user, code)
            except InvalidCode:
                # 틀린 횟수를 남겨야 해서 이 블록 안에서 예외를 올리지 않는다. 올리면 되돌려진다.
                # 숫자가 맞은 뒤 비밀번호 검사가 올리는 예외는 되돌려져도 잃을 것이 없다.
                reset = None
            if reset is not None:
                check_new_password(user, new_password)
                user.set_password(new_password)
                user.save(update_fields=["password"])
                # save 가 토큰과 숫자를 이미 지웠다. 여기서 끝난다는 것을 보이려고 둔다(end_all).
                LoginToken.end_all(user.pk)
                reset.delete()

        if reset is None:
            raise exceptions.ValidationError({"code": [RESET_CODE_WRONG]})
        # 새 토큰은 save 뒤에 낸다. 먼저 내면 save 가 함께 지운다(PasswordChangeView).
        return _auth_response(user)


class MeView(APIView):
    """내 정보 조회와 수정, 계정 삭제.

    화면을 새로 그릴 때 쿠키의 토큰이 아직 유효한지 확인하는 용도로도
    쓴다. 토큰이 없거나 만료면 401 이 오고, 화면은 로그아웃 상태로 그린다.
    """

    permission_classes = [IsAuthenticated]

    def get_throttles(self) -> list:
        # 삭제는 현재 비밀번호를 확인하는 자리라 제한이 없으면
        # 로그인 화면 대신 여기로 추측을 던질 수 있다. 비밀번호 변경과 통을
        # 같이 써서, 두 자리를 번갈아 써도 시도 횟수가 늘지 않게 한다.
        # 조회는 화면을 그릴 때마다 불려서 걸면 안 된다.
        if self.request.method == "DELETE":
            return [PasswordChangeThrottle()]
        if self.request.method == "PATCH":
            return [ProfileUpdateThrottle()]
        return super().get_throttles()

    def get(self, request: Request) -> Response:
        return Response(UserSerializer(request.user).data)

    def patch(self, request: Request) -> Response:
        serializer = UserSerializer(request.user, data=request.data, partial=True)
        serializer.is_valid(raise_exception=True)
        serializer.save()
        return Response(serializer.data)

    def delete(self, request: Request) -> Response:
        """계정을 지운다. 되살리지 않는다.

        비밀번호가 있는 계정은 비밀번호를 확인한다. 토큰만으로 지우면 잠시
        자리를 비운 기기에서 계정이 사라져도 되돌릴 길이 없다. 구글로만
        가입한 계정은 확인할 비밀번호가 없어서 이메일을 다시 입력받는다.
        이것은 실수를 막는 확인이고, 토큰이 샜을 때까지 막아 주지는 못한다.

        관리자는 여기서 지우지 못한다. 작업 기록(LogEntry.user)이 CASCADE 로
        함께 사라지고, 하나뿐인 관리자면 관리자 화면에 들어갈 계정이 없어진다.

        학습 기록과 토큰은 CASCADE 로 함께 지워진다.
        """
        user = request.user
        if user.is_staff or user.is_superuser:
            return Response(
                {"detail": "관리자 계정은 관리자 화면에서 지워주세요."},
                status=status.HTTP_403_FORBIDDEN,
            )

        data = request.data if isinstance(request.data, dict) else {}

        if user.has_usable_password():
            password = data.get("current_password")
            # 짝 없는 서러게이트 문자는 해시하다가 UnicodeEncodeError 가 난다.
            # 로그인과 비밀번호 변경은 DRF 의 CharField 가 먼저 걸러 준다.
            try:
                matches = isinstance(password, str) and user.check_password(password)
            except UnicodeEncodeError:
                matches = False
            if not matches:
                return Response(
                    {"current_password": ["비밀번호가 올바르지 않습니다."]},
                    status=status.HTTP_400_BAD_REQUEST,
                )
        else:
            email = data.get("email")
            if not isinstance(email, str) or email.strip().lower() != user.email.lower():
                return Response(
                    {"email": ["이메일이 이 계정과 다릅니다."]},
                    status=status.HTTP_400_BAD_REQUEST,
                )

        # 행을 잠그고 지운다. 잠그지 않으면 지울 목록을 모은 뒤에 다른 탭의 기록
        # 저장이 커밋되어 삭제가 FK 오류로 끝난다. 같은 요청이 두 번 와도 뒤의
        # 것은 지울 행이 없을 뿐이다.
        #
        # ponytail: 저장이 잡은 하루 점수 줄과 잠그는 순서가 엇갈리면 교착이 나서
        # 어느 한쪽이 500 으로 끝난다. 롤백되므로 다시 누르면 된다. 자주 보이면
        # 자식 행을 먼저 잠근다.
        with transaction.atomic():
            members = get_user_model().objects.select_for_update().only("pk")
            locked = members.filter(pk=user.pk).first()
            if locked is not None:
                locked.delete()

        return Response(status=status.HTTP_204_NO_CONTENT)


class EmailChangeRequestView(FirstThrottleWins, APIView):
    """이메일 변경 신청. 새 주소로 확인 메일을 보낸다.

    여기서는 아무것도 바뀌지 않는다. 주소는 링크를 누른 다음에 바뀐다.
    이렇게 나눈 이유는 email_change.py 머리말 참고.
    """

    permission_classes = [IsAuthenticated]
    # 확인 메일을 보내는 자리라 제한을 건다. 없으면 남의 주소로 반복해서
    # 신청을 걸어 우리 이름으로 메일 폭탄을 보내는 통로가 된다. 로그인만
    # 요구해서는 못 막는다. 계정 하나로 무제한 보낼 수 있다.
    # 계정 제한이 먼저다. 막힌 요청이 전체 통을 채우지 않게 FirstThrottleWins 로 멈춘다.
    throttle_classes = [EmailChangeThrottle, EmailChangeTotalThrottle]

    def post(self, request: Request) -> Response:
        serializer = EmailChangeRequestSerializer(
            data=request.data, context={"user": request.user}
        )
        serializer.is_valid(raise_exception=True)
        new_email = serializer.validated_data["new_email"]

        token = make_email_change_token(
            user_id=request.user.pk,
            current_email=request.user.email,
            new_email=new_email,
            device=_link_device(request),
        )

        # 링크는 화면(Next) 주소로 만든다. 요청 헤더에서 뽑지 않는 이유는
        # settings 의 FRONTEND_BASE_URL 주석에 적어뒀다.
        link = f"{settings.FRONTEND_BASE_URL}/profile/email/{token}"
        subject, body = build_email_change_mail(link=link)

        try:
            send_account_mail(to=new_email, subject=subject, body=body)
        except MailNotConfigured:
            # 발송 계정이 없는 상태. 사용자 잘못이 아니라 서버 설정 문제다.
            logger.exception("이메일 변경 확인 메일을 보내지 못했습니다")
            return Response(
                {"detail": "지금은 확인 메일을 보낼 수 없습니다. 잠시 후 다시 시도해주세요."},
                status=status.HTTP_503_SERVICE_UNAVAILABLE,
            )
        except OSError:
            # SMTP 가 거절하거나 연결이 끊긴 경우. fail_silently 를 꺼뒀으므로
            # 여기로 온다. 성공으로 넘기면 사용자는 오지 않을 메일을 기다린다.
            logger.exception("이메일 변경 확인 메일 발송에 실패했습니다")
            return Response(
                {"detail": "확인 메일을 보내지 못했습니다. 잠시 후 다시 시도해주세요."},
                status=status.HTTP_502_BAD_GATEWAY,
            )

        return Response({"sent_to": new_email}, status=status.HTTP_202_ACCEPTED)


class EmailChangeConfirmView(APIView):
    """확인 링크를 눌렀을 때. 여기서 주소가 바뀐다.

    로그인을 요구하지 않는다. 메일을 다른 기기에서 열 수 있어야 하고,
    그 기기에 우리 로그인이 없을 수 있다. 토큰 자체가 증거다. 다만 그것은
    주소를 바꿀 증거일 뿐이라, 로그인 토큰은 같은 계정으로 로그인한 요청에만
    준다(맨 아래).

    토큰이 유효한 것만으로는 부족하다. 만든 시점과 쓰는 시점 사이에
    상황이 달라질 수 있어서, 쓸 때 다시 본다:
    - 그 사이 주소가 또 바뀌었거나 변경이 끝났나 (토큰에 담아둔 대조값과 비교)
    - 그 사이 다른 사람이 그 주소로 가입했나
    """

    permission_classes = [AllowAny]
    # 로그인 없이 열리는 자리라 제한을 건다. 서명을 무작위로 찔러보는 것을
    # 막는다. 뚫릴 가능성 자체는 낮지만, 시도를 공짜로 두면 안 된다.
    #
    # 신청 쪽과 다른 통을 쓴다. 여기는 통 하나를 모두가 나눠 쓰기 때문에,
    # 신청 쪽의 좁은 요율을 그대로 쓰면 아무나 그것을 태워 전원의 확인을
    # 막을 수 있다.
    throttle_classes = [EmailChangeConfirmThrottle]

    def post(self, request: Request) -> Response:
        token = request.data.get("token") if isinstance(request.data, dict) else None
        if not isinstance(token, str) or not token.strip():
            return Response(
                {"detail": "확인 링크가 올바르지 않습니다."},
                status=status.HTTP_400_BAD_REQUEST,
            )

        try:
            user_id, old_mark, new_email = read_email_change_token(token.strip())
        except InvalidEmailChangeToken as exc:
            return Response({"detail": str(exc)}, status=status.HTTP_400_BAD_REQUEST)

        User = get_user_model()

        # 잠근 채로 읽는다. 같은 링크를 두 번 눌렀을 때 두 요청이 나란히
        # 검사를 통과하는 것을 막는다.
        with transaction.atomic():
            try:
                user = User.objects.select_for_update().get(pk=user_id)
            except User.DoesNotExist:
                return Response(
                    {"detail": "확인 링크가 올바르지 않습니다."},
                    status=status.HTTP_400_BAD_REQUEST,
                )

            # 정지된 계정은 링크로 주소를 바꾸지 못하게 한다. 정지 직전에
            # 신청해둔 링크로 주소를 옮기면 원래 주소가 비어, 그 주소로 새로
            # 가입해 정지를 피할 수 있다. 새 토큰은 어차피 안 나간다(정지된
            # 계정의 토큰은 인증 단계에서 401). 문구는 GoogleLoginView 와 같게 둔다.
            if not user.is_active:
                return Response(
                    {"detail": "사용할 수 없는 계정입니다."},
                    status=status.HTTP_400_BAD_REQUEST,
                )

            # 신청 뒤에 주소가 또 바뀌었거나 변경이 한 번 끝났으면 값이 다르다.
            # 그대로 진행하면 나중에 바꾼 주소가 옛 주소로 되돌아간다.
            # 신청한 기기의 토큰이 남아 있어야 맞는 값이 나온다(_link_device).
            devices = LoginToken.objects.filter(user=user).values_list("device", flat=True)
            if old_mark not in {email_mark(user.email, device) for device in devices}:
                return Response(
                    {"detail": "이미 처리되었거나 만료된 링크입니다."},
                    status=status.HTTP_400_BAD_REQUEST,
                )

            # 신청 뒤에 다른 사람이 그 주소로 가입했을 수 있다. 여기서 안
            # 보면 아래 save 가 IntegrityError 로 500 이 된다.
            if User.objects.filter(email__iexact=new_email).exclude(pk=user.pk).exists():
                return Response(
                    {"detail": "이미 가입된 이메일입니다."},
                    status=status.HTTP_400_BAD_REQUEST,
                )

            user.email = new_email
            try:
                # 바깥 atomic 을 깨지 않으려고 savepoint 안에서 저장한다.
                # IntegrityError 가 나면 그 커넥션에 "롤백이 필요함" 이
                # 서고, 그 상태로 쿼리를 더 하면 TransactionManagementError
                # 가 난다. 지금은 잡은 뒤 곧바로 return 해서 괜찮지만, 이
                # 아래에 쿼리가 한 줄이라도 늘면 400 이 500 으로 바뀐다.
                # session.py 의 _take_step 과 같은 모양이다.
                with transaction.atomic():
                    user.save(update_fields=["email"])
            except IntegrityError:
                # 위에서 봤지만 그 사이 다른 요청이 먼저 들어올 수 있다.
                return Response(
                    {"detail": "이미 가입된 이메일입니다."},
                    status=status.HTTP_400_BAD_REQUEST,
                )

            # 다른 기기의 토큰을 끊는다. 이메일이 바뀌었다는 것은 계정의
            # 주인이 바뀔 수 있는 사건이라, 옛 주소로 로그인해 있던 세션을
            # 남겨두면 안 된다.
            LoginToken.end_all(user.pk)

        # 새 토큰은 같은 계정으로 로그인한 채 링크를 누른 기기에만 준다. 링크는
        # 새 주소로 간 메일에 실려 있을 뿐이라, 주소를 잘못 적어 남의 메일함에
        # 갔으면 그 사람도 갖는다. 링크만 보고 토큰을 주면 그 사람이 백엔드를
        # 바로 불러 비밀번호 없이 한 번에 들어온다. 화면
        # (frontend/src/app/profile/email/[token]/actions.ts)은 살아 있음을
        # 확인한 로그인 토큰만 실어 보낸다.
        #
        # request.user 는 위에서 토큰을 끊기 전에 확인된 값이다. DRF 는 뷰를
        # 부르기 전에 인증을 마친다. 그래서 방금 끊은 토큰으로 온 요청도 여기서
        # 같은 계정으로 보인다.
        if request.user.is_authenticated and request.user.pk == user.pk:
            # 끊은 뒤에 새 토큰을 낸다. 순서를 바꾸면 방금 낸 토큰까지 지워져
            # 링크를 누른 기기도 끊긴다.
            return _auth_response(user)
        return Response({"user": UserSerializer(user).data})


class AvatarPhotoView(APIView):
    """프로필 사진 올리기와 지우기.

    JSON 이 아니라 파일을 받아서 파서를 따로 지정한다. 기본 설정이 JSON 만
    받게 돼 있으면 415 가 나고, 그 메시지로는 원인이 안 보인다.

    /me/ 에 붙이지 않고 따로 두는 이유: PATCH /me/ 는 이름과 아바타를
    바꾸는 JSON 경로다. 거기에 파일을 섞으면 한쪽 필드만 보내는 부분
    수정에서 "이름만 바꾸려는데 사진이 지워지는지" 가 애매해진다.
    """

    permission_classes = [IsAuthenticated]
    # 5MB 를 받아 다시 인코딩하는 자리라 제한을 건다. 이유는 throttles 에
    # 적어뒀다.
    throttle_classes = [AvatarPhotoThrottle]
    parser_classes = [MultiPartParser, FormParser]

    def post(self, request: Request) -> Response:
        serializer = AvatarPhotoSerializer(
            data=request.data, context={"user": request.user}
        )
        serializer.is_valid(raise_exception=True)
        user = serializer.save()
        return Response(UserSerializer(user).data)

    def delete(self, request: Request) -> Response:
        """사진을 지우고 아바타로 되돌린다.

        avatar 도 함께 비운다. 사진만 지우고 avatar="photo" 를 남기면
        avatar_display 가 갈 곳을 잃고, 계정마다 고정된 아바타가 나온다.
        사용자가 예전에 골라뒀던 아바타가 아니다. 비워두면
        "구글 사진이 있으면 그것, 없으면 고정 아바타" 라는 원래 규칙으로
        깨끗하게 돌아간다.

        고른 아바타가 사진이 아니었으면 그것은 그대로 둔다. 사진을
        지웠다고 골라둔 아바타까지 날릴 이유가 없다.
        """
        user = request.user
        fields = ["avatar_photo", "avatar_photo_key", "avatar_photo_at"]

        user.avatar_photo = None
        # 주소 값도 지운다. 남겨두면 사진 바이트가 없는데 주소만 살아 있는
        # 상태가 되고, 그 주소는 404 를 내지만 "이 값이 한때 쓰였다" 는
        # 것은 남는다. 다시 올릴 때 어차피 새로 만든다.
        user.avatar_photo_key = None
        user.avatar_photo_at = None
        if user.avatar == AVATAR_PHOTO:
            user.avatar = ""
            fields.append("avatar")

        user.save(update_fields=fields)
        return Response(UserSerializer(user).data)


class AvatarPhotoFileView(APIView):
    """올린 사진을 그림으로 내려준다.

    로그인을 요구하지 않는다. 순위표가 남의 아바타를 그리는 화면이라
    본인 것만 열면 그 줄들이 전부 깨진다. 구글 사진도 주소만 알면 누구나
    열리는 것과 같은 수준이다. 프로필 사진은 원래 남에게 보이라고 올린다.

    방어는 주소가 pk 가 아니라 avatar_photo_key(UUID) 라는 점이다. pk 를
    쓰면 연번이라 1번부터 눌러보는 것만으로 사진 올린 계정을 전부 훑을 수
    있다. 순위표도 이름과 그림을 같이 보여주지만 그쪽은 상위 몇 줄이고
    페이지를 넘겨야 한다. 같은 정보라도 전원을 한 번에 긁는 것과는
    비용이 다르다. 추측 못 하는 값이면 주소를 받은 사람만 열 수 있다.

    Response 가 아니라 HttpResponse 를 쓴다. DRF Response 는 렌더러를
    거치며 JSON 으로 바꾸려 들어서, 바이트를 그대로 내보낼 수 없다.
    """

    permission_classes = [AllowAny]
    # 인증을 끈다. 켜둔 채로 두면 쿠키에 죽은 토큰이 있는 브라우저가
    # 그림 하나 받으려다 401 을 받는다. 이 응답에 사용자별 내용이 없어서
    # 인증을 볼 이유도 없다.
    authentication_classes: list = []

    def get(self, request: Request, key: uuid.UUID) -> HttpResponse:
        User = get_user_model()

        # 필요한 칸만 읽는다. only() 없이 가져오면 이 사용자의 모든 칸을
        # 끌고 오는데, 그림 요청은 화면 하나에 여러 개가 동시에 난다.
        #
        # is_active 를 함께 본다. 탈퇴한 계정의 사진이 순위표에서는
        # 사라졌는데 주소로는 계속 열리면 지운 것이 아니다.
        found = (
            User.objects.filter(avatar_photo_key=key, is_active=True)
            .only("avatar_photo", "avatar_photo_key", "avatar_photo_at")
            .first()
        )
        if found is None or not found.avatar_photo:
            raise Http404

        # BinaryField 는 백엔드에 따라 memoryview 로 온다(psycopg).
        # bytes 로 맞춰야 길이 계산과 ETag 가 같은 값을 낸다.
        data = bytes(found.avatar_photo)

        # ETag 로 같은 그림을 두 번 안 받게 한다. 주소에 ?v= 를 붙여
        # 캐시를 깨는데, 그것만으로는 "안 바뀌었으니 그대로 써라" 를
        # 말할 수 없다. 새 주소는 언제나 새로 받는다.
        etag = f'"{int(found.avatar_photo_at.timestamp())}"'
        if request.headers.get("If-None-Match") == etag:
            return HttpResponse(status=304, headers={"ETag": etag})

        response = HttpResponse(data, content_type="image/webp")
        response["ETag"] = etag
        response["Content-Length"] = str(len(data))
        # 오래 캐시해도 안전하다. 사진을 바꾸면 avatar_photo_key 가 새로
        # 만들어져 주소가 달라지므로, 옛 그림이 남을 자리가 없다.
        #
        # private 이 아니라 public 인 이유: 이 응답은 누가 보든 같다.
        # 로그인도 안 보고 사용자마다 다른 내용도 없다.
        response["Cache-Control"] = "public, max-age=604800"
        return response
