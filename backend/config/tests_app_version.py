"""앱 버전 확인 주소 /api/app/version/ (config/app_version.py).

DB 를 쓰지 않는 주소라 SimpleTestCase 다. 인증을 태우도록 바뀌면 토큰을 실어 보내는
test_broken_token_does_not_block 이 토큰을 찾으러 DB 에 가다가 "DB 질의 금지" 로 깨진다.
"""

from unittest import mock

from django.test import SimpleTestCase, override_settings

URL = "/api/app/version/"


class AppVersionTest(SimpleTestCase):
    def test_answers_without_login(self):
        res = self.client.get(URL)
        self.assertEqual(res.status_code, 200)

    def test_field_names_the_installed_app_reads(self):
        # 폰에 깔린 앱이 이 네 이름을 읽는다. 이름을 바꾸거나 빼면 여기서 먼저 깨져야 한다.
        body = self.client.get(URL).json()
        self.assertEqual(
            set(body),
            {"min_version_code", "latest_version_code", "store_url", "policy_notice"},
        )
        self.assertIsInstance(body["min_version_code"], int)
        self.assertIsInstance(body["latest_version_code"], int)
        self.assertIsInstance(body["policy_notice"], str)

    @override_settings(ANDROID_MIN_VERSION_CODE=7, ANDROID_LATEST_VERSION_CODE=9)
    def test_values_come_from_settings(self):
        body = self.client.get(URL).json()
        self.assertEqual(body["min_version_code"], 7)
        self.assertEqual(body["latest_version_code"], 9)

    def test_store_url_is_this_app_on_play(self):
        body = self.client.get(URL).json()
        self.assertEqual(
            body["store_url"],
            "https://play.google.com/store/apps/details?id=com.devvoca.app",
        )

    def test_policy_notice_is_the_sentence_for_the_app_home(self):
        with mock.patch("config.app_version.policy_notice", return_value="알림 글"):
            self.assertEqual(self.client.get(URL).json()["policy_notice"], "알림 글")

    def test_broken_token_does_not_block(self):
        # 오래 안 쓴 앱은 만료된 토큰을 실어 보낸다. 그 사람이 업데이트 안내를 못 받으면 안 된다.
        res = self.client.get(URL, HTTP_AUTHORIZATION="Token expired-or-made-up")
        self.assertEqual(res.status_code, 200)

    def test_only_get(self):
        self.assertEqual(self.client.post(URL).status_code, 405)
