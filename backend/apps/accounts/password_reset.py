"""비밀번호 재설정. 메일로 보낸 숫자 6자리를 앱에 넣으면 새 비밀번호를 정한다.

## 왜 링크가 아니라 숫자인가

이메일 변경은 링크를 보낸다(email_change.py). 링크는 웹 화면(/profile/email/...)이
열어 처리하는데, 재설정은 Android 앱 로그인 화면에서 시작한다. 메일 앱에서 링크를
누르면 앱이 아니라 브라우저가 열린다. 숫자는 메일을 보면서 앱에 옮겨 적으면 된다.
웹에는 재설정 화면을 만들지 않는다(웹은 새 기능을 넣지 않는다).

## 왜 서명 토큰이 아니라 표인가

숫자는 6자리라 100만 가지뿐이다. 틀린 횟수를 세지 않으면 맞힐 때까지 대볼 수 있다.
횟수를 세려면 서버에 상태가 있어야 해서 PasswordReset 표에 둔다. 캐시에 두지 않는
이유는 settings.CACHES 의 "되돌리기 방어는 캐시에 두지 않는다" 와 같다.

## 맞힐 확률

숫자 하나로 MAX_ATTEMPTS 번까지 대볼 수 있지만, 새로 받으면 틀린 횟수가 0 이 된다. 그래서
실제 상한은 넣기의 이메일 제한(password_reset_confirm_email, 시간당 5번)이다. 하루
120번이고 100만 가지 중이라 하루에 맞힐 확률은 0.012% 다. 1년 내내 계속하면 약 4% 가
되지만, 그동안 주인의 메일함에는 숫자 메일이 하루 24통씩 쌓인다. 처리방침 3절이
시도 기록을 1시간만 두기로 해서 하루 단위 상한은 두지 않는다.

## 관리자 계정

관리자 계정(is_staff, is_superuser)은 재설정을 받지 않는다. 본문은 없는 계정과 같다
(전체 상한이 찼을 때는 갈린다. throttles.PasswordResetTotalThrottle).
관리자 로그인은 기기 쿠키로 더 막아 두었는데(throttles.AdminLoginThrottle), 이 길은
숫자만 맞히면 그 문을 비켜 간다. 관리자는 서버에서 changepassword 로 바꾼다.

## 비밀번호가 없는 계정

구글로만 가입한 계정에는 숫자를 보내지 않고 "구글로 계속하기를 누르세요" 메일만 보낸다.
숫자를 받아 비밀번호를 만들게 두면, 비밀번호 변경 API 에서 막은 첫 비밀번호 만들기
(serializers.PasswordChangeSerializer)가 여기로 다시 열린다.

## 없는 이메일

가입하지 않은 이메일에도 같은 응답을 준다. 메일은 보내지 않는다. 다만 가입 API 가
"이미 가입된 이메일" 을 알려 주므로 이것만으로 가입 여부를 숨기지는 못한다.
"""

from __future__ import annotations

import secrets
from datetime import timedelta

from django.utils import timezone
from django.utils.crypto import constant_time_compare, salted_hmac

from .models import PasswordReset, User

# 숫자의 수명. 메일을 열어 앱에 옮겨 적는 데 충분하고, 새어 나간 숫자가 오래 살지 않게.
CODE_TTL = timedelta(minutes=10)

# 숫자 하나로 틀릴 수 있는 횟수. 다 쓰면 그 숫자는 지운다.
MAX_ATTEMPTS = 5

# 서명 용도를 가르는 이름. 같은 서버 키로 만든 다른 대조값과 섞이지 않게 한다.
_SALT = "accounts.password_reset"


class InvalidCode(Exception):
    """숫자가 틀렸거나, 시간이 지났거나, 받은 적이 없다."""


def _digest(user_id: int, code: str) -> str:
    """서버 키를 섞는다. 그냥 해시면 100만 가지를 다 대봐서 표의 값으로 숫자를 알아낸다."""
    return salted_hmac(_SALT, f"{user_id}|{code}", algorithm="sha256").hexdigest()


def issue_code(user: User) -> str:
    """새 숫자를 만들어 대조값을 적고 원문을 돌려준다. 앞 숫자는 죽는다."""
    code = f"{secrets.randbelow(1_000_000):06d}"
    PasswordReset.objects.update_or_create(
        user=user,
        defaults={
            "digest": _digest(user.pk, code),
            "expires_at": timezone.now() + CODE_TTL,
            "attempts": 0,
        },
    )
    return code


def use_code(user: User, code: str) -> PasswordReset:
    """숫자가 맞으면 그 행을 잠근 채 돌려준다. 부르는 쪽은 transaction.atomic 안이어야 한다.

    틀리면 횟수를 올리고, 다 쓰면 지운다. 맞아도 여기서 지우지 않는다. 새 비밀번호가
    검사에서 떨어지면 같은 숫자로 다시 보낼 수 있어야 한다. 비밀번호를 저장하면
    User.save 가 지운다.

    어느 경우든 이유를 나누지 않는다. "받은 적 없음" 과 "틀림" 을 가르면 그 이메일로
    숫자를 받았는지가 드러난다.
    """
    reset = (
        PasswordReset.objects.select_for_update()
        .filter(user=user, expires_at__gt=timezone.now())
        .first()
    )
    if reset is None:
        raise InvalidCode
    if constant_time_compare(reset.digest, _digest(user.pk, code)):
        return reset

    reset.attempts += 1
    if reset.attempts >= MAX_ATTEMPTS:
        reset.delete()
    else:
        reset.save(update_fields=["attempts"])
    raise InvalidCode


def build_code_mail(*, code: str) -> tuple[str, str]:
    """숫자 메일의 (제목, 본문). 요청한 적 없는 사람이 받을 수도 있어 할 일을 같이 적는다."""
    minutes = int(CODE_TTL.total_seconds() // 60)
    subject = "[DeVoca] 비밀번호 재설정 숫자"
    body = (
        "DeVoca 비밀번호를 다시 정하려는 요청이 있었습니다.\n"
        "앱의 비밀번호 재설정 화면에 아래 숫자를 넣어 주세요.\n\n"
        f"{code}\n\n"
        f"숫자는 {minutes}분 동안 쓸 수 있습니다. "
        f"{MAX_ATTEMPTS}번 틀리면 쓸 수 없으니 다시 받아 주세요.\n\n"
        "요청한 적이 없다면 이 메일은 지우셔도 됩니다. "
        "숫자를 넣지 않으면 비밀번호는 바뀌지 않습니다.\n"
    )
    return subject, body


def build_google_guide_mail() -> tuple[str, str]:
    """비밀번호가 없는 계정(구글로만 가입)에 보내는 안내."""
    subject = "[DeVoca] 비밀번호 재설정 안내"
    body = (
        "DeVoca 비밀번호를 다시 정하려는 요청이 있었습니다.\n"
        "이 이메일의 계정은 구글로 가입해 DeVoca 비밀번호가 없습니다. "
        "앱의 로그인 화면에서 \"구글로 계속하기\" 를 눌러 주세요.\n\n"
        "요청한 적이 없다면 이 메일은 지우셔도 됩니다.\n"
    )
    return subject, body
