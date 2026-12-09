"""앱이 읽는 응답의 모양 - tests_app_contract.py 의 테스트 데이터가 지나지 않는 갈래.

모양(상수)은 tests_app_contract.py 의 것을 그대로 가져다 쓴다. 여기서는 그 모양이 다른
갈래에서도 맞는지만 본다: 구글 사진이 있는 계정, 비밀번호가 없는 계정의 첫 비밀번호,
고른 그림에 따른 avatar_display, 관리자 계정, 하루 지난 토큰의 이어 가기, 그리고 거절 응답의
본문(칸 이름 아래 문구 목록이거나 detail 하나).
"""

from __future__ import annotations

from datetime import timedelta
from unittest import mock

from django.utils import timezone

from .mail import MailNotConfigured
from .models import LoginToken
from .tests import CONSENT, PASSWORD, _png, _upload
from .tests_app_contract import (
    AUTH_RESULT,
    DETAIL,
    USER,
    ContractCase,
    OneOf,
    field_errors_of,
)

ME = "/api/accounts/me/"
PHOTO = "/api/accounts/photo/"
PICTURE = "https://lh3.googleusercontent.com/a/picture"

# 비밀번호를 바꾸거나 처음 정한 응답. 로그인 응답에 created 하나가 더 있다.
PASSWORD_RESULT = {**AUTH_RESULT, "created": bool}


class GoogleAccountTest(ContractCase):
    def google(self, email: str = "g@example.com", *, picture: str = PICTURE) -> dict:
        """구글로 처음 들어온다. 응답(token, user)을 돌려준다."""
        info = {"email": email, "name": "구글사용자", "picture": picture}
        body = {"credential": "tok", "nonce": "n1", **CONSENT}
        with mock.patch("apps.accounts.views.verify_google_credential", return_value=info):
            res = self.call("post", "/api/accounts/google/", body, expect=201).json()
        self.assert_shape(res, AUTH_RESULT)
        return res

    def test_google_picture_is_the_avatar_and_there_is_no_password(self):
        user = self.google()["user"]
        self.assertEqual(user["google_picture"], PICTURE)
        self.assertEqual(user["avatar_display"], {"type": "photo", "url": PICTURE})
        self.assertFalse(user["has_password"])
        self.assertEqual(user["avatar"], "")

    def test_first_password_of_a_google_account_says_created(self):
        """비밀번호가 없는 계정은 지금 비밀번호 없이 정한다. created 가 true 로 온다."""
        token = self.google()["token"]
        body = {"new_password": PASSWORD}
        first = self.call("post", "/api/accounts/password/", body, token=token).json()
        self.assert_shape(first, PASSWORD_RESULT)
        self.assertTrue(first["created"])
        self.assertTrue(first["user"]["has_password"])
        # 옛 토큰은 끊기고 새 토큰으로 이어진다.
        self.call("get", ME, token=token, expect=401)

        body = {"current_password": PASSWORD, "new_password": PASSWORD + "-next"}
        again = self.call("post", "/api/accounts/password/", body, token=first["token"]).json()
        self.assert_shape(again, PASSWORD_RESULT)
        self.assertFalse(again["created"])

    def test_avatar_display_follows_the_chosen_picture(self):
        """고른 그림마다 avatar_display 가 달라진다. 사진은 url, 기본 그림은 key 다."""
        token = self.google()["token"]
        auth = {"HTTP_AUTHORIZATION": f"Token {token}"}

        chosen = self.call("patch", ME, {"avatar": "a3"}, token=token).json()
        self.assert_shape(chosen, USER)
        self.assertEqual(chosen["avatar_display"], {"type": "preset", "key": "a3"})

        chosen = self.call("patch", ME, {"avatar": "google"}, token=token).json()
        self.assert_shape(chosen, USER)
        self.assertEqual(chosen["avatar_display"], {"type": "photo", "url": PICTURE})

        uploaded = self.client.post(PHOTO, {"photo": _upload(_png())}, **auth).json()
        self.assert_shape(uploaded, USER)
        self.assertEqual(uploaded["avatar_display"]["url"], uploaded["uploaded_photo"])
        self.assertEqual(uploaded["google_picture"], PICTURE)

        # 올린 사진을 둔 채 기본 그림을 고르면 사진 주소는 남고 그릴 것만 바뀐다.
        chosen = self.call("patch", ME, {"avatar": "a1"}, token=token).json()
        self.assert_shape(chosen, USER)
        self.assertEqual(chosen["avatar_display"], {"type": "preset", "key": "a1"})
        self.assertEqual(chosen["uploaded_photo"], uploaded["uploaded_photo"])

        removed = self.call("delete", PHOTO, token=token).json()
        self.assert_shape(removed, USER)
        self.assertEqual(removed["uploaded_photo"], "")

    def test_google_account_without_a_picture_gets_a_preset(self):
        user = self.google(picture="")["user"]
        self.assertEqual(user["avatar_display"]["type"], "preset")
        self.assertIn("key", user["avatar_display"])

    def test_deleting_a_google_account_asks_for_the_email(self):
        account = self.google()
        wrong = self.call(
            "delete", ME, {"email": "other@example.com"}, token=account["token"], expect=400
        )
        self.assert_shape(wrong.json(), field_errors_of("email"))
        body = {"email": account["user"]["email"]}
        self.call("delete", ME, body, token=account["token"], expect=204)


class ProfileBranchTest(ContractCase):
    def setUp(self):
        super().setUp()
        self.user = self.make_user()
        self.token = self.token_for(self.user)

    def test_staff_account(self):
        self.user.is_staff = True
        self.user.save()
        token = self.token_for(self.user)
        me = self.call("get", ME, token=token).json()
        self.assert_shape(me, USER)
        self.assertTrue(me["is_staff"])
        # 관리자 계정은 앱에서 지우지 못한다.
        body = {"current_password": PASSWORD}
        refused = self.call("delete", ME, body, token=token, expect=403)
        self.assert_shape(refused.json(), DETAIL)

    def test_profile_refusals_are_under_the_field_name(self):
        self.make_user("taken")
        cases = {
            "display_name": ["taken", "", " ", "가" * 200, None],
            "avatar": ["nope", "photo", 7],
            "daily_length": ["99m", 7],
        }
        for field, values in cases.items():
            for value in values:
                with self.subTest(field=field, value=str(value)[:10]):
                    res = self.call("patch", ME, {field: value}, token=self.token, expect=400)
                    self.assert_shape(res.json(), field_errors_of(field))
        # 못 바꾸는 칸은 조용히 무시한다. 관리자가 되거나 이메일을 바꿀 수 없다.
        body = {"is_staff": True, "email": "x@example.com", "id": 1}
        same = self.call("patch", ME, body, token=self.token).json()
        self.assert_shape(same, USER)
        self.assertEqual((same["is_staff"], same["email"]), (False, self.user.email))

    def test_password_refusals_are_under_the_field_name(self):
        cases = (
            (
                {"current_password": "x" + PASSWORD, "new_password": PASSWORD + "-n"},
                "current_password",
            ),
            ({"new_password": PASSWORD + "-n"}, "current_password"),
            ({"current_password": PASSWORD, "new_password": "1"}, "new_password"),
            ({"current_password": PASSWORD}, "new_password"),
        )
        for body, field in cases:
            with self.subTest(field=field, sent=sorted(body)):
                res = self.call(
                    "post", "/api/accounts/password/", body, token=self.token, expect=400
                )
                self.assert_shape(res.json(), field_errors_of(field))

    def test_wrong_password_does_not_delete_the_account(self):
        for body in ({}, {"current_password": "x" + PASSWORD}, {"current_password": 7}, []):
            with self.subTest(body=body):
                res = self.call("delete", ME, body, token=self.token, expect=400)
                self.assert_shape(res.json(), field_errors_of("current_password"))
        self.call("get", ME, token=self.token)

    def test_email_change_refusals(self):
        self.make_user("taken")
        url = "/api/accounts/email-change/"
        cases = (
            (
                {"new_email": "moved@example.com", "current_password": "x" + PASSWORD},
                "current_password",
            ),
            ({"new_email": self.user.email, "current_password": PASSWORD}, "new_email"),
            ({"new_email": "taken@example.com", "current_password": PASSWORD}, "new_email"),
            ({"new_email": "not-an-email", "current_password": PASSWORD}, "new_email"),
        )
        for body, field in cases:
            with self.subTest(field=field, new_email=body["new_email"]):
                res = self.call("post", url, body, token=self.token, expect=400)
                self.assert_shape(res.json(), field_errors_of(field))

        # 메일을 못 보낸 경우는 detail 하나다.
        body = {"new_email": "moved@example.com", "current_password": PASSWORD}
        for error, status in ((MailNotConfigured("no account"), 503), (OSError("refused"), 502)):
            with self.subTest(status=status):
                with mock.patch("apps.accounts.views.send_account_mail", side_effect=error):
                    with self.assertLogs("apps.accounts.views", level="ERROR"):
                        res = self.call("post", url, body, token=self.token, expect=status)
                self.assert_shape(res.json(), DETAIL)

    def test_photo_refusals(self):
        auth = {"HTTP_AUTHORIZATION": f"Token {self.token}"}
        for name, body in (
            ("파일 없음", {}),
            ("그림이 아님", {"photo": _upload(b"not a picture")}),
        ):
            with self.subTest(case=name):
                res = self.client.post(PHOTO, body, **auth)
                self.assertEqual(res.status_code, 400, res.content[:300])
                self.assert_shape(res.json(), field_errors_of("photo"))
        # JSON 으로 보내면 415 다. 사진은 multipart 로만 받는다.
        res = self.call("post", PHOTO, {"photo": "x"}, token=self.token, expect=415)
        self.assert_shape(res.json(), DETAIL)
        # 사진이 없는데 지워도 같은 모양으로 답한다.
        self.assert_shape(self.call("delete", PHOTO, token=self.token).json(), USER)
        # 없는 사진 주소는 404 다.
        missing = self.client.get(f"{PHOTO}00000000-0000-0000-0000-000000000000/")
        self.assertEqual(missing.status_code, 404)
        self.assert_shape(missing.json(), DETAIL)
        self.assertEqual(self.client.get(f"{PHOTO}not-a-uuid/").status_code, 404)

    def email_link_token(self, new_email: str) -> str:
        """이메일 변경을 신청하고 메일에 실린 확인 토큰을 꺼낸다."""
        body = {"new_email": new_email, "current_password": PASSWORD}
        with mock.patch("apps.accounts.views.send_account_mail") as sent:
            self.call("post", "/api/accounts/email-change/", body, token=self.token, expect=202)
        return sent.call_args.kwargs["body"].split("/profile/email/")[1].split()[0]

    def test_email_change_confirm_answers_with_the_user(self):
        """앱이 부르지 않는 주소(메일 링크는 웹에서 열린다). 모양만 적어 둔다.

        로그인한 채 누르면 로그인 응답과 같고(새 토큰), 로그인 없이 누르면 user 만 온다.
        """
        url = "/api/accounts/email-change/confirm/"
        link = self.email_link_token("moved@example.com")
        confirmed = self.call("post", url, {"token": link}, token=self.token).json()
        self.assert_shape(confirmed, AUTH_RESULT)
        self.assertEqual(confirmed["user"]["email"], "moved@example.com")

        self.token = confirmed["token"]
        link = self.email_link_token("again@example.com")
        confirmed = self.call("post", url, {"token": link}).json()
        self.assert_shape(confirmed, {"user": USER})
        self.assertEqual(confirmed["user"]["email"], "again@example.com")

        for bad in ({}, {"token": "nope"}, {"token": 7}, []):
            with self.subTest(body=bad):
                self.assert_shape(self.call("post", url, bad, expect=400).json(), DETAIL)


class TokenBranchTest(ContractCase):
    def test_renewing_a_day_old_token_gives_a_new_one(self):
        user = self.make_user()
        old = self.token_for(user)
        LoginToken.objects.filter(user=user).update(
            created=timezone.now() - LoginToken.RENEW_AFTER - timedelta(minutes=1)
        )
        renewed = self.call("post", "/api/accounts/token/renew/", token=old).json()
        self.assert_shape(renewed, {"token": str, "issued_at": int})
        self.assertNotEqual(renewed["token"], old)
        self.call("get", ME, token=renewed["token"])

    def test_dead_tokens_are_401_with_detail(self):
        user = self.make_user()
        expired = self.token_for(user)
        LoginToken.objects.filter(user=user).update(created=timezone.now() - timedelta(days=400))
        logged_out = self.token_for(self.make_user("second"))
        self.call("post", "/api/accounts/logout/", token=logged_out, expect=204)
        for name, token in (("기한이 지남", expired), ("로그아웃함", logged_out)):
            for method, url in (("get", ME), ("post", "/api/accounts/token/renew/")):
                with self.subTest(token=name, url=url):
                    res = self.call(method, url, token=token, expect=401)
                    self.assert_shape(res.json(), DETAIL)
        # 머리 모양이 다른 것도 401 이다(500 이 아니다).
        for header in ("Token", "Token a b", "Bearer x", "Token " + chr(0xE9)):
            with self.subTest(header=header):
                res = self.client.get(ME, HTTP_AUTHORIZATION=header)
                self.assertEqual(res.status_code, 401, res.content[:300])
                self.assert_shape(res.json(), DETAIL)

    def test_dead_token_is_401_with_detail_where_login_is_not_needed(self):
        """로그인 없이 되는 주소도 죽은 토큰을 실으면 401 이고 본문은 detail 하나다."""
        open_to_guests = (
            ("get", "/api/vocab/words/"),
            ("get", "/api/vocab/words/quiz/"),
            ("post", "/api/vocab/words/grade/"),
            ("get", "/api/vocab/sentences/"),
            ("get", "/api/vocab/talk/question/"),
            ("post", "/api/learning/rounds/"),
            ("get", "/api/learning/leaderboards/weekly/"),
        )
        for method, url in open_to_guests:
            with self.subTest(url=url):
                res = self.call(method, url, token="0" * 40, expect=401)
                self.assert_shape(res.json(), DETAIL)
        # 버전 확인만은 죽은 토큰으로도 답한다. 오래 안 쓴 앱이 업데이트 안내를 받아야 한다.
        self.call("get", "/api/app/version/", token="0" * 40)


class SignInBranchTest(ContractCase):
    def test_signup_refusals_are_under_the_field_name(self):
        self.make_user("taken")
        good = {"email": "new@example.com", "password": PASSWORD, **CONSENT}
        cases = (
            ({**good, "email": "taken@example.com"}, "email"),
            ({**good, "email": "TAKEN@example.com"}, "email"),
            ({**good, "email": ""}, "email"),
            ({**good, "email": "a" * 250 + "@example.com"}, "email"),
            ({**good, "password": "1"}, "password"),
            ({**good, "password": ""}, "password"),
            ({**good, "terms_agreed": False}, "terms_agreed"),
            ({**good, "disclosure_agreed": False}, "disclosure_agreed"),
            ({**good, "age_confirmed": False}, "age_confirmed"),
        )
        for body, field in cases:
            with self.subTest(field=field, email=body["email"][:12]):
                res = self.call("post", "/api/accounts/signup/", body, expect=400)
                self.assert_shape(res.json(), field_errors_of(field))

    def test_bodies_that_are_not_objects_are_400(self):
        for url in ("/api/accounts/signup/", "/api/accounts/login/", "/api/accounts/google/"):
            for body in ([], "text", 7, None):
                with self.subTest(url=url, body=body):
                    res = self.client.post(url, body, content_type="application/json")
                    self.assertEqual(res.status_code, 400, res.content[:300])
                    # 오류 본문은 둘 중 하나다. detail 하나이거나, 칸 이름(또는
                    # non_field_errors) 아래 문구 목록이다.
                    refused = res.json()
                    self.assertTrue(refused)
                    self.assert_shape(refused, OneOf(DETAIL, field_errors_of(*refused)))
            with self.subTest(url=url, body="깨진 JSON"):
                res = self.client.post(url, "{not json", content_type="application/json")
                self.assertEqual(res.status_code, 400, res.content[:300])
                self.assert_shape(res.json(), DETAIL)

    def test_login_with_nothing_filled_in_names_both_fields(self):
        res = self.call("post", "/api/accounts/login/", {}, expect=400)
        self.assert_shape(res.json(), field_errors_of("email", "password"))
        res = self.call("post", "/api/accounts/login/", {"email": "", "password": ""}, expect=400)
        self.assert_shape(res.json(), field_errors_of("email", "password"))

    def test_wrong_method_is_405_with_detail(self):
        res = self.call("get", "/api/accounts/login/", expect=405)
        self.assert_shape(res.json(), DETAIL)

    def test_google_refusals_have_detail(self):
        url = "/api/accounts/google/"
        for body in ({}, {"credential": "", "nonce": "n"}, {"credential": "tok"}, {"code": "c"}):
            with self.subTest(body=body):
                self.assert_shape(self.call("post", url, body, expect=400).json(), DETAIL)

    def test_login_of_an_inactive_account_is_under_non_field_errors(self):
        user = self.make_user()
        user.is_active = False
        user.save()
        body = {"email": user.email, "password": PASSWORD}
        res = self.call("post", "/api/accounts/login/", body, expect=400)
        self.assert_shape(res.json(), field_errors_of("non_field_errors"))
