"""devvoca Django 설정.

비밀값과 환경별 값은 프로젝트 루트의 .env 에서 읽는다. (.env.example 참고)
"""

import copy
import os
import sys
from pathlib import Path

from django.core.exceptions import ImproperlyConfigured
from django.utils.log import DEFAULT_LOGGING
from dotenv import load_dotenv

from config import sentry

# backend/config/settings.py -> backend/ -> devvoca/
BASE_DIR = Path(__file__).resolve().parent.parent
PROJECT_ROOT = BASE_DIR.parent

load_dotenv(PROJECT_ROOT / ".env")


def env_bool(key: str, default: bool = False) -> bool:
    return os.getenv(key, str(default)).strip().lower() in ("1", "true", "yes", "on")


# 기본값을 False 로 둔다. 운영에서 DJANGO_DEBUG 를 깜빡 안 넣으면 에러 페이지에
# 소스코드와 설정값이 그대로 노출되므로, 켜는 쪽을 명시적으로 만든다.
# 로컬 개발은 .env 의 DJANGO_DEBUG=1 로 켠다.
DEBUG = env_bool("DJANGO_DEBUG", False)

# 운영에서는 폴백을 두지 않는다. 키를 깜빡하면 서버가 기동에 실패해야 한다.
# 커밋된 기본 키로 뜨면 세션 쿠키·CSRF 토큰·비밀번호 재설정 링크가 전부
# 공개된 문자열로 서명되어 누구나 세션을 위조할 수 있다.
SECRET_KEY = os.getenv("DJANGO_SECRET_KEY", "")
if not SECRET_KEY:
    if DEBUG:
        SECRET_KEY = "django-insecure-dev-only-change-me"
    else:
        raise ImproperlyConfigured(
            "DJANGO_SECRET_KEY 환경변수가 필요합니다. "
            "(로컬 개발이면 .env 에 DJANGO_DEBUG=1 을 넣으세요.)"
        )

# 로컬 기본값은 DEBUG 일 때만 준다. 운영에서 이 폴백을 두면 도메인을 깜빡했을 때
# 프로세스는 멀쩡히 뜨고 헬스체크도 통과하지만 실제 도메인으로 온 요청은 전부
# DisallowedHost(400) 이 된다. 겉으로는 정상인데 사용자 요청만 전부 실패한다.
_allowed_default = "localhost,127.0.0.1" if DEBUG else ""
ALLOWED_HOSTS = [
    h.strip() for h in os.getenv("DJANGO_ALLOWED_HOSTS", _allowed_default).split(",") if h.strip()
]

# 배포 플랫폼이 도메인을 실행 시점에 정해주는 경우(Railway 등) 자동으로 넣는다.
# 플랫폼마다 변수명이 달라 하나씩 확인한다.
_platform_hosts = []
for _host_env in ("RAILWAY_PUBLIC_DOMAIN", "RENDER_EXTERNAL_HOSTNAME"):
    _host = (os.getenv(_host_env) or "").strip()
    if _host and _host not in ALLOWED_HOSTS:
        ALLOWED_HOSTS.append(_host)
        _platform_hosts.append(_host)

# SECRET_KEY 와 같은 이유로 기동을 막는다. 플랫폼이 도메인 변수를 항상 주는 것은
# 아니고(Railway 는 도메인을 생성해야 채워지고, 커스텀 도메인은 빠진다),
# 없는 채로 뜨면 전 요청이 400 이 되므로 배포 실패가 낫다.
if not DEBUG and not ALLOWED_HOSTS:
    raise ImproperlyConfigured(
        "DJANGO_ALLOWED_HOSTS 환경변수가 필요합니다. "
        "배포 도메인을 콤마로 구분해 넣으세요. (예: devvoca.up.railway.app)"
    )

# Django 4.0+ 는 POST 요청에 Origin 검사를 한다. https 도메인은 여기에도 있어야
# Admin 로그인이 CSRF 오류로 막히지 않는다.
#
# ALLOWED_HOSTS 전체가 아니라 플랫폼이 준 도메인만 신뢰한다. 전체를 훑으면
# ALLOWED_HOSTS=* 를 쓸 때 이 목록이 비어 Admin 로그인이 막히고, 사설 IP 가
# 섞여 있으면 의도치 않은 origin 을 신뢰하게 된다.
CSRF_TRUSTED_ORIGINS = [
    o.strip() for o in os.getenv("CSRF_TRUSTED_ORIGINS", "").split(",") if o.strip()
] + [f"https://{h}" for h in _platform_hosts]

# Django 4.0+ 는 이 목록에 스킴을 요구한다. .env 에 "devvoca.vercel.app" 처럼
# 스킴 없이 넣으면 기동은 되고 Admin 로그인에서만 403 이 나 원인 찾기가 어렵다.
CSRF_TRUSTED_ORIGINS = [
    o if "://" in o else f"https://{o}" for o in CSRF_TRUSTED_ORIGINS
]

# 운영은 프록시(Railway/Render)가 TLS 를 종료하고 앱에는 평문으로 넘긴다.
# 이 헤더 설정이 없으면 Django 가 요청을 http 로 인식한다.
if not DEBUG:
    SECURE_PROXY_SSL_HEADER = ("HTTP_X_FORWARDED_PROTO", "https")
    SESSION_COOKIE_SECURE = True
    CSRF_COOKIE_SECURE = True
    # 위 프록시 헤더를 신뢰하도록 설정했으므로 안전하게 켤 수 있다.
    # (헤더 설정 없이 켜면 프록시 뒤에서 무한 리다이렉트에 빠진다.)
    #
    # 끌 수 있게 열어둔 이유는 CI 하나다. CI 는 운영과 같은 조건(DEBUG=False)
    # 으로 돌려야 SECRET_KEY·ALLOWED_HOSTS 가드가 실제로 서는지 검증되는데,
    # 이것까지 켜면 테스트 클라이언트의 http 요청이 전부 301 로 튕겨 아무것도
    # 확인 못 한다. 기본값이 True 라 운영에서 깜빡할 자리는 없다.
    SECURE_SSL_REDIRECT = env_bool("SECURE_SSL_REDIRECT", True)
    # HSTS 는 브라우저가 기억해버려 되돌리기 어렵다. 운영 값은 Railway 변수다(1년,
    # DEPLOY.md 의 환경변수 표). 0 이면 헤더를 보내지 않는다. 하위 도메인까지는 걸지
    # 않는다(SECURE_HSTS_INCLUDE_SUBDOMAINS 기본 False). up.railway.app 의 다른 주소는
    # 남의 서비스다.
    SECURE_HSTS_SECONDS = int(os.getenv("SECURE_HSTS_SECONDS", "0"))


# 확인 링크가 가리킬 곳. 백엔드가 아니라 화면(Next) 주소다.
#
# 요청 헤더(Host)에서 뽑지 않는다. 그 값은 보내는 쪽이 지어낼 수 있어서,
# 남의 주소가 박힌 확인 링크를 우리 이름으로 발송하는 통로가 된다. 받는
# 사람은 devvoca 가 보낸 메일이라 믿고 누른다.
FRONTEND_BASE_URL = os.getenv("FRONTEND_BASE_URL", "http://localhost:3000").rstrip("/")

# 메일 발송.
#
# 이메일 변경의 본인 확인과 1년 미접속 안내가 메일로 나가서 필요하다. 없으면 그 기능만
# 못 쓰는 것이 아니라, 확인 링크가 안 가는데 화면은 "보냈습니다" 라고
# 말하는 상태가 되어, 사용자는 스팸함만 뒤지게 된다.
#
# 서비스를 코드에 박지 않고 환경변수로 갈아끼우게 둔다. 지금은 Gmail(운영은
# Gmail API, 아래 GMAIL_* 참고)이지만 하루 500통 제한이 있어, 사용자가 늘면
# 전용 서비스로 옮겨야 한다.
# 그때 고칠 곳이 .env 하나가 되도록 한다.
EMAIL_HOST = os.getenv("EMAIL_HOST", "smtp.gmail.com")
EMAIL_PORT = int(os.getenv("EMAIL_PORT", "587"))
EMAIL_USE_TLS = env_bool("EMAIL_USE_TLS", True)

# SMTP 로 보낼 때(로컬에서 앱 비밀번호를 쓸 때)만 읽힌다. 없으면 SMTP 서버가 응답을
# 멈췄을 때 정기 정리가 끝나지 않는다. 운영은 Gmail API 라 이 값이 아니라
# apps/accounts/gmail_api.py 의 TIMEOUT 이 발송 시간을 정한다.
EMAIL_TIMEOUT = 10

EMAIL_HOST_USER = os.getenv("EMAIL_HOST_USER", "")

# Gmail 은 계정 비밀번호가 아니라 앱 비밀번호를 받는다. 2단계 인증을 켠 뒤
# 발급하는 16자리다. 계정 비밀번호를 넣으면 인증이 거절된다.
EMAIL_HOST_PASSWORD = os.getenv("EMAIL_HOST_PASSWORD", "")

# 받는 사람에게 보이는 주소. 보내는 계정과 다르면 Gmail 이 거절하거나
# 스팸으로 분류하므로 기본값을 보내는 계정으로 둔다.
DEFAULT_FROM_EMAIL = os.getenv("DEFAULT_FROM_EMAIL", EMAIL_HOST_USER)

# Gmail API(HTTPS)로 보낼 때 쓰는 값. Railway Hobby 는 바깥으로 나가는
# SMTP 를 막아서 운영은 이쪽으로 보낸다(apps/accounts/gmail_api.py 머리 주석).
# 클라이언트 ID·비밀은 Google Cloud 의 "데스크톱 앱" 클라이언트이고, 갱신
# 토큰은 `manage.py gmail_token` 을 로컬에서 한 번 돌려 받는다.
GMAIL_CLIENT_ID = os.getenv("GMAIL_CLIENT_ID", "")
GMAIL_CLIENT_SECRET = os.getenv("GMAIL_CLIENT_SECRET", "")
GMAIL_REFRESH_TOKEN = os.getenv("GMAIL_REFRESH_TOKEN", "")

# 메일이 실제로 나가는지 여부.
#
# Gmail API 값이 다 있으면 그쪽, 앱 비밀번호가 있으면 SMTP, 둘 다 없으면
# 콘솔에 찍는다. 개발할 때 발송 계정 없이도 확인 링크를 볼 수 있어야 하기
# 때문이다. 보내는 주소(EMAIL_HOST_USER)는 어느 쪽이든 있어야 한다. 없으면
# From 이 webmaster@localhost 가 되어 Gmail 이 다른 주소로 바꿔 보낸다.
#
# 여기서 기동을 막지 않는다. SECRET_KEY 처럼 없으면 죽게 만들고 싶지만,
# CI 는 운영과 같은 조건(DEBUG=False)으로 `manage.py check` 와
# `makemigrations --check` 를 돌린다. 기동에서 막으면 메일과 무관한 그
# 두 단계가 먼저 깨져, 앱 비밀번호를 CI 비밀값에 넣어야만 통과한다.
# 테스트에 쓰지도 않는 실제 발송 계정을 CI 에 둘 수는 없다.
#
# 대신 보내는 자리에서 막는다(apps/accounts/mail.py). 운영에서 계정이
# 비어 있으면 메일을 보내려는 순간 오류가 나고, 화면은 "메일을 보낼 수 없다"
# 고 정확히 말한다. 메일이 콘솔로 빠져 사용자가 스팸함을 뒤지는 상황만
# 막으면 되고, 그것은 발송 시점에 막는 것으로 충분하다.
if EMAIL_HOST_USER and GMAIL_CLIENT_ID and GMAIL_CLIENT_SECRET and GMAIL_REFRESH_TOKEN:
    EMAIL_BACKEND = "apps.accounts.gmail_api.GmailApiBackend"
elif EMAIL_HOST_USER and EMAIL_HOST_PASSWORD:
    EMAIL_BACKEND = "django.core.mail.backends.smtp.EmailBackend"
else:
    EMAIL_BACKEND = "django.core.mail.backends.console.EmailBackend"

# 운영에서 500 이 나면 보내는 계정(운영자 Gmail)으로 알린다. 그동안은 ADMINS 가
# 없어서 오류가 나도 아무도 몰랐다. 받는 곳을 따로 두지 않고 보내는 계정으로
# 하는 이유: 운영자가 한 사람이고, 새 환경변수를 두면 Railway 설정을 또 맞춰야
# 한다. 보내는 계정이 없으면(로컬·CI) 비워서 아무 데도 안 보낸다.
ADMINS = [("DeVoca", EMAIL_HOST_USER)] if EMAIL_HOST_USER else []
SERVER_EMAIL = DEFAULT_FROM_EMAIL
EMAIL_SUBJECT_PREFIX = "[DeVoca 오류] "

# Django 기본 로그 설정을 그대로 쓰고, 오류 메일을 보내는 처리기만 바꾼다. 바꾼
# 처리기는 처리하지 못한 예외만, 같은 것은 한 시간에 한 통, 회원 정보 없는 짧은
# 알림으로 보낸다. 이유는 apps/accounts/error_mail.py 머리 주석.
LOGGING = copy.deepcopy(DEFAULT_LOGGING)
LOGGING["handlers"]["mail_admins"]["class"] = (
    "apps.accounts.error_mail.ThrottledAdminEmailHandler"
)

# SENTRY_DSN 이 있으면(운영) 오류를 Sentry 로도 보낸다. 무엇을 빼고 보내는지는 config/sentry.py.
sentry.init()


INSTALLED_APPS = [
    "django.contrib.admin",
    "django.contrib.auth",
    "django.contrib.contenttypes",
    "django.contrib.sessions",
    "django.contrib.messages",
    "django.contrib.staticfiles",
    # 서드파티
    "rest_framework",
    # rest_framework.authtoken 은 11-13 에 뺐다. 로그인 토큰은 accounts.LoginToken 이다.
    # 운영 DB 의 그 앱 표(authtoken_token)와 마이그레이션 기록도 같은 날 지웠다.
    "django_filters",
    "corsheaders",
    # 로컬 앱
    "apps.accounts",
    "apps.vocab",
    # 개념 주제(TCP와 UDP 같은 것). 그림이 있는 카드 묶음이라 단어·문장과 모양이 다르다.
    "apps.concepts",
    # 학습 기록·점수. 단어에도 문장에도 붙지 않는 도메인이라 따로 둔다.
    "apps.learning",
    # AI 콘텐츠 생성. 관리자 배치 전용 - 사용자 요청 경로에서 호출하지 않는다.
    "apps.ai_pipeline",
    # 폰 공부 알림(FCM). 학습 기록을 읽어 보낼 문구를 고른다.
    "apps.push",
]

MIDDLEWARE = [
    # 맨 앞이어야 한다. 뒤의 SecurityMiddleware 가 Railway 의 배포 확인 요청을
    # 400·301 로 돌려보낸다(config/healthz.py).
    "config.healthz.healthz_middleware",
    "django.middleware.security.SecurityMiddleware",
    # whitenoise 는 SecurityMiddleware 바로 다음이어야 한다(공식 권장 위치).
    # 이게 없으면 DEBUG=False 인 배포 환경에서 Admin 의 CSS 가 전부 깨진다.
    "whitenoise.middleware.WhiteNoiseMiddleware",
    # 본문을 읽는 어떤 것보다 앞이어야 한다(CSRF 검사도 본문을 읽는다). 위 둘은 본문을 안
    # 읽고, 그 뒤에 두어야 413 응답에도 보안 머리(nosniff, HSTS)가 붙는다. config/body_limit.py
    "config.body_limit.body_limit_middleware",
    # 쿼리 문자열이나 폼 값을 읽는 어떤 것보다 앞이어야 한다(CSRF 검사도 폼 값을 읽는다). config/charset.py
    "config.charset.utf8_only_middleware",
    "django.contrib.sessions.middleware.SessionMiddleware",
    "corsheaders.middleware.CorsMiddleware",
    "django.middleware.common.CommonMiddleware",
    "django.middleware.csrf.CsrfViewMiddleware",
    "django.contrib.auth.middleware.AuthenticationMiddleware",
    "django.contrib.messages.middleware.MessageMiddleware",
    "django.middleware.clickjacking.XFrameOptionsMiddleware",
]

ROOT_URLCONF = "config.urls"

TEMPLATES = [
    {
        "BACKEND": "django.template.backends.django.DjangoTemplates",
        "DIRS": [],
        "APP_DIRS": True,
        "OPTIONS": {
            "context_processors": [
                "django.template.context_processors.request",
                "django.contrib.auth.context_processors.auth",
                "django.contrib.messages.context_processors.messages",
            ],
        },
    },
]

WSGI_APPLICATION = "config.wsgi.application"


# Database
#
# 우선순위: DATABASE_URL > USE_SQLITE > 개별 POSTGRES_* 변수
#
# 배포 플랫폼(Railway/Render/Heroku)은 DB 를 붙이면 DATABASE_URL 한 줄을 주입한다.
# 그걸 그대로 받으면 플랫폼을 옮겨도 코드를 고칠 일이 없다.
_database_url = os.getenv("DATABASE_URL", "").strip()

if _database_url:
    import dj_database_url

    DATABASES = {
        "default": dj_database_url.parse(
            _database_url,
            conn_max_age=600,          # 커넥션 재사용 (매 요청 새로 맺지 않는다)
            conn_health_checks=True,   # 끊긴 커넥션을 재사용해 500 나는 것을 막는다
        )
    }
elif env_bool("USE_SQLITE", False):
    # Docker 없이 빠르게 돌려볼 때만. 운영에서는 쓰지 않는다.
    DATABASES = {
        "default": {
            "ENGINE": "django.db.backends.sqlite3",
            "NAME": BASE_DIR / "db.sqlite3",
        }
    }
else:
    DATABASES = {
        "default": {
            "ENGINE": "django.db.backends.postgresql",
            "NAME": os.getenv("POSTGRES_DB", "devvoca"),
            "USER": os.getenv("POSTGRES_USER", "devvoca"),
            "PASSWORD": os.getenv("POSTGRES_PASSWORD", "devvoca"),
            "HOST": os.getenv("POSTGRES_HOST", "127.0.0.1"),
            # 5433 인 이유: 이 PC 는 호스트에 PostgreSQL 이 이미 5432 를 쓰고 있어
            # 컨테이너를 5433 으로 내보냈다. 기본값을 5432 로 두면 .env 없이 돌릴 때
            # 에러 없이 엉뚱한 DB(호스트의 것)에 붙는다.
            "PORT": os.getenv("POSTGRES_PORT", "5433"),
        }
    }

# DB 에 연결을 맺는 데 5초까지만 기다린다. 모든 명령에 건다. 웹 서버는 스레드
# 여덟 개로 요청을 받는데, DB 가 멈추면 연결을 기다리는 요청이 스레드를 붙잡는다.
# 접속 주소에 connect_timeout 이 이미 있으면 그 값을 둔다.
# 쿼리 하나의 상한은 웹 서버에만 config/wsgi.py 가 건다(10초).
if DATABASES["default"]["ENGINE"] == "django.db.backends.postgresql":
    DATABASES["default"].setdefault("OPTIONS", {}).setdefault("connect_timeout", 5)


# 사용자 모델을 갈아끼운다. 로그인 키가 username 이 아니라 email 이다.
#
# 이 설정은 프로젝트 시작 시점에 정하라는 것이 Django 공식 권고다. 테이블이
# 이미 생긴 뒤에 바꾸면 auth_user 를 참조하는 외래키를 손으로 옮겨야 한다.
# 학습 기록이나 즐겨찾기가 사용자를 참조하기 시작하면 그 비용이 훨씬 커지므로
# 지금 바꾼다.
#
# 이미 만든 DB 에 적용할 때 할 일:
#   1. accounts 로 슈퍼유저를 다시 만든다(옛 auth_user 계정은 넘어오지 않는다)
#   2. django_admin_log.user_id 가 auth_user 를 계속 참조하므로 다시 걸어준다.
#      안 하면 두 번째 검수자가 Admin 에서 저장할 때 IntegrityError 가 난다.
#      제약 이름은 환경마다 다르니 먼저 확인한다:
#        SELECT conname FROM pg_constraint
#         WHERE contype='f' AND confrelid='auth_user'::regclass;
AUTH_USER_MODEL = "accounts.User"

# 구글 로그인. 없으면 그 기능만 못 쓰고 나머지는 그대로 돈다 -
# SECRET_KEY 처럼 기동을 막지 않는다.
GOOGLE_CLIENT_ID = os.getenv("GOOGLE_CLIENT_ID", "")
GOOGLE_CLIENT_SECRET = os.getenv("GOOGLE_CLIENT_SECRET", "")

# Next 서버가 백엔드에 실제 접속 IP 를 넘길 때 같이 싣는 비밀값(apps.accounts.throttles 의
# came_through_next). Vercel 의 같은 이름 환경변수와 같아야 한다. 비면 넘겨받은 IP 를 믿지
# 않는다. 그러면 가입·로그인과 로그인하지 않은 사람의 판·낱개 채점·순위표·소리내어 읽기에서
# 웹 사용자를 접속 IP 가 아니라 Next 서버의 주소로 센다(바로 아래 설정).
RELAY_SECRET = os.getenv("RELAY_SECRET", "")

# Railway 앞단이 붙이는 X-Real-IP 를 접속 IP 로 믿을지(apps.accounts.throttles 의
# edge_ip_bucket). Next 를 거치지 않고 바로 온 요청(Android 앱)을 IP 별로 세는 데 쓴다.
# Railway 가 공개 도메인을 붙여 준 서비스에서만 믿는다. 그 밖(로컬, 테스트, 다른 플랫폼)
# 에서는 이 머리가 보낸 사람이 적은 그대로일 수 있어, 믿으면 IP 를 지어 보내 요청 제한을
# 피한다.
EDGE_CLIENT_IP_TRUSTED = bool(os.getenv("RAILWAY_PUBLIC_DOMAIN", "").strip())


def _android_version_code(key: str, default: int) -> int:
    """환경변수에서 Android versionCode 를 읽는다. 틀린 값이면 기동을 막는다.

    Play 가 받는 범위(1 이상 2100000000 이하)의 정수만 받는다. int() 에 그대로 넘기면
    "1_0"(10), 전각 숫자, 음수도 통과해서 오타가 조용히 다른 버전이 된다.
    """
    raw = os.getenv(key, str(default)).strip()
    # 길이를 먼저 본다. 수천 자리 숫자는 int() 가 자릿수 제한에 걸려 ValueError 로 죽는다.
    well_formed = raw.isascii() and raw.isdigit() and len(raw) <= 10
    if not well_formed or not 1 <= int(raw) <= 2_100_000_000:
        raise ImproperlyConfigured(f"{key} 는 1 이상 2100000000 이하의 정수여야 합니다.")
    return int(raw)


# Android 앱이 켤 때 묻는 버전(config/app_version.py). versionCode 는 Play 가 새 버전을
# 가리는 정수다. 앱은 자기 값이 MIN 보다 작으면 업데이트 안내 화면만 보인다.
#
# 기본값 3 은 Kotlin 으로 다시 만드는 앱의 첫 버전이다. 지금 Play 에 있는 앱(웹을 감싼
# TWA, versionCode 2)은 이 주소를 부르지 않으므로 MIN 이 3 이어도 막히지 않는다.
#
# LATEST 는 Play 에 공개된 버전이다. 새 버전을 공개한 뒤에 올린다. MIN 은 LATEST 보다
# 클 수 없다. Play 에 없는 버전을 요구하면 모든 사용자가 받을 업데이트가 없는 채로 막히기
# 때문이다. 그래서 그런 값이면 기동을 막는다. 새 배포가 뜨지 않으면 Railway 는 옛 배포로
# 계속 받는다(DEPLOY.md 의 Healthcheck).
ANDROID_MIN_VERSION_CODE = _android_version_code("ANDROID_MIN_VERSION_CODE", 3)
ANDROID_LATEST_VERSION_CODE = _android_version_code("ANDROID_LATEST_VERSION_CODE", 3)
if ANDROID_MIN_VERSION_CODE > ANDROID_LATEST_VERSION_CODE:
    raise ImproperlyConfigured(
        "ANDROID_MIN_VERSION_CODE 가 ANDROID_LATEST_VERSION_CODE 보다 큽니다. "
        "Play 에 공개된 버전보다 높은 버전을 요구하면 모든 사용자가 앱을 못 씁니다."
    )
ANDROID_STORE_URL = "https://play.google.com/store/apps/details?id=com.devvoca.app"

# 개념 카드 소리를 둔 Railway 버킷(apps/concepts/audio.py). 운영에서는 버킷 변수를 참조로 건다
# (DEPLOY.md). 이름이 비어 있으면 주제 상세의 audio 가 모두 null 이고 앱은 소리 없이 넘긴다.
TOPIC_AUDIO_BUCKET = {
    "endpoint": os.getenv("TOPIC_AUDIO_ENDPOINT", ""),
    "name": os.getenv("TOPIC_AUDIO_BUCKET", ""),
    "key_id": os.getenv("TOPIC_AUDIO_KEY_ID", ""),
    "secret": os.getenv("TOPIC_AUDIO_SECRET", ""),
}

AUTH_PASSWORD_VALIDATORS = [
    {"NAME": "django.contrib.auth.password_validation.UserAttributeSimilarityValidator"},
    {"NAME": "django.contrib.auth.password_validation.MinimumLengthValidator"},
    {"NAME": "django.contrib.auth.password_validation.CommonPasswordValidator"},
    {"NAME": "django.contrib.auth.password_validation.NumericPasswordValidator"},
]


LANGUAGE_CODE = "ko-kr"
TIME_ZONE = "Asia/Seoul"
USE_I18N = True
USE_TZ = True

STATIC_URL = "static/"
# collectstatic 이 파일을 모으는 자리. 배포 시 이 명령을 돌려야 Admin CSS 가 나온다.
STATIC_ROOT = BASE_DIR / "staticfiles"

STORAGES = {
    "staticfiles": {
        # 압축만 하고 파일명 해시(매니페스트)는 쓰지 않는다.
        #
        # Manifest 계열은 staticfiles.json 이 없으면 템플릿 렌더링 때 ValueError 로
        # 500 이 난다. 그런데 collectstatic 은 배포 플랫폼에 따라 web 프로세스와
        # 다른 컨테이너에서 돌 수 있어(Railway 의 release 커맨드가 그렇다) 만든
        # 매니페스트가 전달되지 않는다. 기동은 되고 페이지만 죽는 형태라 발견이 늦다.
        #
        # 캐시 버스팅이 필요해지면 collectstatic 을 빌드 단계(Dockerfile/Nixpacks)로
        # 옮겨 이미지에 구운 뒤 CompressedManifestStaticFilesStorage 로 올린다.
        "BACKEND": "whitenoise.storage.CompressedStaticFilesStorage",
    },
}

DEFAULT_AUTO_FIELD = "django.db.models.BigAutoField"


# Next.js 개발 서버에서 오는 요청 허용
CORS_ALLOWED_ORIGINS = [
    o.strip()
    for o in os.getenv("CORS_ALLOWED_ORIGINS", "http://localhost:3000").split(",")
    if o.strip()
]

# 시도 횟수를 세는 자리.
#
# 기본값(프로세스 메모리)을 그대로 두면 워커마다 따로 센다. 워커가 둘이면
# 실제 한도가 두 배이고, 재시작하면 0으로 돌아간다. 제한을 걸어둔 의미가
# 그만큼 줄어든다.
#
# DB 를 쓰는 이유: Postgres 가 이미 있어 새로 붙일 것이 없다. 캐시 테이블은
# createcachetable 로 만든다. 트래픽이 늘어 이것이 부담이 되면 그때
# 공유 캐시(Redis)로 옮긴다.
CACHES = {
    "default": {
        # Django 의 DatabaseCache 에서 set 만 한 문장으로 바꾼 것(config/throttle_cache.py).
        "BACKEND": "config.throttle_cache.ThrottleDatabaseCache",
        "LOCATION": "throttle_cache",
        # 이 수를 넘으면 만료된 행을 지운다. 살아 있는 카운터는 넘쳐도 지우지
        # 않는다(config/throttle_cache.py 의 _cull). Django 기본은 키 이름순으로
        # 앞 1/3 을 지우는데, 그러면 행을 채운 쪽이 노리던 계정의 카운터를 밀어내
        # 제한을 풀 수 있었다. 관리자 로그인 카운터가 이름순 맨 앞이다.
        #
        # 여기 들어오는 것은 요청 제한 카운터뿐이다. 대부분 1분, 가입·로그인의
        # 접속 IP 카운터는 1시간이면 만료된다. 만료된 행은 스스로 안 지워져서
        # 넘쳤을 때와 daily_cleanup 이 치운다. 넉넉히 잡아도 된다.
        #
        # 되돌리기 방어는 캐시에 두지 않는다. 캐시는 지워져도 되는 값을 두는
        # 곳이라(Django 캐시는 넘치면 살아 있는 항목도 지운다), 저장소를 바꾸는
        # 순간 공격자가 항목을 채워 방어를 열 수 있다. 그래서
        # apps.learning.models.RoundStep 표에 둔다.
        #
        # 넘쳤는지는 set 100번에 한 번꼴로만 센다(config/throttle_cache.py). 그 사이 표가 이 값을
        # 조금 넘을 수 있다.
        "OPTIONS": {"MAX_ENTRIES": 20000},
    },
    # 익히기 목록의 전체 개수(apps.vocab.pagination). 단어 100만 개면 셀 때마다
    # 55ms 라 5분 동안 기억한다. 기억한 값을 쓰는 것은 앞쪽 쪽뿐이고, 낡았을 때
    # 무엇이 틀릴 수 있는지는 pagination 머리말에 있다.
    #
    # 서버 프로세스 메모리에 둔다. 작업자(gunicorn worker)마다 따로 센다. 센
    # 시각이 달라서, 단어가 공개·삭제된 뒤 5분 안에는 작업자마다 다른 개수를
    # 줄 수 있다. 재시작하면 비고 다음 요청이 다시 센다. 기본 상한 300개를
    # 넘으면 오래 안 쓴 것부터 지워서, 검색어를 바꿔 가며 채워도 메모리는
    # 늘지 않고 다시 세는 일만 는다.
    #
    # 위의 요청 제한 표에 두지 않는 이유: 검색어를 바꿔 가며 채우면 그만큼 표가
    # 커진다. 그 표는 로그인 시도 카운터를 지키려고 넘쳐도 살아 있는 행을 안
    # 지운다. Redis 는 다른 서버에 다녀와야 해서 이 용도로는 메모리보다 느리다.
    #
    # 테스트에서는 기억하지 않는다(DummyCache). 테스트마다 DB 는 되돌려지는데
    # 메모리는 남아, 앞 테스트에서 센 개수가 다음 테스트의 같은 목록에 나온다.
    # 기억하는 동작은 vocab/tests_list_count.py 가 이 설정을 바꿔 시험한다.
    "counts": {
        "BACKEND": (
            "django.core.cache.backends.dummy.DummyCache"
            if sys.argv[1:2] == ["test"]
            else "django.core.cache.backends.locmem.LocMemCache"
        ),
        "LOCATION": "list-counts",
        "TIMEOUT": 300,
    },
    # 순위표 상위 20명의 순서와 점수(apps.learning.leaderboards). 셋 다 전 사용자를 모아 정렬하는
    # 집계라 순위표 요청마다 돌리면 비싸다. 10초 동안 기억한다. 작업자마다 따로 기억해서, 다른
    # 사람의 점수는 작업자에 따라 최대 10초 늦게 보인다(사용자 결정 11-25). 내 기록, 이름·그림,
    # 탈퇴는 늦지 않는다(leaderboards.build 가 요청마다 새로 읽는다).
    # 테스트에서는 기억하지 않는다(위 counts 와 같은 이유).
    "boards": {
        "BACKEND": (
            "django.core.cache.backends.dummy.DummyCache"
            if sys.argv[1:2] == ["test"]
            else "django.core.cache.backends.locmem.LocMemCache"
        ),
        "LOCATION": "board-top",
        "TIMEOUT": 10,
    },
    # 문제를 낼 때 고를 후보 번호(apps.vocab.sampling.pick_pooled). 조건마다(검수된 단어,
    # 분류별 단어, 상황이 있는 문장 등) 번호 전체를 5분 동안 기억해, 고를 때마다 DB 에 후보를
    # 묻지 않는다. 새로 검수된 콘텐츠는 작업자마다 최대 5분 늦게 문제에 나온다. 검수가
    # 취소된 것은 늦지 않는다(고른 행을 읽을 때 검수 조건을 다시 건다).
    # 21개 미만인 작은 조건(?item=, 일일공부 묶음)은 기억하지 않는다(sampling.POOL_MIN).
    # 들어오는 조건은 분류·유형·난이도·상황 조합이라 기본 칸 수(300) 안이다.
    # 테스트에서는 기억하지 않는다(위 counts 와 같은 이유).
    "pools": {
        "BACKEND": (
            "django.core.cache.backends.dummy.DummyCache"
            if sys.argv[1:2] == ["test"]
            else "django.core.cache.backends.locmem.LocMemCache"
        ),
        "LOCATION": "quiz-pools",
        "TIMEOUT": 300,
    },
}

REST_FRAMEWORK = {
    "EXCEPTION_HANDLER": "config.exceptions.exception_handler",
    # 셋 다 DRF 기본을 이어받아, 짝 없는 대리 문자(셋 모두)와 너무 깊게 겹친 JSON(JSON 파서)을
    # 500 대신 400 으로 돌려보낸다(config/parsers.py). 순서는 DRF 기본과 같다.
    "DEFAULT_PARSER_CLASSES": [
        "config.parsers.SafeJSONParser",
        "config.parsers.SafeFormParser",
        "config.parsers.SafeMultiPartParser",
    ],
    "DEFAULT_PAGINATION_CLASS": "rest_framework.pagination.PageNumberPagination",
    "PAGE_SIZE": 20,
    # 토큰이 먼저다. API 요청은 Next 서버가 Authorization 헤더로 보낸다.
    #
    # DRF 는 첫 번째 클래스의 인증 방식으로 401/403 을 가른다. 세션을 앞에
    # 두면 로그인 안 한 요청이 401 대신 403 이 되고, 401 을 보고 "로그아웃
    # 상태로 그리기" 를 판단하는 프론트의 분기가 깨진다.
    #
    # 세션도 남겨두는 이유: Admin 에 로그인한 직원이 세션으로 API 를 부르는 길이
    # 운영에도 있다(views 의 로그아웃·이메일 변경 신청). 로컬(DEBUG)의 DRF 브라우저
    # 화면도 세션으로 돈다.
    "DEFAULT_AUTHENTICATION_CLASSES": [
        # 기본 TokenAuthentication 은 사용자 행 전체를 읽어 프로필 사진
        # 바이트까지 가져오고, 로그인한 사람의 모든 요청이 그 비용을 낸다.
        # 자세한 것은 SlimTokenAuthentication 주석 참고.
        "apps.accounts.authentication.SlimTokenAuthentication",
        "rest_framework.authentication.SessionAuthentication",
    ],
    # 새 API 가 permission_classes 를 빠뜨리면 누구나 부를 수 있게 되는 것을 막는다.
    # 지금 있는 API 는 모두 직접 정해 두었다(공개할 것은 AllowAny 나 ReadOnly 로).
    "DEFAULT_PERMISSION_CLASSES": ["rest_framework.permissions.IsAuthenticated"],
    # DRF 의 브라우저 화면(HTML)은 로컬에서만 켠다. 운영에서 그 화면으로 API 를 볼 사람이
    # 없고, 켜 두면 누구나 브라우저로 열어 API 목록과 입력 양식을 볼 수 있다.
    "DEFAULT_RENDERER_CLASSES": ["rest_framework.renderers.JSONRenderer"]
    + (["rest_framework.renderers.BrowsableAPIRenderer"] if DEBUG else []),
    # 속도 제한은 여기 두지 않는다. 이 구조에서는 오히려 해가 된다.
    #
    # 브라우저가 백엔드를 직접 부르지 않는다. 목록은 서버 컴포넌트가,
    # 문제풀기는 /api/quiz 중계가 대신 부른다. 그래서 백엔드가 보는
    # 요청자 주소는 항상 Next 서버 하나다. IP 로 세는 제한을 걸면
    # 접속자 전원이 한 통에 담겨, 한 사람이 빠르게 눌러도 나머지가
    # 429 를 받는다. 막고 싶은 반복 호출도 같은 통을 쓰니 구분되지 않는다.
    #
    # 다만 로그인·가입과, 로그인하지 않은 사람의 판·낱개 채점·순위표·소리내어
    # 읽기는 예외다(뒤의 것은 apps.accounts.throttles.PerUserOrIpThrottle).
    #
    # 로그인·가입은 먼저 제출된 이메일로 센다(한 계정의
    # 비밀번호를 무한히 추측하는 것). 이메일마다 한 번씩 던지는 것은 이메일
    # 카운터로 못 막아서 접속 IP 로도 센다. 웹은 Next 서버가 비밀값과 함께
    # 실어 보낸 IP 를 믿는다(apps.accounts.throttles 의 came_through_next).
    # Next 를 거치지 않고 바로 온 요청(Android 앱, 그리고 백엔드를 직접 두드리는
    # 봇)은 Railway 앞단이 붙인 IP 로 센다(edge_ip_bucket). Railway 밖에서는 그
    # IP 를 믿지 않고 한 통으로 센다.
    #
    # 테스트에서는 넉넉하게 둔다. 테스트는 사람보다 훨씬 빠르게 요청해서
    # 운영 값이면 관계없는 테스트까지 429 로 막힌다.
    #
    # 설정을 None 으로 끄지 않는 이유: DRF 는 스로틀 인스턴스를 만들 때
    # 이 값을 한 번 읽고 굳혀서, 나중에 override_settings 로 켜도 안
    # 돌아온다. 제한 자체를 확인하는 테스트가 아무것도 확인하지 못한 채
    # 통과한다.
    "DEFAULT_THROTTLE_RATES": {
        "auth_email": "1000/min" if sys.argv[1:2] == ["test"] else "10/min",
        # 같은 이메일의 시간당 상한. 분당 10회만 있으면 IP 를 바꿔 가며 하루 1만 4천 번을
        # 댈 수 있다(apps.accounts.throttles 의 EmailHourlyThrottle).
        "auth_email_hour": "1000/min" if sys.argv[1:2] == ["test"] else "30/hour",
        # Admin 로그인. 관리자는 한두 명이고 자주 로그인하지 않는다. 같은 계정은 API
        # 로그인(auth_email_hour)으로도 대볼 수 있어 비밀번호 추측의 실제 상한은 둘의 합이다.
        # 로그인해 본 브라우저는 기기마다 같은 값으로 따로 센다(AdminLoginThrottle). 그
        # 쿠키를 훔친 사람은 쿠키 하나당 이만큼 더 대볼 수 있다.
        "admin_login": "1000/min" if sys.argv[1:2] == ["test"] else "10/hour",
        # 기기 쿠키 없이 들어온 Admin 로그인 시도 전체(AdminLoginTotalThrottle). 이메일을 바꿔
        # 가며 보내도 이 수를 넘지 못한다. 관리자가 새 브라우저에서 몇 번 틀려도 남는 값이다.
        "admin_login_total": "1000/min" if sys.argv[1:2] == ["test"] else "30/hour",
        # 구글 로그인도 접속 IP 마다 센다(apps.accounts.throttles 의 GoogleIpThrottle,
        # 아래 signup_ip·login_ip 와 같은 방식). 통은 login_ip 와 따로다. 로컬(DEBUG)은
        # RELAY_SECRET 이 없어 모두 direct 한 통에 들므로 넉넉하게 둔다.
        "google_ip": "1000/min" if sys.argv[1:2] == ["test"] or DEBUG else "60/hour",
        # 가입·로그인을 접속 IP 로도 센다(apps.accounts.throttles 의 SignUpIpThrottle,
        # LoginIpThrottle). 휴대폰 통신사나 강의실·회사는 여러 사람이 같은 IP 를 쓰므로
        # 사람 기준으로 넉넉하게 잡는다(강의실 30명이 한 시간에 같이 가입해도 된다).
        # 로컬(DEBUG)과 테스트는 RELAY_SECRET 도 Railway 앞단도 없어 모든 요청이 한 통
        # ("direct")에서 이 값을 나눠 쓴다. 그래서 테스트처럼 넉넉하게 둔다.
        "signup_ip": "1000/min" if sys.argv[1:2] == ["test"] or DEBUG else "30/hour",
        "login_ip": "1000/min" if sys.argv[1:2] == ["test"] or DEBUG else "60/hour",
        # 이메일 변경 신청. 확인 메일이 나가는 자리라 낮게 잡는다 - 반복해서
        # 신청하면 우리 이름으로 남의 메일함을 채우는 통로가 된다. 계정별로 센다.
        # 분당 5회였을 때는 계정 하나로 시간당 300통을 보낼 수 있었다. 현재 비밀번호를
        # 틀린 신청도 세므로(제한이 입력 검사보다 먼저 돈다) 오타 몇 번에 한 시간씩
        # 막히지 않게 5회로 둔다. 메일 총량은 아래 전체 상한이 막는다.
        "email_change": "2000/min" if sys.argv[1:2] == ["test"] else "5/hour",
        # 서비스 전체 상한. 하루 360통이라 Gmail 하루 한도(약 500통) 안에서 오류 알림과
        # 삭제 안내 몫이 남는다(apps.accounts.throttles 의 EmailChangeTotalThrottle).
        "email_change_total": "2000/min" if sys.argv[1:2] == ["test"] else "15/hour",
        # 확인 링크를 쓰는 쪽은 로그인이 없어 통 하나를 모두가 나눠 쓴다.
        # 좁게 잡으면 아무나 그 통을 태워 전원을 막는 스위치가 되므로 넉넉히
        # 잡는다(이유는 apps.accounts.throttles 에 적어뒀다). 서명을 맞히는
        # 것은 이 정도 횟수로 될 일이 아니라 무차별 시도는 그대로 막힌다.
        "email_change_confirm": "2000/min" if sys.argv[1:2] == ["test"] else "120/min",
        # 비밀번호 재설정 숫자 받기(apps.accounts.password_reset). 메일이 나가는 자리다.
        # 전체 상한은 메일을 실제로 보낼 때만 센다. 이메일 변경 전체(15)와 합쳐 하루
        # 480통이라 Gmail 하루 한도(약 500통) 안에 든다. 둘 다 꽉 차는 날은 삭제 안내와
        # 오류 알림 몫이 하루 20통쯤 남는다. 접속 IP 는 같은 IP 를 여럿이 쓰는 경우를
        # 생각해 넉넉히 둔다.
        "password_reset_email": "2000/min" if sys.argv[1:2] == ["test"] else "3/hour",
        "password_reset_total": "2000/min" if sys.argv[1:2] == ["test"] else "5/hour",
        "password_reset_ip": "2000/min" if sys.argv[1:2] == ["test"] or DEBUG else "10/hour",
        # 숫자 넣기. 이메일당 시간당 5번이 숫자 추측의 상한이다(password_reset 머리말의
        # "맞힐 확률"). 숫자 하나당 틀린 횟수는 password_reset.MAX_ATTEMPTS 가 따로 막는다.
        "password_reset_confirm_email": "2000/min" if sys.argv[1:2] == ["test"] else "5/hour",
        "password_reset_confirm_ip": "2000/min" if sys.argv[1:2] == ["test"] or DEBUG else "30/hour",
        # 비밀번호 변경. 현재 비밀번호를 대조하는 자리라 반복해서 찔러볼 수
        # 있다. 로그인 통(auth_email)과 따로 두는 이유는 세는 단위가 달라서다 -
        # 저쪽은 이메일, 여기는 이미 로그인한 계정이다.
        "password_change": "2000/min" if sys.argv[1:2] == ["test"] else "5/min",
        # 이름·아바타 저장. 사람이 분당 서른 번 저장할 일은 없다.
        "profile_update": "2000/min" if sys.argv[1:2] == ["test"] else "30/min",
        # 사진 올리기. 요청 하나가 5MB 를 받아 Pillow 로 열고 줄이는,
        # 이 앱에서 제일 비싼 자리다. 사람이 프로필 사진을 고르는 일은
        # 몇 번 안 되므로 스무 번이면 넉넉하다.
        "avatar_photo": "2000/min" if sys.argv[1:2] == ["test"] else "20/min",
        # 판은 로그인한 사람을 계정별로 가른다(apps.learning.throttles 참고).
        # 90초짜리 판이라 열고 닫기는 한 사람당 분당 하나꼴이면 충분하다.
        "round_start": "2000/min" if sys.argv[1:2] == ["test"] else "60/min",
        "round_finish": "2000/min" if sys.argv[1:2] == ["test"] else "60/min",
        # 답하기는 한 판에 수십 번 오간다. 90초에 40문제를 풀고 곧바로
        # 다음 판을 해도 걸리지 않을 값이어야 한다. 그래도 통을 두는 이유는
        # 요청마다 RoundStep 표에 쓰고 다음 문제를 만드느라 단어·문장 표를
        # 읽기 때문이다(무작위 고르기, vocab/sampling.py).
        "round_answer": "5000/min" if sys.argv[1:2] == ["test"] else "600/min",
        # 순위표는 읽기만 한다. 막는 것은 데이터가 아니라 집계 비용이다.
        # 이 값은 순위표 하나당이다. 통을 셋으로 나눠 쓴다
        # (apps/learning/throttles.py 의 LeaderboardThrottle).
        "leaderboard": "5000/min" if sys.argv[1:2] == ["test"] else "60/min",
        # 일일공부. 하루 최대 40문제라 분당 30이면 손으로 닿지 않는다.
        # 로그인해야 쓸 수 있어 계정별로 센다.
        "daily_study": "5000/min" if sys.argv[1:2] == ["test"] else "30/min",
        # 소리내어 읽기. 로그인 없이도 쓸 수 있어, 로그인하지 않은 사람은 접속 IP
        # 별로 센다(apps/vocab/throttles.py).
        "talk_question": "5000/min" if sys.argv[1:2] == ["test"] else "60/min",
        # 채점을 출제보다 넉넉하게 둔다. 한 항목을 여러 번 읽어 보는 것이
        # 정상 사용이라 같은 값으로 두면 정상 사용자가 막힌다.
        "talk_grade": "5000/min" if sys.argv[1:2] == ["test"] else "180/min",
        # 낱개 연습(단어·문장)의 채점. 한 문제를 풀고 해설을 읽고 넘어가므로 사람은 분당
        # 스무 번도 어렵다. 로그인했으면 틀릴 때마다 오답 노트에 쓴다
        # (apps/vocab/throttles.py 의 PracticeGradeThrottle).
        "practice_grade": "5000/min" if sys.argv[1:2] == ["test"] else "120/min",
        # 답하기는 시작과 통을 나눈다. 40문제를 빠르게 푸는 것이 정상
        # 사용이라 조회·시작과 같은 통을 쓰면 판 중간에 막힌다.
        "daily_study_answer": "5000/min" if sys.argv[1:2] == ["test"] else "120/min",
        "review": "5000/min" if sys.argv[1:2] == ["test"] else "30/min",
        "review_answer": "5000/min" if sys.argv[1:2] == ["test"] else "120/min",
    },
}

# 공부 알림을 보낼 Firebase 서비스 계정 열쇠(JSON 그대로). 매시 알림 서비스(push)에만 둔다.
# 비어 있으면 send_reminders --apply 가 오류로 끝난다. DEPLOY.md "공부 알림".
FCM_SERVICE_ACCOUNT_JSON = os.getenv("FCM_SERVICE_ACCOUNT_JSON", "")
