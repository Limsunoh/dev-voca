"""(임시) 접속 IP 머리를 재는 주소(config/ip_probe.py)를 깨뜨려 본다.

그 파일을 지울 때 같이 지운다.

tests_ip_probe 는 정해진 IP 둘로 본다. 여기서는
  - 무엇을 보내든 로그 줄이 정해진 꼴(LINE)에 글자 하나까지 맞는다. 받은 글자(claim,
    nonce, 머리 값, REMOTE_ADDR)가 한 글자도 섞이지 않는다는 것을 이렇게 본다. 줄에 쓰는
    글자(4, 6, x, -, 16진수)만으로 된 값을 보내도 그대로 찍히지 않는다.
  - tag 는 nonce 로만 정해지고, nonce 에 NUL·깨진 UTF-8·대리쌍·아주 긴 값이 와도 500 이 없다.
  - 오른쪽에서 센 위치, 끝쪽 8개의 종류, 주소로 하는 비교(대소문자·줄임 꼴·::ffff:·존)가 맞다.
    claim 이 IP 가 아니면 글자가 같아도 어디에도 맞지 않는다.
  - 줄 수 상한을 넘어도 응답은 같고, 스레드 여럿이 함께 불러도 줄이 상한 언저리에서 멈춘다.
  - 줄이 운영 로그(표준 오류)까지 실제로 나간다. 안 나가면 재도 볼 것이 없다.
  - 405·413·400·301 로 끝난 요청은 재지 않고 줄 수도 쓰지 않는다. 그때 남는 다른 로그에도
    받은 값이 없다.
"""

from __future__ import annotations

import contextlib
import hashlib
import io
import re
import threading
from unittest import mock

from django.conf import settings
from django.test import Client, SimpleTestCase

from config import ip_probe
from config.body_limit import MAX_BODY_BYTES

URL = "/api/app/ip-probe/"
LOGGER = "config.ip_probe"
CLAIM = "203.0.113.7"
OTHER = "198.51.100.2"
V6 = "2001:db8::1"

# 로그 한 줄의 꼴. 여기 없는 글자가 하나라도 있으면 맞지 않는다.
LINE = re.compile(
    r"WARNING:config\.ip_probe:ip-probe tag=(?P<tag>[0-9a-f]{8}|-)"
    r" real_ip parts=(?P<real_parts>\d+) pos=(?P<real_pos>-1|\d+) kinds=(?P<real_kinds>[46x]{1,8}|-)"
    r" xff parts=(?P<xff_parts>\d+) pos=(?P<xff_pos>-1|\d+) kinds=(?P<xff_kinds>[46x]{1,8}|-)"
    r" remote kind=(?P<remote>[46x]) match=(?P<match>True|False)"
)

# 쉼표가 없는 값들. 머리에 넣으면 값 하나가 된다(공백뿐이면 0). 뒤쪽 여섯은 로그 줄이 쓰는
# 글자만으로 된 값이라, 그대로 찍혀도 꼴 검사만으로는 못 잡는다.
HOSTILE = [
    "marker-zz",
    f"{CLAIM}\nip-probe tag=deadbeef real_ip parts=1 pos=0 kinds=4",
    "\r\n",
    "\x00",
    "\x1b[31mred",
    "%s %d %(name)s {0} {name}",
    "True",
    "한글",
    "[2001:db8::1]:443",
    f"{CLAIM}:443",
    "y" * 5000,
    "",
    "   ",
    "4",
    "6",
    "x",
    "-",
    "deadbeef",
    "44444444",
]


def tag_of(nonce: str) -> str:
    return hashlib.sha256(nonce.encode()).hexdigest()[:8]


class IpProbeCase(SimpleTestCase):
    def setUp(self) -> None:
        # 줄 수 상한은 프로세스에 하나라, 테스트마다 새로 채운다.
        patcher = mock.patch.object(ip_probe, "_lines_left", ip_probe._LOG_LIMIT)
        patcher.start()
        self.addCleanup(patcher.stop)

    def fields(self, line: str) -> dict:
        matched = LINE.fullmatch(line)
        self.assertIsNotNone(matched, f"정해진 꼴이 아니다: {line[:300]!r}")
        return matched.groupdict()

    def probe(self, params: dict | None = None, **headers):
        """한 번 부르고 (응답, 로그 줄에서 읽은 칸들)을 준다. 줄의 꼴은 여기서 늘 검사한다."""
        with self.assertLogs(LOGGER, "WARNING") as logs:
            res = self.client.get(URL, params or {}, **headers)
        self.assertEqual(res.status_code, 204)
        self.assertEqual(len(logs.output), 1)
        return res, self.fields(logs.output[0])

    def seen_by_caller(self, res) -> tuple:
        return res.status_code, res.content, sorted(res.headers.items())


class IpProbeLogLineTest(IpProbeCase):
    """로그 줄에는 정해진 글자만 있다."""

    def test_line_keeps_its_shape_whatever_is_sent(self):
        for value in HOSTILE:
            with self.subTest(value=value[:30]):
                _, got = self.probe(
                    {"claim": value, "nonce": value},
                    HTTP_X_REAL_IP=value,
                    HTTP_X_FORWARDED_FOR=value,
                    REMOTE_ADDR=value,
                )
                # 모두 IP 가 아닌 값이다. 종류는 x, 위치는 없음이어야 하고 값이 찍히면 안 된다.
                parts = "1" if value.strip() else "0"
                kinds = "x" if value.strip() else "-"
                for header in ("real", "xff"):
                    self.assertEqual(got[f"{header}_parts"], parts)
                    self.assertEqual(got[f"{header}_pos"], "-1")
                    self.assertEqual(got[f"{header}_kinds"], kinds)
                self.assertEqual((got["remote"], got["match"]), ("x", "False"))
                if value:
                    self.assertNotEqual(got["tag"], value)
                else:
                    self.assertEqual(got["tag"], "-")

    def test_addresses_are_reduced_to_their_kind(self):
        for address, kind in ((CLAIM, "4"), (V6, "6"), ("fe80::1%eth0", "6")):
            with self.subTest(address=address):
                _, got = self.probe(
                    {"claim": address, "nonce": address},
                    HTTP_X_REAL_IP=address,
                    HTTP_X_FORWARDED_FOR=f"{address}, {address}",
                    REMOTE_ADDR=address,
                )
                self.assertEqual((got["real_parts"], got["real_pos"], got["real_kinds"]), ("1", "0", kind))
                self.assertEqual((got["xff_parts"], got["xff_pos"], got["xff_kinds"]), ("2", "0", kind * 2))
                self.assertEqual((got["remote"], got["match"]), (kind, "True"))

    def test_tag_depends_only_on_the_nonce(self):
        _, plain = self.probe({"nonce": "made-up-marker"})
        _, busy = self.probe(
            {"nonce": "made-up-marker", "claim": CLAIM},
            HTTP_X_REAL_IP=CLAIM,
            HTTP_X_FORWARDED_FOR=f"{OTHER}, {CLAIM}",
            REMOTE_ADDR=OTHER,
        )
        _, other = self.probe({"nonce": "made-up-marker-2"})
        self.assertEqual(plain["tag"], tag_of("made-up-marker"))
        self.assertEqual(busy["tag"], plain["tag"])
        self.assertNotEqual(other["tag"], plain["tag"])

    def test_no_nonce_is_a_dash_and_a_dash_nonce_is_not(self):
        # nonce 를 "-" 로 보낸 줄이 nonce 없는 줄과 섞이면 안 된다.
        _, missing = self.probe()
        _, blank = self.probe({"nonce": ""})
        _, dash = self.probe({"nonce": "-"})
        self.assertEqual((missing["tag"], blank["tag"]), ("-", "-"))
        self.assertEqual(dash["tag"], tag_of("-"))

    def test_odd_nonces_do_not_break_it(self):
        queries = {
            "NUL": "nonce=%00",
            "깨진 UTF-8": "nonce=%FF%FE",
            "UTF-8 로 적은 대리쌍": "nonce=%ED%A0%80%ED%B0%80",
            "네 바이트 글자": "nonce=%F0%9F%98%80",
            "퍼센트만": "nonce=%",
            "틀린 퍼센트": "nonce=%zz%4",
            "줄바꿈": "nonce=a%0D%0Aip-probe%20tag=deadbeef",
            "두 번": "nonce=first&nonce=second",
            "아주 긴 값": "nonce=" + "n" * 100_000,
        }
        for label, query in queries.items():
            with self.subTest(nonce=label):
                with self.assertLogs(LOGGER, "WARNING") as logs:
                    res = self.client.get(URL, QUERY_STRING=query)
                self.assertEqual(res.status_code, 204)
                self.assertRegex(self.fields(logs.output[0])["tag"], r"^[0-9a-f]{8}$")

    def test_tag_survives_text_that_cannot_be_encoded(self):
        # Django 는 쿼리의 깨진 글자를 바꿔서 주지만, 짝 없는 대리쌍이 그대로 와도 터지지 않아야 한다.
        for nonce in ("\ud800", "\udcff\x00", "a\udfffb" * 100):
            with self.subTest(nonce=ascii(nonce[:6])):
                self.assertRegex(ip_probe._tag(nonce), r"^[0-9a-f]{8}$")

    def test_line_reaches_standard_error(self):
        # 이 로거에는 처리기가 없어서 파이썬의 마지막 처리기가 WARNING 부터 표준 오류에 적는다.
        # 수준을 INFO 로 내리거나 설정이 이 로거를 막으면 운영 로그에 아무것도 안 남는다.
        captured = io.StringIO()
        with contextlib.redirect_stderr(captured):
            self.client.get(URL, {"claim": CLAIM, "nonce": "made-up"}, HTTP_X_REAL_IP=CLAIM)
        written = captured.getvalue()
        self.assertIn(f"ip-probe tag={tag_of('made-up')} real_ip parts=1 pos=0 kinds=4", written)
        self.assertNotIn(CLAIM, written)
        self.assertNotIn("made-up", written)

    def test_nothing_else_is_logged_for_a_probe(self):
        with self.assertLogs(level="DEBUG") as logs:
            self.client.get(URL, {"claim": CLAIM}, HTTP_X_REAL_IP=CLAIM, HTTP_X_FORWARDED_FOR=OTHER)
        self.assertEqual([record.name for record in logs.records], [LOGGER])


class IpProbeVerdictTest(IpProbeCase):
    """위치, 종류, 주소 비교."""

    def describe(self, claim: str, header: str) -> tuple[str, str, str]:
        _, got = self.probe({"claim": claim}, HTTP_X_REAL_IP=header, HTTP_X_FORWARDED_FOR=header)
        seen = (got["real_parts"], got["real_pos"], got["real_kinds"])
        # 두 머리는 같은 식으로 줄여야 한다.
        self.assertEqual((got["xff_parts"], got["xff_pos"], got["xff_kinds"]), seen)
        return seen

    def test_position_counts_from_the_right(self):
        cases = [
            # (머리 값, 값의 수, claim 의 위치, 종류)
            (CLAIM, "1", "0", "4"),
            (OTHER, "1", "-1", "4"),
            (f"{CLAIM},{OTHER}", "2", "1", "44"),
            (f"{OTHER},{CLAIM}", "2", "0", "44"),
            (f"{OTHER}, {CLAIM}, {OTHER}, {V6}", "4", "2", "4446"),
            # 두 번 나오면 오른쪽 것을 센다.
            (f"{CLAIM}, {OTHER}, {CLAIM}, {OTHER}", "4", "1", "4444"),
            # 공백·탭·빈 조각은 세지 않는다.
            (f" ,\t{CLAIM}\t, ,", "1", "0", "4"),
            (",,,", "0", "-1", "-"),
            (" , , ", "0", "-1", "-"),
            ("", "0", "-1", "-"),
            # 앞부분만 같은 것, 포트가 붙은 것, 대괄호 꼴은 그 주소가 아니다.
            (CLAIM + "0", "1", "-1", "4"),
            (CLAIM[:-1] + "8", "1", "-1", "4"),
            (f"{CLAIM}:443", "1", "-1", "x"),
            (f"[{V6}]", "1", "-1", "x"),
            (f"[{V6}]:443", "1", "-1", "x"),
            (f"{CLAIM}/32", "1", "-1", "x"),
            ("unknown, _hidden", "2", "-1", "xx"),
        ]
        for header, parts, position, kinds in cases:
            with self.subTest(header=header):
                self.assertEqual(self.describe(CLAIM, header), (parts, position, kinds))

    def test_only_the_last_eight_kinds_are_shown(self):
        values = ["junk", V6, "junk", CLAIM, OTHER, V6, "junk", OTHER, V6, OTHER, "junk", V6]
        seen = self.describe(CLAIM, ", ".join(values))
        # 열두 개 중 끝의 여덟 개. 위치는 여덟 개 밖이어도 센다(오른쪽에서 여덟 번째 = 8).
        self.assertEqual(seen, ("12", "8", "46x464x6"))

    def test_thousands_of_values(self):
        seen = self.describe(CLAIM, ",".join([CLAIM] + [OTHER] * 2999))
        self.assertEqual(seen, ("3000", "2999", "44444444"))

    def test_same_address_spelled_differently_matches(self):
        cases = [
            ("2001:DB8::1", "2001:db8:0:0:0:0:0:1", "6"),
            ("2001:db8:0000:0000:0000:0000:0000:0001", "2001:db8::1", "6"),
            (CLAIM, f"::ffff:{CLAIM}", "4"),
            (f"::ffff:{CLAIM}", CLAIM, "4"),
            (f"::FFFF:{CLAIM}", "::ffff:cb00:7107", "4"),
            ("fe80::1%eth0", "FE80:0::1%eth0", "6"),
            (f"  {CLAIM}  ", f"  {CLAIM}  ", "4"),
        ]
        for claim, header, kind in cases:
            with self.subTest(claim=claim, header=header):
                self.assertEqual(self.describe(claim, header), ("1", "0", kind))

    def test_different_addresses_do_not_match(self):
        cases = [
            (CLAIM, f"::{CLAIM}", "6"),  # ::ffff: 가 아닌 꼴은 다른 주소다
            (CLAIM, f"64:ff9b::{CLAIM}", "6"),
            ("fe80::1%eth0", "fe80::1%eth1", "6"),
            (V6, "2001:db8::2", "6"),
        ]
        for claim, header, kind in cases:
            with self.subTest(claim=claim, header=header):
                self.assertEqual(self.describe(claim, header), ("1", "-1", kind))

    def test_claim_that_is_not_an_address_matches_nothing(self):
        # 글자가 똑같아도 맞지 않는다. claim 을 빼먹거나 틀리게 적은 요청이 "같다" 로 적히면
        # 잰 결과를 잘못 읽는다.
        for claim in (
            "",
            "   ",
            ",",
            "unknown",
            f"{CLAIM}:443",
            f"[{V6}]",
            f"{CLAIM}/32",
            "203.000.113.007",
            "１.2.3.4",  # 전각 1
            "3405803783",  # 203.0.113.7 을 정수로 적은 것
            f"{CLAIM}, {CLAIM}",
        ):
            with self.subTest(claim=claim):
                _, got = self.probe(
                    {"claim": claim},
                    HTTP_X_REAL_IP=claim,
                    HTTP_X_FORWARDED_FOR=f"{OTHER}, {claim}",
                    REMOTE_ADDR=claim.strip(),
                )
                self.assertEqual((got["real_pos"], got["xff_pos"], got["match"]), ("-1", "-1", "False"))

    def test_missing_claim_argument_is_not_a_match(self):
        _, got = self.probe(HTTP_X_REAL_IP=CLAIM, HTTP_X_FORWARDED_FOR=CLAIM, REMOTE_ADDR="")
        self.assertEqual((got["real_pos"], got["xff_pos"], got["match"]), ("-1", "-1", "False"))

    def test_remote_addr_kind_and_match(self):
        cases = [
            # (REMOTE_ADDR, claim, 종류, 일치)
            ("192.0.2.9", "192.0.2.9", "4", "True"),
            ("192.0.2.10", "192.0.2.9", "4", "False"),
            ("::ffff:192.0.2.9", "192.0.2.9", "4", "True"),
            ("2001:db8::9", "2001:DB8:0::9", "6", "True"),
            ("2001:db8::9", "192.0.2.9", "6", "False"),
            ("", "", "x", "False"),
            ("", "192.0.2.9", "x", "False"),
            ("unix:", "unix:", "x", "False"),
        ]
        for remote, claim, kind, match in cases:
            with self.subTest(remote=remote, claim=claim):
                _, got = self.probe({"claim": claim}, REMOTE_ADDR=remote)
                self.assertEqual((got["remote"], got["match"]), (kind, match))


class IpProbeLimitTest(IpProbeCase):
    """줄 수 상한."""

    def test_requests_over_the_limit_get_the_same_answer(self):
        under, _ = self.probe({"claim": CLAIM, "nonce": "made-up"}, HTTP_X_REAL_IP=CLAIM)
        with mock.patch.object(ip_probe, "_lines_left", 0):
            with self.assertNoLogs(LOGGER, "DEBUG"):
                over = [
                    self.client.get(URL, {"claim": CLAIM, "nonce": "made-up"}, HTTP_X_REAL_IP=CLAIM),
                    self.client.get(URL, {"claim": CLAIM}, HTTP_X_REAL_IP=OTHER),
                    self.client.get(URL),
                    self.client.head(URL),
                ]
        for res in over:
            self.assertEqual(self.seen_by_caller(res), self.seen_by_caller(under))

    def test_limit_stays_shut_once_reached(self):
        with mock.patch.object(ip_probe, "_lines_left", 3):
            with self.assertLogs(LOGGER, "WARNING") as logs:
                for _ in range(50):
                    self.assertEqual(self.client.get(URL).status_code, 204)
            self.assertEqual(len(logs.output), 3)
            # 0 아래로 내려가며 다른 길이 열리지 않는다.
            self.assertEqual(ip_probe._lines_left, 0)

    def test_negative_count_logs_nothing(self):
        with mock.patch.object(ip_probe, "_lines_left", -5):
            with self.assertNoLogs(LOGGER, "DEBUG"):
                self.assertEqual(self.client.get(URL, {"claim": CLAIM}).status_code, 204)

    def test_requests_that_are_not_measured_do_not_use_up_the_limit(self):
        with mock.patch.object(ip_probe, "_lines_left", 1):
            with self.assertLogs("django.request", "WARNING"):
                self.client.post(URL)
                self.client.delete(URL)
            self.client.options(URL)
            self.client.get("/api/app/ip-probe")
            with self.assertLogs(LOGGER, "WARNING") as logs:
                self.client.get(URL)
            self.assertEqual(len(logs.output), 1)

    def test_threads_together_do_not_run_far_past_the_limit(self):
        limit, threads, each = 20, 8, 40
        start = threading.Barrier(threads)
        codes: list[int] = []

        def hammer() -> None:
            client = Client()
            start.wait()
            for _ in range(each):
                codes.append(client.get(URL, {"claim": CLAIM}, HTTP_X_REAL_IP=CLAIM).status_code)

        with mock.patch.object(ip_probe, "_lines_left", limit):
            with self.assertLogs(LOGGER, "WARNING") as logs:
                workers = [threading.Thread(target=hammer) for _ in range(threads)]
                for worker in workers:
                    worker.start()
                for worker in workers:
                    worker.join()
        self.assertEqual(codes, [204] * (threads * each))
        # 잠그지 않으므로 정확한 수를 단정하지 않는다. 늘 성립하는 것은 상한만큼은 나간다는
        # 것이고, 보려는 것은 요청 320번이 줄 320개가 되지 않는다는 것이다. 재 보면 20 이다.
        self.assertGreaterEqual(len(logs.output), limit)
        self.assertLessEqual(len(logs.output), limit * threads)
        for line in logs.output:
            self.fields(line)


class IpProbeResponseTest(IpProbeCase):
    """부른 쪽은 아무것도 알 수 없다."""

    def test_response_is_identical_whatever_is_sent(self):
        plain, _ = self.probe()
        self.assertEqual(plain.content, b"")
        requests = [
            ({"claim": CLAIM}, {"HTTP_X_REAL_IP": CLAIM, "HTTP_X_FORWARDED_FOR": CLAIM}),
            ({"claim": CLAIM}, {"HTTP_X_REAL_IP": OTHER}),
            ({"claim": "127.0.0.1"}, {}),  # 테스트 클라이언트의 REMOTE_ADDR 과 같다
            ({"claim": CLAIM, "nonce": "made-up"}, {"HTTP_X_FORWARDED_FOR": f"{OTHER}, {CLAIM}"}),
            ({"claim": "not-an-address", "nonce": "\x00"}, {"REMOTE_ADDR": ""}),
            ({"claim": "z" * 100_000}, {"HTTP_X_REAL_IP": ",".join([CLAIM] * 50_000)}),
            ({"claim": CLAIM}, {"HTTP_AUTHORIZATION": "Token made-up"}),
        ]
        for params, headers in requests:
            with self.subTest(params=str(params)[:40], headers=str(headers)[:40]):
                res, _ = self.probe(params, **headers)
                self.assertEqual(self.seen_by_caller(res), self.seen_by_caller(plain))

    def test_cookies_do_not_matter(self):
        self.client.cookies["sessionid"] = "made-up-session"
        self.probe({"claim": CLAIM})

    def test_head_is_measured_like_get(self):
        with self.assertLogs(LOGGER, "WARNING") as logs:
            res = self.client.head(URL, {"claim": CLAIM}, HTTP_X_REAL_IP=CLAIM)
        self.assertEqual((res.status_code, res.content), (204, b""))
        self.assertEqual(self.fields(logs.output[0])["real_pos"], "0")

    def test_options_says_the_same_thing_for_any_input(self):
        with self.assertNoLogs(LOGGER, "DEBUG"):
            plain = self.client.options(URL)
            matching = self.client.options(
                f"{URL}?claim={CLAIM}", HTTP_X_REAL_IP=CLAIM, HTTP_X_FORWARDED_FOR=CLAIM
            )
        self.assertEqual(self.seen_by_caller(matching), self.seen_by_caller(plain))
        # 뷰 클래스에 설명 글을 달면 이 응답으로 누구에게나 나간다.
        self.assertEqual(plain.json()["description"], "")

    def test_requests_that_do_not_reach_the_view_are_not_measured(self):
        many = "&".join(f"a{i}=1" for i in range(settings.DATA_UPLOAD_MAX_NUMBER_FIELDS + 1))
        attempts = [
            ("post", URL, {}, 405),
            ("put", URL, {}, 405),
            ("delete", URL, {}, 405),
            ("get", URL, {"CONTENT_LENGTH": str(MAX_BODY_BYTES + 1)}, 413),
            ("get", f"{URL}?{many}", {}, 400),
        ]
        for method, url, extra, expected in attempts:
            with self.subTest(method=method, expected=expected):
                joiner = "&" if "?" in url else "?"
                # 이때 남는 다른 로그(django.request 등)에도 받은 값이 없어야 한다.
                with self.assertLogs(level="DEBUG") as logs:
                    res = getattr(self.client, method)(
                        f"{url}{joiner}claim={CLAIM}&nonce=made-up-marker",
                        HTTP_X_REAL_IP=CLAIM,
                        HTTP_X_FORWARDED_FOR=OTHER,
                        **extra,
                    )
                self.assertEqual(res.status_code, expected)
                self.assertNotIn(LOGGER, [record.name for record in logs.records])
                for record in logs.records:
                    for sent in (CLAIM, OTHER, "made-up-marker"):
                        self.assertNotIn(sent, record.getMessage())

    def test_address_without_trailing_slash_is_not_measured(self):
        # curl 로 잴 때 끝 슬래시를 빼면 301 만 받고 로그에는 아무것도 안 남는다.
        with self.assertNoLogs(LOGGER, "DEBUG"):
            res = self.client.get(f"/api/app/ip-probe?claim={CLAIM}", HTTP_X_REAL_IP=CLAIM)
        self.assertEqual(res.status_code, 301)
