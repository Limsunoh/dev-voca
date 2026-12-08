"""(임시) 접속 IP 머리를 재는 주소 /api/app/ip-probe/ (config/ip_probe.py).

그 파일을 지울 때 같이 지운다.
"""

import hashlib
from unittest import mock

from django.test import SimpleTestCase

from config import ip_probe

URL = "/api/app/ip-probe/"
CLAIM = "203.0.113.7"
OTHER = "198.51.100.2"


class IpProbeTest(SimpleTestCase):
    def setUp(self):
        # 줄 수 상한은 프로세스에 하나라, 테스트마다 새로 채운다.
        patcher = mock.patch.object(ip_probe, "_lines_left", ip_probe._LOG_LIMIT)
        patcher.start()
        self.addCleanup(patcher.stop)

    def _probe(self, params: dict, **headers) -> str:
        with self.assertLogs("config.ip_probe", level="WARNING") as logs:
            res = self.client.get(URL, params, **headers)
        self.assertEqual(res.status_code, 204)
        self.assertEqual(len(logs.output), 1)
        return logs.output[0]

    def test_tells_the_caller_nothing_whether_the_claim_matches_or_not(self):
        with self.assertLogs("config.ip_probe", level="WARNING"):
            hit = self.client.get(URL, {"claim": CLAIM}, HTTP_X_REAL_IP=CLAIM)
            miss = self.client.get(URL, {"claim": CLAIM}, HTTP_X_REAL_IP=OTHER)
        for res in (hit, miss):
            self.assertEqual(res.status_code, 204)
            self.assertEqual(res.content, b"")
        self.assertEqual(sorted(hit.headers.items()), sorted(miss.headers.items()))

    def test_position_counts_from_the_right(self):
        # 앞단이 값을 뒤에 덧붙이면 믿을 값은 맨 오른쪽(0)이고, 지어 보낸 값은 그 왼쪽이다.
        line = self._probe(
            {"claim": CLAIM},
            HTTP_X_REAL_IP=f"{OTHER}, {CLAIM}",
            HTTP_X_FORWARDED_FOR=f"{CLAIM}, {OTHER}, {OTHER}",
        )
        self.assertIn("real_ip parts=2 pos=0 kinds=44", line)
        self.assertIn("xff parts=3 pos=2 kinds=444", line)

    def test_missing_headers_and_missing_claim_are_not_a_match(self):
        line = self._probe({})
        self.assertIn("tag=- real_ip parts=0 pos=-1 kinds=-", line)
        self.assertIn("xff parts=0 pos=-1 kinds=-", line)
        self.assertIn("match=False", line)

    def test_compares_addresses_not_spelling(self):
        # 같은 주소를 달리 적은 것 때문에 "앞단이 덮어썼다" 로 잘못 읽으면 안 된다.
        line = self._probe(
            {"claim": "2001:DB8::1"},
            HTTP_X_REAL_IP="2001:db8:0:0:0:0:0:1",
            HTTP_X_FORWARDED_FOR=f"::ffff:{CLAIM}",
        )
        self.assertIn("real_ip parts=1 pos=0 kinds=6", line)
        self.assertIn("xff parts=1 pos=-1 kinds=4", line)

    def test_value_that_is_not_an_address_is_marked_x(self):
        line = self._probe({"claim": CLAIM}, HTTP_X_REAL_IP=f"{CLAIM}:5678, unknown")
        self.assertIn("real_ip parts=2 pos=-1 kinds=xx", line)

    def test_remote_addr_is_compared_too(self):
        line = self._probe({"claim": "127.0.0.1"})
        self.assertIn("remote kind=4 match=True", line)
        line = self._probe({"claim": CLAIM})
        self.assertIn("remote kind=4 match=False", line)

    def test_never_writes_an_address_the_claim_or_the_nonce(self):
        nonce = "my-own-marker"
        line = self._probe(
            {"claim": CLAIM, "nonce": nonce},
            HTTP_X_REAL_IP=OTHER,
            HTTP_X_FORWARDED_FOR=f"{OTHER}, {CLAIM}",
        )
        for secret in (CLAIM, OTHER, nonce, "127.0.0.1"):
            self.assertNotIn(secret, line)
        self.assertIn(f"tag={hashlib.sha256(nonce.encode()).hexdigest()[:8]} ", line)

    def test_newline_in_input_cannot_start_a_second_line(self):
        line = self._probe(
            {"claim": f"{CLAIM}\nip-probe tag=fake", "nonce": "a\nip-probe tag=fake"},
            HTTP_X_REAL_IP="x\tip-probe",
        )
        self.assertNotIn("\n", line)
        self.assertNotIn("fake", line)

    def test_stops_logging_after_the_limit_but_answers_the_same(self):
        with mock.patch.object(ip_probe, "_lines_left", 2):
            with self.assertLogs("config.ip_probe", level="WARNING") as logs:
                codes = [self.client.get(URL, {"claim": CLAIM}).status_code for _ in range(5)]
        self.assertEqual(codes, [204] * 5)
        self.assertEqual(len(logs.output), 2)
