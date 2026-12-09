"""Next 를 거치지 않고 바로 온 요청(Android 앱)을 Railway 앞단의 X-Real-IP 로 세는 제한을
깨뜨려 보는 테스트(throttles.edge_ip_bucket, client_ident).

구현자가 쓴 tests_edge_ip_throttle.py 와 따로, 밖에서 할 수 있는 일을 하나씩 해 본다.

계약.
  1. settings.EDGE_CLIENT_IP_TRUSTED 가 참이면 X-Real-IP 의 맨 오른쪽 값(IPv6 는 /64)마다 따로
     센다. 거짓이면 그 머리를 보지 않고 예전처럼 "direct" 한 통이다.
  2. 비밀값(X-Next-Relay) 없이는 어떤 머리를 지어 보내도 통을 고르지 못한다. 자기 통에서
     빠져나가지도, 남의 통을 채우지도, 세지 않는 길(None)로 가지도 못한다.
  3. 같은 IP 는 웹(Next 경유)으로 오든 앱(바로)으로 오든 한 통이고, 로그인하지 않은 통의
     배수도 같다.
  4. 로그인한 사람은 계정별 그대로다.
  5. 캐시 키에 IP 원문이 남지 않는다.

부르는 곳: 가입·로그인·구글 로그인(accounts), 한 판 시작·답하기·끝내기와 순위표 셋(learning),
낱개 연습 채점 둘과 소리내어 읽기 둘(vocab). learning·vocab 주소도 이 파일에서 부른다.

learning 의 도우미는 모듈째 import 한다. 클래스를 이름으로 가져오면 이 모듈에서도 발견돼
그 테스트가 두 번 돈다(apps/learning/tests_guest_ip_throttle_dynamic.py).
"""

from __future__ import annotations

import logging
import os
import subprocess
import sys
from types import SimpleNamespace
from unittest import mock

from django.conf import settings
from django.core.cache import cache
from django.db import connection
from django.test import RequestFactory, SimpleTestCase, TestCase, override_settings
from django.utils.crypto import salted_hmac

from apps.learning import tests_guest_ip_throttle_dynamic as base
from apps.learning.throttles import LeaderboardThrottle, RoundStartThrottle
from apps.vocab import tests_guest_ip_throttle_dynamic as vocab_base

from . import throttles as account_throttles
from .google import GoogleAuthError
from .tests_ip_throttle import (
    CONSENT,
    GOOGLE_URL,
    LOGIN_URL,
    RELAY_MARK,
    SIGNUP_URL,
    mark,
    relayed,
)
from .throttles import (
    GoogleIpThrottle,
    LoginIpThrottle,
    SignUpIpThrottle,
    client_ident,
    edge_ip_bucket,
)

IP_A = "203.0.113.7"
IP_B = "198.51.100.23"
V6_A = "2001:db8:1:2::1"
WRONG_MARK = mark("wrong-relay")


def edge(value: str) -> dict[str, str]:
    """Railway 앞단이 붙이는 머리."""
    return {"HTTP_X_REAL_IP": value}


# 주소 꼴이 아닌 값. 앞단이 이런 값을 주면 direct 로 가야지 "세지 않음" 으로 가면 안 된다.
BROKEN_VALUES = [
    "",
    "   ",
    ",",
    f"{IP_A},",
    f"{IP_A}, ",
    f"{IP_A}:443",
    "[2001:db8::1]",
    "[2001:db8::1]:443",
    f"{IP_A} {IP_B}",
    f"{IP_A};{IP_B}",
    "203.000.113.007",
    "0xcb.0.113.7",
    "3405803783",
    f"{IP_A}%eth0",
    "203.0.113",
    "203.0.113.7.1",
    "999.1.1.1",
    "unknown",
    "localhost",
    "null",
    f"{IP_A}\x00",
    f"{IP_A}\r\nX-Next-Relay: {RELAY_MARK}",
    "\x00",
    "%eth0",
    "2001:db8::1%",
    "2001:db8::1%a,b",
    ":" * 8000,
    "1" * 8000,
    "1." * 4000,
    "\xb2\xb3\xb9.0.113.7",
]


def detours(real: str) -> list[dict[str, str]]:
    """실제 주소가 real 인 사람이 다른 통으로 옮겨 가 보려고 덧붙일 만한 것들."""
    return [
        {**edge(real), "HTTP_X_FORWARDED_FOR": "192.0.2.1"},
        {**edge(real), "HTTP_X_NEXT_CLIENT_IP": "192.0.2.2"},
        {**edge(real), **relayed("192.0.2.3", secret=WRONG_MARK)},
        {**edge(real), **relayed("192.0.2.4", secret="")},
        {**edge(real), "REMOTE_ADDR": "192.0.2.5"},
        {**edge(real), "HTTP_FORWARDED": "for=192.0.2.6"},
        {**edge(real), "HTTP_X_CLIENT_IP": "192.0.2.7", "HTTP_TRUE_CLIENT_IP": "192.0.2.7"},
        # 앞단이 덮어쓰지 않고 덧붙이게 바뀌면 지어 보낸 값은 왼쪽에 남는다.
        edge(f"192.0.2.8, {real}"),
        edge(f"192.0.2.9,192.0.2.10 ,{real}"),
        edge(f"unknown,{real}"),
        edge(f",{real}"),
        # 같은 주소의 다른 표기.
        edge(f" {real}\t"),
        edge(f"::ffff:{real}"),
        edge(f"0:0:0:0:0:ffff:{real}"),
    ]


def impersonations(real: str, victim: str) -> list[dict[str, str]]:
    """실제 주소가 real 인 사람이 victim 의 통을 채워 보려고 실을 만한 것들."""
    return [
        {**edge(real), "HTTP_X_FORWARDED_FOR": victim},
        {**edge(real), "HTTP_X_NEXT_CLIENT_IP": victim},
        {**edge(real), **relayed(victim, secret=WRONG_MARK)},
        {**edge(real), **relayed(victim, secret="")},
        {**edge(real), "REMOTE_ADDR": victim},
        edge(f"{victim}, {real}"),
        edge(f"{victim},{victim},{real}"),
    ]


@override_settings(EDGE_CLIENT_IP_TRUSTED=True, RELAY_SECRET=RELAY_MARK)
class EdgeIdentAbuseTest(SimpleTestCase):
    """client_ident 를 직접 불러 머리 값 하나하나가 어느 통으로 가는지 본다."""

    def setUp(self):
        # 틀린 비밀값 경고(_warn_mismatch)가 테스트 출력에 쏟아지지 않게 한다.
        logging.disable(logging.WARNING)
        self.addCleanup(logging.disable, logging.NOTSET)

    def ident(self, **meta) -> str | None:
        return client_ident(RequestFactory().post("/", **meta))

    def test_주소_꼴이_아닌_값은_전부_direct_이고_세지_않는_길로_가지_않는다(self):
        """None 은 "세지 않음" 이다. 비밀값 없이 그 길로 갈 수 있으면 제한이 없어진다."""
        for value in BROKEN_VALUES:
            with self.subTest(value=value[:40]):
                self.assertEqual(self.ident(**edge(value)), "direct")
                self.assertIsNone(edge_ip_bucket(RequestFactory().post("/", **edge(value))))
        self.assertEqual(self.ident(), "direct")

    def test_비밀값_없이는_무엇을_실어도_키가_None_이_아니다(self):
        values = [*BROKEN_VALUES, IP_A, V6_A, f"::ffff:{IP_A}", f"{IP_B}, {IP_A}"]
        extras = [
            {},
            {"HTTP_X_NEXT_CLIENT_IP": ""},
            {"HTTP_X_NEXT_CLIENT_IP": "localhost"},
            relayed("", secret=WRONG_MARK),
            relayed("localhost", secret=""),
            {"HTTP_X_NEXT_RELAY": "   "},
        ]
        for trusted in (True, False):
            with self.settings(EDGE_CLIENT_IP_TRUSTED=trusted):
                for value in values:
                    for extra in extras:
                        self.assertIsNotNone(
                            self.ident(**edge(value), **extra), (trusted, value[:40], extra)
                        )

    def test_같은_주소의_다른_표기는_한_통이다(self):
        same_v4 = [
            IP_A,
            f"  {IP_A}  ",
            f"\t{IP_A}",
            f"{IP_A}\xa0",
            f"::ffff:{IP_A}",
            "::FFFF:cb00:7107",
            f"0:0:0:0:0:ffff:{IP_A}",
            f"::ffff:{IP_A}%eth0",
        ]
        same_v6 = [
            V6_A,
            "2001:DB8:1:2::1",
            "2001:0db8:0001:0002:0000:0000:0000:0001",
            "2001:db8:1:2:ffff:ffff:ffff:ffff",
            "2001:db8:1:2::",
            "2001:db8:1:2::%eth0",
            "2001:db8:1:2::9%wlan0",
            f"2001:db8:1:2::1%{'z' * 4000}",
        ]
        for group in (same_v4, same_v6):
            want = self.ident(**edge(group[0]))
            self.assertNotEqual(want, "direct")
            for value in group:
                with self.subTest(value=value[:40]):
                    self.assertEqual(self.ident(**edge(value)), want)
        self.assertNotEqual(self.ident(**edge(IP_A)), self.ident(**edge(V6_A)))
        self.assertNotEqual(self.ident(**edge(V6_A)), self.ident(**edge("2001:db8:1:3::1")))
        self.assertNotEqual(self.ident(**edge(IP_A)), self.ident(**edge("203.0.113.8")))

    def test_지어_보낸_머리로는_자기_통에서_빠져나가지_못한다(self):
        want = self.ident(**edge(IP_A))
        for meta in detours(IP_A):
            with self.subTest(meta=meta):
                self.assertEqual(self.ident(**meta), want)

    def test_지어_보낸_머리로는_남의_통에_들어가지_못한다(self):
        mine, victim = self.ident(**edge(IP_B)), self.ident(**edge(IP_A))
        for meta in impersonations(IP_B, IP_A):
            with self.subTest(meta=meta):
                self.assertEqual(self.ident(**meta), mine)
                self.assertNotEqual(self.ident(**meta), victim)

    def test_왼쪽에_값을_아무리_붙여도_맨_오른쪽만_본다(self):
        left = ",".join(f"192.0.2.{n % 250 + 1}" for n in range(2000))
        self.assertEqual(self.ident(**edge(f"{left},{IP_A}")), self.ident(**edge(IP_A)))
        # 왼쪽이 맞는 주소여도 오른쪽이 깨졌으면 왼쪽으로 물러나지 않는다.
        self.assertEqual(self.ident(**edge(f"{IP_B},garbage")), "direct")

    def test_웹과_앱은_같은_주소면_같은_통이다(self):
        pairs = [
            (IP_A, IP_A),
            (f"::ffff:{IP_A}", IP_A),
            (IP_A, f"::ffff:{IP_A}"),
            (V6_A, "2001:db8:1:2:aaaa::9"),
            ("2001:db8:1:2::%eth0", V6_A),
        ]
        for app, web in pairs:
            with self.subTest(app=app, web=web):
                self.assertEqual(self.ident(**edge(app)), self.ident(**relayed(web)))

    def test_Next_를_거친_요청은_X_Real_IP_를_보지_않는다(self):
        # Next 를 거친 요청의 X-Real-IP 는 Vercel 서버의 주소다.
        self.assertEqual(self.ident(**relayed(IP_A), **edge(IP_B)), self.ident(**edge(IP_A)))
        # Next 가 IP 를 못 실었으면 세지 않는다. Vercel 서버의 통에 넣지 않는다.
        self.assertIsNone(self.ident(HTTP_X_NEXT_RELAY=RELAY_MARK, **edge(IP_B)))
        self.assertIsNone(self.ident(**relayed("localhost"), **edge(IP_B)))

    def test_키는_비밀값을_섞은_해시이고_주소_원문이_없다(self):
        want = salted_hmac("accounts.throttles.ip", IP_A, algorithm="sha256").hexdigest()
        self.assertEqual(self.ident(**edge(IP_A)), want)
        want6 = salted_hmac("accounts.throttles.ip", "2001:db8:1:2::/64", algorithm="sha256")
        self.assertEqual(self.ident(**edge(V6_A)), want6.hexdigest())
        for value in (IP_A, V6_A, f"::ffff:{IP_A}", f"{IP_B}, {IP_A}"):
            ident = self.ident(**edge(value))
            self.assertRegex(ident, r"\A[0-9a-f]{64}\Z")

    @override_settings(EDGE_CLIENT_IP_TRUSTED=False)
    def test_믿지_않는_곳에서는_어떤_값도_direct_다(self):
        for value in (IP_A, IP_B, V6_A, f"::ffff:{IP_A}", f"{IP_B}, {IP_A}", *BROKEN_VALUES):
            with self.subTest(value=value[:40]):
                request = RequestFactory().post("/", **edge(value))
                self.assertIsNone(edge_ip_bucket(request))
                self.assertEqual(client_ident(request), "direct")
        # Next 길은 그대로다.
        self.assertNotEqual(self.ident(**relayed(IP_A)), "direct")

    @override_settings(RELAY_SECRET="")
    def test_백엔드에_비밀값이_없어도_앱_요청은_주소별로_센다(self):
        self.assertNotEqual(self.ident(**edge(IP_A)), "direct")
        self.assertNotEqual(self.ident(**edge(IP_A)), self.ident(**edge(IP_B)))
        # 빈 비밀값을 실은 요청은 Next 로 치지 않는다. 앞단의 주소로 센다.
        self.assertEqual(
            self.ident(**relayed(IP_B, secret=""), **edge(IP_A)), self.ident(**edge(IP_A))
        )


class EdgeThrottleKeyTest(SimpleTestCase):
    """get_cache_key 를 덮거나 scope 만 다른 자식들에서 통이 섞이지 않는다."""

    def key(self, cls: type, view=None, user=None, **meta) -> str | None:
        request = RequestFactory().get("/", **meta)
        request.user = user or SimpleNamespace(is_authenticated=False)
        return cls().get_cache_key(request, view or SimpleNamespace(board_kind="weekly"))

    @override_settings(EDGE_CLIENT_IP_TRUSTED=True, RELAY_SECRET=RELAY_MARK)
    def test_순위표_키는_앱_길에서도_순위표마다_다르고_웹_길과_같다(self):
        kinds = ("weekly", "all_time", "streak")
        keys = [
            self.key(LeaderboardThrottle, view=SimpleNamespace(board_kind=k), **edge(IP_A))
            for k in kinds
        ]
        self.assertEqual(len(set(keys)), 3)
        ident = client_ident(RequestFactory().get("/", **edge(IP_A)))
        for kind, key in zip(kinds, keys):
            self.assertEqual(key, f"throttle_leaderboard_{ident}:{kind}")
            web = self.key(LeaderboardThrottle, view=SimpleNamespace(board_kind=kind),
                           **relayed(IP_A))
            self.assertEqual(key, web)
        other = self.key(LeaderboardThrottle, **edge(IP_B))
        self.assertNotIn(other, keys)

    @override_settings(EDGE_CLIENT_IP_TRUSTED=True, RELAY_SECRET=RELAY_MARK)
    def test_로그인한_사람의_키는_X_Real_IP_와_무관하다(self):
        member = SimpleNamespace(is_authenticated=True, pk=77)
        for cls in (RoundStartThrottle, LeaderboardThrottle):
            with self.subTest(throttle=cls.__name__):
                one = self.key(cls, user=member, **edge(IP_A))
                self.assertEqual(one, self.key(cls, user=member, **edge(IP_B)))
                self.assertEqual(one, self.key(cls, user=member))
                self.assertIn("u77", one)
                self.assertNotEqual(one, self.key(cls, **edge(IP_A)))

    @override_settings(EDGE_CLIENT_IP_TRUSTED=True, RELAY_SECRET=RELAY_MARK)
    def test_가입_로그인_구글은_같은_주소여도_통이_따로다(self):
        keys = {
            self.key(cls, **edge(IP_A))
            for cls in (SignUpIpThrottle, LoginIpThrottle, GoogleIpThrottle)
        }
        self.assertEqual(len(keys), 3)
        self.assertFalse(any(IP_A in key for key in keys))


@override_settings(EDGE_CLIENT_IP_TRUSTED=True, RELAY_SECRET=RELAY_MARK)
class GuestMultiplierOnEdgePathTest(TestCase):
    """learning·vocab 의 제한 클래스 전부를 DRF 처럼 요청마다 새로 만들어 돌려 본다.

    일일공부·복습처럼 로그인해야 닿는 클래스는 주소로 부를 수 없어 여기서만 드러난다.
    """

    def setUp(self):
        cache.clear()
        self.addCleanup(cache.clear)
        rate = mock.patch.object(
            account_throttles.PerUserOrIpThrottle, "get_rate", return_value="1/min"
        )
        rate.start()
        self.addCleanup(rate.stop)

    def allowed(self, cls: type, user=None, **meta) -> int:
        """몇 번까지 통과하는지 센다."""
        count = 0
        for _ in range(50):
            request = RequestFactory().get("/", **meta)
            request.user = user or SimpleNamespace(is_authenticated=False)
            if not cls().allow_request(request, SimpleNamespace(board_kind="weekly")):
                break
            count += 1
        return count

    def test_로그인하지_않은_통의_배수는_앱_길과_웹_길이_같다(self):
        classes = base.ThrottleClassContractTest.all_classes()
        self.assertEqual(len(classes), 11)
        for cls in classes:
            with self.subTest(throttle=cls.__name__):
                cache.clear()
                want = cls.guest_multiplier
                self.assertIn(want, (5, 20))
                self.assertEqual(self.allowed(cls, **edge(IP_A)), want)
                self.assertEqual(self.allowed(cls, **relayed(IP_B)), want)
                # 앱 길로 다 쓴 주소는 웹 길로 와도 남은 것이 없다. 반대도 같다.
                self.assertEqual(self.allowed(cls, **relayed(IP_A)), 0)
                self.assertEqual(self.allowed(cls, **edge(IP_B)), 0)
                member = SimpleNamespace(is_authenticated=True, pk=5)
                self.assertEqual(self.allowed(cls, user=member, **edge(IP_A)), 1)

    def test_믿지_않는_곳에서는_배수가_붙은_direct_한_통이다(self):
        with self.settings(EDGE_CLIENT_IP_TRUSTED=False):
            for cls in base.ThrottleClassContractTest.all_classes():
                with self.subTest(throttle=cls.__name__):
                    cache.clear()
                    self.assertEqual(self.allowed(cls, **edge(IP_A)), cls.guest_multiplier)
                    self.assertEqual(self.allowed(cls, **edge(IP_B)), 0)
                    self.assertEqual(self.allowed(cls), 0)


class _EdgeScenarios:
    """주소를 실제로 불러 보는 시나리오. 하위 클래스가 targets() 로 부를 곳을 준다.

    targets() 는 (이름, 부르는 함수, 한도) 를 돌려준다. 부르는 함수는 머리를 받아 상태 코드를
    준다. 제한은 본문 검사보다 먼저 돌아서, 429 가 아니면 제한을 통과한 것이다.
    """

    def targets(self) -> list[tuple[str, object, int]]:
        raise NotImplementedError

    def quiet(self) -> None:
        cache.clear()
        self.addCleanup(cache.clear)
        account_throttles._WARNED.clear()
        self.addCleanup(account_throttles._WARNED.clear)
        # 틀린 비밀값 경고와 429 기록이 테스트 출력에 쏟아지지 않게 한다.
        logging.disable(logging.WARNING)
        self.addCleanup(logging.disable, logging.NOTSET)

    def each_target(self, scenario) -> None:
        """부를 곳마다 빈 캐시에서 subTest 로 돈다. 실패가 그 이름으로 남는다."""
        for name, call, limit in self.targets():
            with self.subTest(target=name):
                cache.clear()
                scenario(call, limit)

    def fill(self, call, limit: int, metas: list[dict[str, str]]) -> None:
        """metas 를 돌아가며 한도만큼 부른다. 그동안은 막히지 않아야 한다."""
        for i in range(limit):
            meta = metas[i % len(metas)]
            self.assertNotEqual(call(**meta), 429, f"{i + 1}번째에 막혔다: {meta}")

    def test_주소마다_따로_세고_한도는_웹_길과_같다(self):
        def scenario(call, limit):
            self.fill(call, limit, [edge(IP_A)])
            self.assertEqual(call(**edge(IP_A)), 429, "앱 길에 한도가 없다")
            self.assertNotEqual(call(**edge(IP_B)), 429, "다른 주소가 막혔다")
            self.assertNotEqual(call(**edge(V6_A)), 429)
            self.assertNotEqual(call(), 429, "주소 통이 direct 통과 섞였다")

        self.each_target(scenario)

    def test_한도를_다_쓴_사람이_머리를_지어_보내도_계속_막힌다(self):
        def scenario(call, limit):
            self.fill(call, limit, [edge(IP_A)])
            for meta in detours(IP_A):
                self.assertEqual(call(**meta), 429, f"통에서 빠져나갔다: {meta}")

        self.each_target(scenario)

    def test_남의_주소를_지어_실어도_그_사람의_통은_차지_않는다(self):
        def scenario(call, limit):
            tricks = impersonations(IP_B, IP_A)
            self.fill(call, limit, tricks)
            # 지어 보낸 사람은 자기 통을 다 썼다.
            for meta in tricks:
                self.assertEqual(call(**meta), 429, f"자기 통에 안 세어졌다: {meta}")
            # 흉내 낸 대상은 앱으로 오든 웹으로 오든 한도가 그대로 남아 있다.
            self.fill(call, limit, [edge(IP_A), relayed(IP_A)])

        self.each_target(scenario)

    def test_웹과_앱을_번갈아_써도_한도는_하나다(self):
        def scenario(call, limit):
            self.fill(call, limit, [edge(IP_A), relayed(IP_A)])
            self.assertEqual(call(**edge(IP_A)), 429)
            self.assertEqual(call(**relayed(IP_A)), 429)
            self.assertEqual(call(**relayed(f"::ffff:{IP_A}")), 429)
            self.assertNotEqual(call(**relayed(IP_B)), 429)

        self.each_target(scenario)

    def test_웹_요청에_붙은_Vercel_서버의_X_Real_IP_로는_세지_않는다(self):
        """운영의 웹 요청은 비밀값과 함께 늘 X-Real-IP(Vercel 서버 주소)를 달고 온다. 그 값으로
        세면 웹 사용자 전원이 서버 주소 몇 개의 통에 든다."""
        vercel = edge("192.0.2.200")

        def scenario(call, limit):
            self.fill(call, limit, [{**relayed(IP_A), **vercel}])
            self.assertEqual(call(**relayed(IP_A), **vercel), 429)
            # 같은 Vercel 서버를 거친 다른 사람은 안 막힌다.
            self.assertNotEqual(call(**relayed(IP_B), **vercel), 429)
            # 그 서버 주소에서 앱처럼 바로 온 요청의 통도 비어 있다.
            self.assertNotEqual(call(**vercel), 429)
            # Next 가 접속 IP 를 못 실은 요청은 서버 주소의 통에 넣지 않고 세지 않는다.
            for _ in range(limit + 2):
                self.assertNotEqual(call(HTTP_X_NEXT_RELAY=RELAY_MARK, **vercel), 429)

        self.each_target(scenario)

    def test_IPv6_는_앱_길에서도_64_로_묶는다(self):
        def scenario(call, limit):
            same64 = ["2001:db8:1:2::1", "2001:db8:1:2:ffff::9", "2001:DB8:1:2::abcd%eth0"]
            self.fill(call, limit, [edge(ip) for ip in same64])
            self.assertEqual(call(**edge("2001:db8:1:2:dead::1")), 429)
            self.assertNotEqual(call(**edge("2001:db8:1:3::1")), 429)

        self.each_target(scenario)

    def test_깨진_머리는_direct_한_통에서_센다(self):
        """앞단이 주소 꼴이 아닌 값을 주면 예전처럼 한 통이다. 세지 않는 것이 아니다."""
        broken = [edge(v) for v in ("", "unknown", f"{IP_A}:443", f"{IP_A},", f"{IP_A}\x00")]

        def scenario(call, limit):
            self.fill(call, limit, [*broken, {}])
            for meta in (*broken, {}):
                self.assertEqual(call(**meta), 429, f"direct 통이 갈렸거나 안 세어졌다: {meta}")
            self.assertNotEqual(call(**edge(IP_A)), 429)

        self.each_target(scenario)

    def test_믿지_않는_곳에서는_주소를_바꿔_실어도_한_통이다(self):
        def scenario(call, limit):
            self.fill(call, limit, [edge(f"192.0.2.{n + 1}") for n in range(limit)])
            self.assertEqual(call(**edge(IP_A)), 429, "지어 보낸 X-Real-IP 로 통이 갈렸다")
            self.assertEqual(call(**edge(V6_A)), 429)
            self.assertEqual(call(), 429)
            # Next 를 거친 사람은 direct 통이 차도 안 막힌다.
            self.assertNotEqual(call(**relayed(IP_A)), 429)

        with self.settings(EDGE_CLIENT_IP_TRUSTED=False):
            self.each_target(scenario)


@override_settings(EDGE_CLIENT_IP_TRUSTED=True)
class GuestEndpointsEdgeIpTest(_EdgeScenarios, base._GuestIpBase):
    """로그인 없이 부를 수 있는 자리 열 곳. 계정 한도를 1/min 으로 좁혀 IP 통은 20(답하기 5)이다."""

    ENDPOINTS = [*base.LEARNING_ENDPOINTS, *vocab_base.VOCAB_ENDPOINTS]

    def setUp(self):
        super().setUp()
        self.quiet()

    def targets(self):
        return [
            (ep.name, lambda ep=ep, **meta: self.call(ep, **meta), self.guest_limit(ep))
            for ep in self.ENDPOINTS
        ]

    def test_로그인한_사람은_앱_길에서도_계정별이다(self):
        for ep in self.ENDPOINTS:
            with self.fresh(ep):
                first = {**self.member(f"e1-{ep.name}"), **edge(IP_A)}
                self.assertNotEqual(self.call(ep, **first), 429)
                self.assertEqual(self.call(ep, **first), 429, "로그인한 사람에게 배수가 붙었다")
                # 주소를 바꿔도 같은 계정이면 막힌 그대로다.
                self.assertEqual(self.call(ep, **{**first, **edge(IP_B)}), 429)
                # 같은 주소의 다른 계정은 따로 센다.
                second = {**self.member(f"e2-{ep.name}"), **edge(IP_A)}
                self.assertNotEqual(self.call(ep, **second), 429)
                # 로그인한 요청이 그 주소의 통을 깎지 않았다.
                self.assertNotIn(429, self.burn(ep, self.guest_limit(ep), **edge(IP_A)))
                self.assertEqual(self.call(ep, **edge(IP_A)), 429)
                # 주소 통이 꽉 차도 같은 주소의 로그인한 사람은 안 막힌다.
                third = {**self.member(f"e3-{ep.name}"), **edge(IP_A)}
                self.assertNotEqual(self.call(ep, **third), 429)

    def test_한_자리의_주소_통을_다_써도_다른_자리는_안_막힌다(self):
        """순위표처럼 키를 덮는 자식을 포함해, 같은 주소의 통이 자리끼리 섞이지 않는다."""
        for ep in self.ENDPOINTS:
            with self.fresh(ep):
                self.burn(ep, self.guest_limit(ep), **edge(IP_A))
                self.assertEqual(self.call(ep, **edge(IP_A)), 429)
                for other in self.ENDPOINTS:
                    if other.scope == ep.scope:
                        continue
                    self.assertNotEqual(
                        self.call(other, **edge(IP_A)), 429, f"{ep} 의 통이 {other} 를 막았다"
                    )

    def test_캐시_표에_주소_원문이_남지_않는다(self):
        """처리방침이 IP 를 해시로 센다고 적었다. 표에 쌓이는 키를 직접 읽어 본다."""
        for ep in self.ENDPOINTS:
            self.call(ep, **edge(IP_A))
            self.call(ep, **edge(V6_A))
            self.call(ep, **edge(f"192.0.2.77, {IP_B}"))
        table = connection.ops.quote_name(settings.CACHES["default"]["LOCATION"])
        with connection.cursor() as cursor:
            cursor.execute(f"SELECT cache_key FROM {table}")
            keys = [row[0] for row in cursor.fetchall()]
        # 통은 주소 셋 x scope 아홉(단어·문장 채점은 한 scope).
        self.assertEqual(len(keys), 27, keys)
        for key in keys:
            for raw in (IP_A, IP_B, "192.0.2.77", "2001:db8", "/64", "direct"):
                self.assertNotIn(raw, key)


@override_settings(EDGE_CLIENT_IP_TRUSTED=True, RELAY_SECRET=RELAY_MARK)
class AuthEndpointsEdgeIpTest(_EdgeScenarios, TestCase):
    """가입·로그인·구글 로그인. 한도를 2/min 으로 좁힌다."""

    LIMIT = 2

    def setUp(self):
        self.quiet()
        self.serial = 0
        # 세 제한이 get_rate 를 덮지 않아 부모만 바꾸면 된다.
        rate = mock.patch.object(
            account_throttles._ClientIpThrottle, "get_rate", return_value=f"{self.LIMIT}/min"
        )
        rate.start()
        self.addCleanup(rate.stop)
        # 구글을 실제로 부르지 않는다.
        google = mock.patch(
            "apps.accounts.views.fetch_google_user",
            side_effect=GoogleAuthError("확인하지 못했습니다."),
        )
        google.start()
        self.addCleanup(google.stop)

    def post(self, url: str, body: dict, **meta) -> int:
        status = self.client.post(url, body, content_type="application/json", **meta).status_code
        self.assertLess(status, 500, f"{url} 가 {status}")
        return status

    def signup(self, **meta) -> int:
        self.serial += 1
        body = {"email": f"edge{self.serial}@example.com", "password": mark("signup-pass")}
        return self.post(SIGNUP_URL, {**body, **CONSENT}, **meta)

    def login(self, **meta) -> int:
        self.serial += 1
        body = {"email": f"nobody{self.serial}@example.com", "password": mark("not-it")}
        return self.post(LOGIN_URL, body, **meta)

    def google(self, **meta) -> int:
        body = {"code": "code", "redirect_uri": "http://localhost:3000/api/auth/google/callback"}
        return self.post(GOOGLE_URL, body, **meta)

    def targets(self):
        return [
            ("signup", self.signup, self.LIMIT),
            ("login", self.login, self.LIMIT),
            ("google", self.google, self.LIMIT),
        ]

    def test_통과한_가입은_실제로_계정을_만든다(self):
        """위 시나리오는 429 가 아닌지만 본다. 통과가 다른 거절이 아님을 한 번 못 박는다."""
        self.assertEqual(self.signup(**edge(IP_A)), 201)
        self.assertEqual(self.signup(**edge(IP_A)), 201)
        self.assertEqual(self.signup(**edge(IP_A)), 429)
        self.assertEqual(self.signup(**edge(IP_B)), 201)

    def test_가입_로그인_구글은_같은_주소여도_서로의_한도를_쓰지_않는다(self):
        for call in (self.signup, self.login, self.google):
            self.fill(call, self.LIMIT, [edge(IP_A)])
            self.assertEqual(call(**edge(IP_A)), 429)

    def test_구글_로그인은_토큰을_붙여도_앱_길에서_센다(self):
        """토큰을 붙이면 세지 않는 구현이면 계정 하나로 제한이 없어진다."""
        from django.contrib.auth import get_user_model

        from .models import LoginToken

        user = get_user_model().objects.create_user(
            email="edge-tok@example.com", password=mark("pw")
        )
        auth = {"HTTP_AUTHORIZATION": f"Token {LoginToken.objects.create(user=user).key}"}
        self.assertNotEqual(self.google(**edge(IP_A), **auth), 429)
        self.assertNotEqual(self.google(**edge(IP_A)), 429)
        self.assertEqual(self.google(**edge(IP_A), **auth), 429)
        self.assertNotEqual(self.google(**edge(IP_B), **auth), 429)


class EdgeTrustDefaultTest(SimpleTestCase):
    """EDGE_CLIENT_IP_TRUSTED 의 기본값. 설정은 프로세스가 뜰 때 한 번 읽으므로 하위
    프로세스에서 settings 를 새로 읽어 본다.
    """

    def trusted(self, domain: str | None) -> str:
        env = {**os.environ, "DJANGO_SETTINGS_MODULE": "config.settings", "PYTHONUTF8": "1"}
        env.pop("RAILWAY_PUBLIC_DOMAIN", None)
        if domain is not None:
            env["RAILWAY_PUBLIC_DOMAIN"] = domain
        code = "from django.conf import settings; print('RESULT', settings.EDGE_CLIENT_IP_TRUSTED)"
        proc = subprocess.run(
            [sys.executable, "-c", code],
            cwd=settings.BASE_DIR, capture_output=True, text=True, timeout=60, env=env,
        )
        self.assertEqual(proc.returncode, 0, proc.stderr[-2000:])
        return proc.stdout.strip().splitlines()[-1]

    def test_Railway_도메인이_있을_때만_참이다(self):
        cases = {
            None: "RESULT False",
            "": "RESULT False",
            "   ": "RESULT False",
            "\t": "RESULT False",
            "web-production.up.railway.app": "RESULT True",
        }
        for domain, want in cases.items():
            with self.subTest(domain=domain):
                self.assertEqual(self.trusted(domain), want)


class IpProbeRemovedTest(SimpleTestCase):
    """Railway 가 접속 IP 머리를 어떻게 다루는지 재던 임시 주소는 지웠다."""

    def test_측정_주소는_404_이고_버전_주소는_그대로다(self):
        for url in ("/api/app/ip-probe/", "/api/app/ip-probe", "/api/app/ip-probe/?x=1"):
            for method in ("get", "post", "head", "options"):
                with self.subTest(url=url, method=method):
                    res = getattr(self.client, method)(url, **edge(IP_A))
                    self.assertEqual(res.status_code, 404)
        self.assertEqual(self.client.get("/api/app/version/").status_code, 200)
        self.assertEqual(self.client.get("/api/app/version/", **edge("unknown")).status_code, 200)

    def test_측정_코드가_남아_있지_않다(self):
        with self.assertRaises(ModuleNotFoundError):
            __import__("config.ip_probe")
