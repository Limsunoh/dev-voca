"""앱 버전 확인 주소 /api/app/version/.

Android 앱은 웹과 달리 한 번 깔리면 사용자가 업데이트할 때까지 옛 코드로 돈다.
서버를 옛 앱이 못 알아듣게 바꿔야 할 때 그 앱을 멈춰 세울 길이 필요하다. 앱은 켤 때
이 주소를 부르고, 자기 versionCode 가 min_version_code 보다 작으면 업데이트 안내
화면만 보인다.

- min_version_code: 이보다 낮은 앱은 못 쓴다.
- latest_version_code: 지금 Play 에 올라가 있는 버전. 낮은 앱에 새 버전이 있다고
  알리는 데만 쓰고 막지는 않는다.
- store_url: 업데이트하러 갈 Play 주소.
- policy_notice: 홈에 띄울 처리방침·이용약관 변경 알림 한 줄. 없으면 빈 글자다(policy_notice.py).
  버전과는 상관없지만, 앱이 켤 때 부르는 주소가 이것 하나라 여기에 싣는다.

인자 없이 부르면 Android 의 값을 준다. 폰에 깔린 앱이 그렇게 읽으므로 이 기본
응답은 바꾸지 않는다. 다른 종류의 앱이 생기면 인자를 더해 가른다. 앱은
`?platform=android&version_code=<자기 값>` 을 실어 부르기로 했고(계획 문서의 M2),
지금은 그 값을 읽지 않는다. 나중에 특정 버전에만 다른 답을 줄 수 있게 미리 싣는
것이다.

인증 클래스를 비워 둔 이유: 기본 인증은 Authorization 머리에 만료된 토큰이 실려
오면 401 을 낸다. 오래 안 쓴 앱이 바로 그 상태다. 인증을 태우면 업데이트 안내가
가장 필요한 사람에게 이 주소가 막힌다.

응답의 네 이름은 폰에 깔린 앱이 읽는다. 바꾸거나 빼지 않는다(CLAUDE.md 의
"Kotlin 앱으로 옮기는 중").
"""

from __future__ import annotations

from django.conf import settings
from rest_framework.permissions import AllowAny
from rest_framework.request import Request
from rest_framework.response import Response
from rest_framework.views import APIView

from config.policy_notice import policy_notice


class AppVersionView(APIView):
    authentication_classes: list = []
    permission_classes = [AllowAny]

    def get(self, request: Request) -> Response:
        return Response(
            {
                "min_version_code": settings.ANDROID_MIN_VERSION_CODE,
                "latest_version_code": settings.ANDROID_LATEST_VERSION_CODE,
                "store_url": settings.ANDROID_STORE_URL,
                "policy_notice": policy_notice(),
            }
        )
