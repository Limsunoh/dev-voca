"""처리방침·이용약관이 바뀐다는 알림 한 줄. Android 앱이 홈에 그대로 보인다.

처리방침 14절과 약관 3조는 바꾸면 시행 7일 전부터 화면에 알린다고 약속한다. 웹은 홈의
PolicyNotice 가 알린다. 앱은 켤 때 부르는 버전 확인 응답(app_version.py)에서 이 글을 받는다.
앱에 날짜를 넣어 두면 처리방침을 바꿀 때마다 앱을 새로 내야 하고, 업데이트하지 않은 사람은
알림을 못 본다. 그래서 글과 띄울지 말지를 서버가 정한다.

문구와 고르는 규칙은 웹의 frontend/src/components/PolicyNotice.tsx 와 같다.
"""

from __future__ import annotations

from datetime import date

from django.utils import timezone

# 원본은 웹 문서의 날짜다(frontend/src/components/LegalDoc.tsx 의 PRIVACY_CHANGE.firstChange,
# PRIVACY_CHANGE.effective, EFFECTIVE_DATE). 그쪽만 고치면 tests_policy_notice.py 가 깨진다.
# 백엔드만 따로 배포되어 실행 중에는 그 파일을 읽을 수 없다.
#
# FIRST_CHANGE 는 글에 적는 날, EFFECTIVE 는 알림을 내리는 날이다. 보통 같고, 앞 버전의 공지
# 기간 중에 새 버전을 공고하면 다르다.
PRIVACY_FIRST_CHANGE = date(2026, 12, 19)
PRIVACY_EFFECTIVE = date(2026, 12, 19)
TERMS_EFFECTIVE = date(2026, 12, 19)


def policy_notice() -> str:
    """앱 홈에 띄울 글. 바뀔 것이 없으면 빈 글자다. 날짜는 한국 시간으로 본다."""
    if timezone.localdate() >= PRIVACY_EFFECTIVE:
        return ""
    # 약관은 처리방침과 같은 날 바뀔 때만 같이 적는다.
    docs = (
        "처리방침과 이용약관이" if TERMS_EFFECTIVE == PRIVACY_EFFECTIVE else "개인정보 처리방침이"
    )
    return f"{docs} {PRIVACY_FIRST_CHANGE.month}월 {PRIVACY_FIRST_CHANGE.day}일부터 바뀝니다"
