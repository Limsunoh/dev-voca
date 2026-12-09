"""Next 를 거치지 않고 바로 온 요청을 Railway 앞단이 붙인 접속 IP 로 센다
(throttles.edge_ip_bucket, client_ident).

Android 앱이 이 길로 온다. Railway 앞단은 X-Real-IP 를 실제 접속 IP 로 덮어쓴다(2026-12-08 에
운영에서 쟀다). 그래서 Railway 위에서만(settings.EDGE_CLIENT_IP_TRUSTED) 그 머리를 믿고,
믿을 수 없으면 예전처럼 한 통("direct")으로 센다.

테스트 클라이언트는 X-Real-IP 를 싣지 않고 테스트 환경은 Railway 가 아니다. 그래서 다른
테스트 파일의 "direct 한 통" 테스트들은 이 변경과 무관하게 그대로 돈다.
"""

from __future__ import annotations

from django.contrib.auth import get_user_model
from django.test import RequestFactory, SimpleTestCase, override_settings

from . import throttles
from .tests_ip_throttle import (
    LOGIN_MARK,
    LOGIN_URL,
    RELAY_MARK,
    _IpThrottleCase,
    mark,
    relayed,
)
from .throttles import LoginIpThrottle, client_ident, edge_ip_bucket

IP_A = "203.0.113.7"
IP_B = "198.51.100.23"


def edge(ip: str) -> dict[str, str]:
    """Railway 앞단이 붙이는 머리."""
    return {"HTTP_X_REAL_IP": ip}


@override_settings(EDGE_CLIENT_IP_TRUSTED=True, RELAY_SECRET=RELAY_MARK)
class EdgeIpIdentTest(SimpleTestCase):
    def setUp(self):
        # 틀린 비밀값을 보내는 테스트가 경고한 지문을 남긴다. 다른 테스트에 새지 않게 비운다.
        throttles._WARNED.clear()
        self.addCleanup(throttles._WARNED.clear)

    def ident(self, **meta) -> str | None:
        return client_ident(RequestFactory().post("/", **meta))

    def test_each_address_is_its_own_bucket(self):
        self.assertNotEqual(self.ident(**edge(IP_A)), self.ident(**edge(IP_B)))
        self.assertEqual(self.ident(**edge(IP_A)), self.ident(**edge(IP_A)))
        self.assertNotEqual(self.ident(**edge(IP_A)), "direct")

    def test_same_address_is_one_bucket_through_next_or_not(self):
        # 웹과 앱을 번갈아 써서 한도를 두 배로 쓰지 못한다.
        self.assertEqual(self.ident(**edge(IP_A)), self.ident(**relayed(IP_A)))

    def test_rightmost_value_is_the_one_the_edge_added(self):
        # 앞단이 덮어쓰지 않고 덧붙이게 바뀌어도, 지어 보낸 값은 왼쪽에 남는다.
        self.assertEqual(self.ident(**edge(f"{IP_B}, {IP_A}")), self.ident(**edge(IP_A)))

    def test_missing_or_broken_header_shares_the_direct_bucket(self):
        for meta in ({}, edge(""), edge("unknown"), edge(f"{IP_A}:5678"), edge(f"{IP_A},")):
            with self.subTest(meta=meta):
                self.assertEqual(self.ident(**meta), "direct")

    def test_ipv6_is_grouped_by_64_and_mapped_ipv4_is_ipv4(self):
        self.assertEqual(
            self.ident(**edge("2001:db8:1:2::1")), self.ident(**edge("2001:DB8:1:2:ffff::9"))
        )
        self.assertNotEqual(
            self.ident(**edge("2001:db8:1:2::1")), self.ident(**edge("2001:db8:1:3::1"))
        )
        self.assertEqual(self.ident(**edge(f"::ffff:{IP_A}")), self.ident(**edge(IP_A)))

    def test_bucket_name_does_not_hold_the_address(self):
        self.assertNotIn(IP_A, self.ident(**edge(IP_A)))

    def test_wrong_secret_cannot_pick_a_bucket_with_the_next_header(self):
        # 비밀값이 틀리면 Next 가 넘겼다는 IP 는 보지 않는다. 앞단이 붙인 IP 로만 센다.
        made_up = relayed(IP_B, secret=mark("wrong-relay"))
        self.assertEqual(self.ident(**made_up, **edge(IP_A)), self.ident(**edge(IP_A)))
        self.assertEqual(self.ident(**made_up), "direct")

    def test_request_through_next_ignores_the_edge_header(self):
        # Next 를 거친 요청의 X-Real-IP 는 Next 서버(Vercel)의 주소다. 접속자가 아니다.
        self.assertEqual(self.ident(**relayed(IP_A), **edge(IP_B)), self.ident(**relayed(IP_A)))

    def test_through_next_without_an_address_is_still_not_counted(self):
        # Next 가 접속 IP 를 못 실은 요청을 Next 서버의 주소로 세면 웹 사용자 여럿이 한 통에 묶인다.
        self.assertIsNone(self.ident(HTTP_X_NEXT_RELAY=RELAY_MARK, **edge(IP_A)))

    @override_settings(RELAY_SECRET="")
    def test_without_a_relay_secret_the_next_header_is_ignored_and_the_edge_address_counts(self):
        # 비밀값이 비면 Next 가 넘긴 IP 를 믿지 않는다. 앞단이 본 주소(Next 서버)로 센다.
        self.assertEqual(self.ident(**relayed(IP_B), **edge(IP_A)), self.ident(**edge(IP_A)))

    @override_settings(EDGE_CLIENT_IP_TRUSTED=False)
    def test_outside_railway_the_header_is_not_trusted(self):
        # 앞단이 없으면 이 머리는 보낸 사람이 적은 그대로다. 믿으면 IP 를 지어 보내 제한을 피한다.
        self.assertIsNone(edge_ip_bucket(RequestFactory().post("/", **edge(IP_A))))
        self.assertEqual(self.ident(**edge(IP_A)), "direct")
        self.assertEqual(self.ident(**edge(IP_B)), "direct")


@override_settings(EDGE_CLIENT_IP_TRUSTED=True, RELAY_SECRET=RELAY_MARK)
class EdgeIpLoginThrottleTest(_IpThrottleCase):
    """로그인 주소를 실제로 불러 본다. 한도는 부모가 2/min 으로 좁힌다."""

    throttle = LoginIpThrottle

    def setUp(self):
        super().setUp()
        get_user_model().objects.create_user(
            email="edge-login@example.com", password=LOGIN_MARK, display_name="앞단"
        )

    def login(self, email: str, password: str = "", **meta):
        body = {"email": email, "password": password or mark("not-it")}
        return self.client.post(LOGIN_URL, body, content_type="application/json", **meta)

    def test_one_address_using_up_its_bucket_does_not_block_another(self):
        for n in range(2):
            self.assertNotEqual(self.login(f"a{n}@example.com", **edge(IP_A)).status_code, 429)
        self.assertEqual(self.login("a9@example.com", **edge(IP_A)).status_code, 429)
        # 앱 사용자 한 명이 한도를 채워도 다른 사람은 로그인한다.
        res = self.login("edge-login@example.com", LOGIN_MARK, **edge(IP_B))
        self.assertEqual(res.status_code, 200)

    def test_made_up_header_on_the_left_does_not_open_a_new_bucket(self):
        for n in range(2):
            self.login(f"b{n}@example.com", **edge(f"192.0.2.{n}, {IP_A}"))
        self.assertEqual(
            self.login("b9@example.com", **edge(f"192.0.2.99, {IP_A}")).status_code, 429
        )

    def test_app_and_web_share_the_bucket_of_one_address(self):
        self.login("c0@example.com", **edge(IP_A))
        self.login("c1@example.com", **relayed(IP_A))
        self.assertEqual(self.login("c2@example.com", **edge(IP_A)).status_code, 429)

    @override_settings(EDGE_CLIENT_IP_TRUSTED=False)
    def test_outside_railway_everyone_direct_shares_one_bucket(self):
        self.login("d0@example.com", **edge(IP_A))
        self.login("d1@example.com", **edge(IP_B))
        self.assertEqual(self.login("d2@example.com", **edge("192.0.2.5")).status_code, 429)
