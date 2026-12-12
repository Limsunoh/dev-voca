"""앱 홈에 띄우는 처리방침 변경 알림(config/policy_notice.py).

날짜가 지나면 깨지지 않게 오늘과 시행일을 모두 테스트 안에서 정한다.
"""

from __future__ import annotations

import re
from datetime import UTC, date, datetime
from pathlib import Path
from unittest import mock
from zoneinfo import ZoneInfo

from django.conf import settings
from django.test import SimpleTestCase

from config import policy_notice as module
from config.policy_notice import policy_notice

WEB = Path(settings.BASE_DIR).parent / "frontend" / "src" / "components"
SEOUL = ZoneInfo("Asia/Seoul")
DAY = date(2027, 3, 5)


class PolicyNoticeTest(SimpleTestCase):
    def notice(self, now: datetime, *, first=DAY, effective=DAY, terms=DAY) -> str:
        with (
            mock.patch.multiple(
                module,
                PRIVACY_FIRST_CHANGE=first,
                PRIVACY_EFFECTIVE=effective,
                TERMS_EFFECTIVE=terms,
            ),
            # 실제 timezone.now() 는 UTC 로 준다. 한국 시간 그대로 넘기면 코드가 UTC 날짜로
            # 견주도록 바뀌어도 테스트가 통과한다.
            mock.patch("django.utils.timezone.now", return_value=now.astimezone(UTC)),
        ):
            return policy_notice()

    def test_시행일_전날_밤까지_뜨고_한국_시간_자정에_내려간다(self):
        self.assertEqual(
            self.notice(datetime(2027, 3, 4, 23, 59, 59, tzinfo=SEOUL)),
            "처리방침과 이용약관이 3월 5일부터 바뀝니다",
        )
        # 한국의 0시는 UTC 로 3월 4일 15시다. UTC 날짜로 보면 아홉 시간 늦게 내려간다.
        self.assertEqual(self.notice(datetime(2027, 3, 5, 0, 0, tzinfo=SEOUL)), "")
        self.assertEqual(self.notice(datetime(2027, 6, 1, tzinfo=SEOUL)), "")

    def test_약관이_그날_바뀌지_않으면_처리방침만_적는다(self):
        # 약관이 더 늦게 바뀔 수도 있다(회원에게 불리한 변경은 30일 전에 알린다).
        for terms in (date(2026, 12, 19), date(2027, 3, 28)):
            with self.subTest(terms=terms):
                self.assertEqual(
                    self.notice(datetime(2027, 3, 1, tzinfo=SEOUL), terms=terms),
                    "개인정보 처리방침이 3월 5일부터 바뀝니다",
                )

    def test_글의_날짜는_가장_먼저_바뀌는_날이고_내려가는_날은_시행일이다(self):
        # 앞 버전의 공지 기간 중에 새 버전을 공고하면 둘이 다르다(LegalDoc.tsx 의 주석).
        self.assertEqual(
            self.notice(datetime(2027, 3, 4, tzinfo=SEOUL), first=date(2027, 3, 2)),
            "처리방침과 이용약관이 3월 2일부터 바뀝니다",
        )

    def test_날짜가_웹_문서와_같다(self):
        source = (WEB / "LegalDoc.tsx").read_text(encoding="utf-8")

        def found(pattern: str) -> date:
            match = re.search(pattern, source)
            assert match, f"LegalDoc.tsx 에서 {pattern} 을 못 찾았다"
            return date(*map(int, match.groups()))

        iso = r'"(\d{4})-(\d{2})-(\d{2})"'
        hint = "LegalDoc.tsx 의 날짜를 바꿨으면 config/policy_notice.py 도 같은 날짜로 고친다."
        self.assertEqual(module.PRIVACY_FIRST_CHANGE, found(rf"firstChange: {iso}"), hint)
        self.assertEqual(module.PRIVACY_EFFECTIVE, found(rf"effective: {iso}"), hint)
        self.assertEqual(
            module.TERMS_EFFECTIVE,
            found(r'EFFECTIVE_DATE = "(\d{4})년 (\d{1,2})월 (\d{1,2})일"'),
            hint,
        )

    def test_문구가_웹_알림과_같다(self):
        source = (WEB / "PolicyNotice.tsx").read_text(encoding="utf-8")
        hint = "PolicyNotice.tsx 의 문구를 바꿨으면 config/policy_notice.py 도 같은 문구로 고친다."
        before = datetime(2027, 3, 1, tzinfo=SEOUL)
        for terms in (DAY, date(2026, 12, 19)):
            docs, tail = self.notice(before, terms=terms).split(" 3월 5일")
            self.assertIn(f'"{docs}"', source, hint)
            self.assertIn(f"{{docs}} {{month}}월 {{day}}일{tail}\n", source, hint)
