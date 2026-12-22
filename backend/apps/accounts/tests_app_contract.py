"""Android 앱이 읽는 응답의 모양을 고정한다 - 회원(accounts).

웹은 병합하면 모든 사용자에게 바로 바뀐다. 폰에 깔린 앱은 사용자가 업데이트할 때까지 옛
코드로 돈다. 그래서 앱이 읽는 응답에서 칸을 빼거나 이름·타입을 바꾸면 깔린 앱이 깨진다
(CLAUDE.md 의 "Kotlin 앱으로 옮기는 중"). 이 테스트는 그런 변경을 병합 전에 잡는다.
앱을 만드는 쪽은 이 파일의 모양을 보고 응답 클래스를 만든다.

- 앱이 부르는 대로 부른다. Next 를 거치지 않고, 로그인은 `Authorization: Token <키>` 다.
  테스트의 `token=` 이 있으면 로그인이 필요한 주소이고, 없으면 로그인 없이 되는 주소다.
- 응답의 칸 이름과 JSON 타입을 통째로 견준다. 칸이 하나 늘어도 깨진다. 늘리는 것은
  괜찮지만, 그때 이 파일의 모양에 그 칸을 더해야 앱 쪽이 이 파일만 보고 무엇이 오는지
  안다.
- 값의 뜻(점수가 맞는지 등)은 보지 않는다. 그건 각 기능의 테스트가 본다.

모양을 읽는 법.

- `str`, `int`, `bool` 은 JSON 타입이다. `int` 가운데 시각을 담는 칸은 32비트를 넘는다.
  그런 칸은 옆에 적어 뒀고 Kotlin 에서는 Long 으로 받는다.
- `Nullable(...)` 로 적힌 칸만 null 이 온다. 나머지 글자 칸은 값이 없으면 null 이 아니라
  빈 글자("")가 온다.
- `"photo"` 처럼 따옴표로 적힌 것은 그 값 그대로 온다는 뜻이다.
- 값이 몇 가지로 정해진 글자 칸(kind, reason 등)은 옆 주석에 지금 값을 적었다. **이 값은
  늘 수 있다.** 앱은 모르는 값이 와도 죽지 않게 받는다.
- `ListOf(...)` 는 목록이다. **실제 응답의 목록은 어느 것이든 빌 수 있다.** `allow_empty`
  는 "이 테스트가 항목을 하나는 채워 넣었는가" 를 정하는 것이지 앱에 하는 약속이 아니다.
- 날짜는 `2026-12-09` 꼴, 시각은 `2026-12-09T12:34:56.789+09:00` 꼴의 글자다.

여기 없는 것.

- 요청에 붙이는 인자(검색, 분류, 쪽 번호 등)는 각 뷰의 docstring 에 있다.
- 버전 확인 주소 `/api/app/version/` 의 모양은 backend/config/tests_app_version.py 가 고정한다.
- `email-change/confirm/` 은 앱이 부르지 않는다. 메일의 확인 링크는 웹 화면에서 열린다.

모양을 견주는 함수(problems)와 바탕 클래스는 이 파일에 있고, vocab·learning·concepts 의
tests_app_contract.py 가 가져다 쓴다. 같은 폴더의 tests_app_contract_dynamic.py 는 여기서
지나지 않는 갈래(구글 사진, 비밀번호 없는 계정의 거절 등)를 같은 모양으로 본다.
"""

from __future__ import annotations

from unittest import mock

from django.contrib.auth import get_user_model
from django.core.cache import cache
from django.test import TestCase

from .models import LoginToken
from .tests import CONSENT, PASSWORD, _png, _upload
from .throttles import LoginIpThrottle

User = get_user_model()

REMOVED_OR_CHANGED = (
    "\n앱이 읽는 응답에서 칸이 없어졌거나 타입이 바뀌었다. 폰에 깔린 앱이 깨진다"
    "(CLAUDE.md 의 'Kotlin 앱으로 옮기는 중').\n"
    "- 되돌리거나, 옛 칸을 그대로 두고 새 칸을 더한다.\n"
    "- null 이 안 오던 칸에 null 을 주는 것도 타입을 바꾸는 것이다.\n"
)
ONLY_ADDED = (
    "\n앱이 읽는 응답에 칸이 늘었다. 늘리는 것은 괜찮다. 이 테스트의 모양에 그 칸을 더한다"
    "(앱을 만드는 쪽이 이 파일을 보고 무엇이 오는지 안다).\n"
)

# 실패 문구에 적는 타입 이름.
_NAMES = {
    str: "글자",
    int: "정수",
    bool: "참·거짓",
    float: "수",
    dict: "객체",
    list: "목록",
    type(None): "null",
}


def _name(kind: type) -> str:
    return _NAMES.get(kind, kind.__name__)


class Nullable:
    """null 이거나 그 모양."""

    def __init__(self, shape):
        self.shape = shape


class OneOf:
    """여러 모양 중 하나. 조건에 따라 칸이 달라지는 응답에 쓴다."""

    def __init__(self, *shapes):
        self.shapes = shapes


class ListOf:
    """목록. 항목마다 같은 모양이다.

    목록이 비면 항목의 모양을 못 본 채 통과한다. 그래서 기본은 "이 테스트가 항목을 하나는
    채워 넣었어야 한다" 이고, 빈 목록을 일부러 보는 자리만 allow_empty 를 켠다. 실제 응답의
    목록이 안 빈다는 약속이 아니다.
    """

    def __init__(self, item, *, allow_empty: bool = False):
        self.item = item
        self.allow_empty = allow_empty


def problems(value, shape, path: str = "응답") -> list[str]:
    """value 가 shape 와 어긋나는 곳을 사람이 읽을 문장으로 돌려준다. 맞으면 빈 목록.

    shape 로 쓸 수 있는 것: 타입(str, int, bool, float), 글자 값("photo" 처럼 그 값이어야
    함), None, dict(칸 이름 -> 모양), Nullable, OneOf, ListOf.
    """
    if isinstance(shape, Nullable):
        return [] if value is None else problems(value, shape.shape, path)
    if isinstance(shape, OneOf):
        tries = [problems(value, option, path) for option in shape.shapes]
        if any(not found for found in tries):
            return []
        return [f"{path}: 어느 모양과도 맞지 않는다 - " + " / ".join("; ".join(t) for t in tries)]
    if isinstance(shape, ListOf):
        if not isinstance(value, list):
            return [f"{path}: 목록이어야 하는데 {_name(type(value))}"]
        if not value and not shape.allow_empty:
            return [f"{path}: 비어 있어 항목의 모양을 볼 수 없다(테스트 데이터를 채운다)"]
        found: list[str] = []
        for index, item in enumerate(value):
            found += problems(item, shape.item, f"{path}[{index}]")
        return found
    if isinstance(shape, dict):
        if not isinstance(value, dict):
            return [f"{path}: 객체여야 하는데 {_name(type(value))}"]
        found = []
        for key in sorted(shape.keys() - value.keys()):
            found.append(f"{path}.{key}: 칸이 없어졌다")
        for key in sorted(value.keys() - shape.keys()):
            found.append(f"{path}.{key}: 칸이 늘었다")
        for key in sorted(shape.keys() & value.keys()):
            found += problems(value[key], shape[key], f"{path}.{key}")
        return found
    if shape is None:
        return [] if value is None else [f"{path}: null 이어야 하는데 {_name(type(value))}"]
    if isinstance(shape, str):
        return [] if value == shape else [f"{path}: {shape!r} 이어야 하는데 {value!r}"]
    if shape is float:
        # JSON 은 1.0 을 1 로 적기도 한다.
        ok = type(value) in (int, float)
        return [] if ok else [f"{path}: 수여야 하는데 {_name(type(value))}"]
    if shape in (str, int, bool):
        # bool 은 int 의 자식이라 isinstance 로 보면 true 가 정수 칸을 통과한다.
        if type(value) is not shape:
            return [f"{path}: {_name(shape)}여야 하는데 {_name(type(value))}"]
        return []
    # [str] 이나 list, dict 를 그대로 적으면 안쪽을 보지 않고 지나가므로 받지 않는다.
    raise TypeError(f"{path}: 모양으로 쓸 수 없는 값 {shape!r}. ListOf, dict, 타입을 쓴다.")


def page_of(item) -> dict:
    """쪽으로 나뉜 목록. 한 쪽은 20개이고 앱이 크기를 바꿀 수 없다.

    next·previous 는 다음·앞 쪽을 부를 전체 주소(http 로 시작)이고, 없으면 null 이다.
    """
    return {"count": int, "next": Nullable(str), "previous": Nullable(str), "results": ListOf(item)}


def field_errors_of(*fields: str) -> dict:
    """400 가운데 입력 칸마다 문구 목록이 오는 본문. 칸 이름은 요청의 칸 이름과 같다.

    어느 칸에도 속하지 않는 오류는 `non_field_errors` 아래에 온다.
    """
    return {field: ListOf(str) for field in fields}


# 그 밖의 거절(400 일부, 401, 403, 404, 429)은 문구 하나다.
DETAIL = {"detail": str}


class ContractCase(TestCase):
    """앱처럼 부르고 응답의 모양을 견주는 테스트의 바탕."""

    def setUp(self):
        # 시도 제한 카운터가 DB 캐시 표에 있다. 앞 테스트가 남긴 수가 429 를 만든다.
        cache.clear()

    def make_user(self, name: str = "app-user"):
        """이메일은 아스키만 받는다. 이름은 이메일 앞부분으로 쓰고 화면 이름도 같게 둔다."""
        return User.objects.create_user(
            email=f"{name}@example.com", password=PASSWORD, display_name=name
        )

    def token_for(self, user) -> str:
        """앱이 들고 있을 로그인 토큰. 키는 만든 직후의 객체에만 있다."""
        return LoginToken.objects.create(user=user).key

    def call(self, method: str, url: str, body=None, *, token: str = "", expect: int = 200):
        """JSON 으로 부르고 상태 코드를 확인한 뒤 응답을 돌려준다."""
        headers = {"HTTP_AUTHORIZATION": f"Token {token}"} if token else {}
        send = getattr(self.client, method)
        if body is None:
            res = send(url, **headers)
        else:
            res = send(url, body, content_type="application/json", **headers)
        self.assertEqual(res.status_code, expect, res.content.decode("utf-8", "replace")[:300])
        return res

    def assert_shape(self, value, shape):
        found = problems(value, shape)
        if found:
            only_added = all(line.endswith("칸이 늘었다") for line in found)
            self.fail((ONLY_ADDED if only_added else REMOVED_OR_CHANGED) + "\n".join(found))


# 프로필 그림. type 이 모양을 가른다.
# - "photo": url 에 그림 주소가 온다. 올린 사진이면 `/api/accounts/photo/<uuid>/` 꼴의 상대
#   경로라 앱이 백엔드 주소를 앞에 붙이고, 구글 사진이면 https 로 시작하는 전체 주소라
#   그대로 쓴다.
# - "preset": key 에 기본 그림의 이름(a1 ~ a6)이 온다.
AVATAR = OneOf({"type": "photo", "url": str}, {"type": "preset", "key": str})

# GET·PATCH /api/accounts/me/, 그리고 로그인 응답 안의 user.
USER = {
    "id": int,
    "email": str,
    "display_name": str,
    # 화면에 보일 이름. display_name 이 비면 "학습자" 다.
    "name": str,
    # 고른 그림. "", "photo", "google", "a1" ~ "a6". 그릴 때는 아래 avatar_display 를 쓴다.
    "avatar": str,
    "avatar_display": AVATAR,
    # 구글 사진의 전체 주소. 없으면 "".
    "google_picture": str,
    # 구글로만 가입해 비밀번호가 없으면 false. 그때 탈퇴는 비밀번호 대신 이메일을 묻는다.
    "has_password": bool,
    # 올린 사진의 상대 경로. 없으면 "".
    "uploaded_photo": str,
    "is_staff": bool,
    # 고른 하루 공부량. "", "5m", "10m", "30m".
    "daily_length": str,
}

# POST signup/(201), login/(200), google/(새 계정 201, 있던 계정 200).
AUTH_RESULT = {"token": str, "user": USER}

# POST token/renew/. issued_at 은 토큰을 내준 시각(1970년 기준 초)이라 Long 으로 받는다.
TOKEN_RENEWED = {"token": str, "issued_at": int}

# POST password/. 비밀번호를 바꾸면 다른 기기의 로그인이 끊기고 새 토큰이 온다.
# created 는 첫 비밀번호를 정할 수 있던 때의 칸이다. 이제 늘 false 다.
PASSWORD_CHANGED = {"token": str, "user": USER, "created": bool}

# POST email-change/(202). 확인 메일을 보낸 주소.
EMAIL_CHANGE_ASKED = {"sent_to": str}

# POST password-reset/(202). 가입된 이메일이든 아니든 같은 안내 글이 온다.
PASSWORD_RESET_ASKED = {"detail": str}


class SignInContractTest(ContractCase):
    def test_signup(self):
        body = {"email": "new@example.com", "password": PASSWORD, **CONSENT}
        res = self.call("post", "/api/accounts/signup/", body, expect=201)
        self.assert_shape(res.json(), AUTH_RESULT)

    def test_login(self):
        user = self.make_user()
        body = {"email": user.email, "password": PASSWORD}
        res = self.call("post", "/api/accounts/login/", body)
        self.assert_shape(res.json(), AUTH_RESULT)

    def test_google_first_time_and_again(self):
        # 앱은 Android 의 구글 로그인이 준 신분 토큰(credential)과 자기가 만든 비밀값(nonce)을 보낸다.
        info = {"email": "g@example.com", "name": "구글사용자", "picture": ""}
        body = {"credential": "tok", "nonce": "n1"}
        with mock.patch("apps.accounts.views.verify_google_credential", return_value=info):
            first = self.call("post", "/api/accounts/google/", {**body, **CONSENT}, expect=201)
            again = self.call("post", "/api/accounts/google/", body)
        self.assert_shape(first.json(), AUTH_RESULT)
        self.assert_shape(again.json(), AUTH_RESULT)

    def test_google_new_account_without_consent(self):
        # 이 오류만 detail 이 아니라 code 다. 앱은 이 값을 보고 동의 화면을 띄운다.
        info = {"email": "g2@example.com", "name": "구글사용자", "picture": ""}
        with mock.patch("apps.accounts.views.verify_google_credential", return_value=info):
            res = self.call(
                "post", "/api/accounts/google/", {"credential": "tok", "nonce": "n1"}, expect=400
            )
        self.assertEqual(res.json(), {"code": "consent_required"})

    def test_logout(self):
        token = self.token_for(self.make_user())
        res = self.call("post", "/api/accounts/logout/", token=token, expect=204)
        self.assertEqual(res.content, b"")

    def test_token_renew(self):
        token = self.token_for(self.make_user())
        res = self.call("post", "/api/accounts/token/renew/", token=token)
        self.assert_shape(res.json(), TOKEN_RENEWED)

    def test_password_reset(self):
        # 로그인 없이 부른다. 숫자를 받고(202), 숫자와 새 비밀번호를 보내면 로그인 응답이 온다.
        # 숫자가 틀리거나 시간이 지났으면 400 이고 오류는 code 칸 아래 글 목록이다.
        user = self.make_user()
        with mock.patch("apps.accounts.views.send_account_mail") as sent:
            asked = self.call(
                "post", "/api/accounts/password-reset/", {"email": user.email}, expect=202
            )
        self.assert_shape(asked.json(), PASSWORD_RESET_ASKED)
        code = next(
            line for line in sent.call_args.kwargs["body"].splitlines() if line.isdigit()
        )
        wrong = self.call(
            "post",
            "/api/accounts/password-reset/confirm/",
            {"email": user.email, "code": f"{(int(code) + 1) % 10**6:06d}", "new_password": PASSWORD + "-x"},
            expect=400,
        )
        self.assert_shape(wrong.json(), {"code": ListOf(str)})
        done = self.call(
            "post",
            "/api/accounts/password-reset/confirm/",
            {"email": user.email, "code": code, "new_password": PASSWORD + "-x"},
        )
        self.assert_shape(done.json(), AUTH_RESULT)


class ProfileContractTest(ContractCase):
    def setUp(self):
        super().setUp()
        self.user = self.make_user()
        self.token = self.token_for(self.user)

    def test_me(self):
        res = self.call("get", "/api/accounts/me/", token=self.token)
        self.assert_shape(res.json(), USER)
        self.assertEqual(res.json()["avatar_display"]["type"], "preset")

    def test_change_profile(self):
        # 바꿀 수 있는 칸은 이 셋뿐이다.
        body = {"display_name": "새이름", "avatar": "a2", "daily_length": "10m"}
        res = self.call("patch", "/api/accounts/me/", body, token=self.token)
        self.assert_shape(res.json(), USER)

    def test_change_password(self):
        body = {"current_password": PASSWORD, "new_password": PASSWORD + "-next"}
        res = self.call("post", "/api/accounts/password/", body, token=self.token)
        self.assert_shape(res.json(), PASSWORD_CHANGED)

    def test_ask_to_change_email(self):
        body = {"new_email": "Moved@Example.com", "current_password": PASSWORD}
        # 테스트에는 발송 계정이 없어 실제 발송은 대신한다(tests.py 의 EmailChangeTest 와 같다).
        with mock.patch("apps.accounts.views.send_account_mail") as sent:
            res = self.call(
                "post", "/api/accounts/email-change/", body, token=self.token, expect=202
            )
        self.assert_shape(res.json(), EMAIL_CHANGE_ASKED)
        sent.assert_called_once()

    def test_delete_account(self):
        # 비밀번호가 있는 계정은 current_password, 구글로만 가입한 계정은 email 을 보낸다.
        body = {"current_password": PASSWORD}
        res = self.call("delete", "/api/accounts/me/", body, token=self.token, expect=204)
        self.assertEqual(res.content, b"")

    def test_photo_upload_then_the_picture_then_removal(self):
        # 사진은 JSON 이 아니라 multipart 로, 칸 이름 photo 에 실어 보낸다.
        auth = {"HTTP_AUTHORIZATION": f"Token {self.token}"}
        res = self.client.post("/api/accounts/photo/", {"photo": _upload(_png())}, **auth)
        self.assertEqual(res.status_code, 200, res.content[:300])
        user = res.json()
        self.assert_shape(user, USER)
        self.assertEqual(user["avatar_display"]["type"], "photo")
        # 사진 주소는 상대 경로다. 앱은 백엔드 주소를 앞에 붙여 로그인 없이 받는다.
        self.assertEqual(user["avatar_display"]["url"], user["uploaded_photo"])
        self.assertRegex(user["uploaded_photo"], r"^/api/accounts/photo/[0-9a-f-]{36}/$")
        picture = self.client.get(user["uploaded_photo"])
        self.assertEqual(picture.status_code, 200)
        self.assertEqual(picture["Content-Type"], "image/webp")

        removed = self.call("delete", "/api/accounts/photo/", token=self.token)
        self.assert_shape(removed.json(), USER)
        self.assertEqual(removed.json()["uploaded_photo"], "")


class ErrorContractTest(ContractCase):
    """앱이 안내 문구를 고를 때 읽는 오류 본문."""

    def test_field_errors_are_lists_of_text_under_the_field_name(self):
        # 가입에서 아무것도 안 채우면 꼭 있어야 하는 칸 다섯이 자기 이름 아래에 문구를 받는다.
        res = self.call("post", "/api/accounts/signup/", {}, expect=400)
        self.assert_shape(
            res.json(),
            field_errors_of(
                "email", "password", "terms_agreed", "disclosure_agreed", "age_confirmed"
            ),
        )

    def test_wrong_login_is_under_non_field_errors(self):
        body = {"email": "nobody@example.com", "password": PASSWORD}
        res = self.call("post", "/api/accounts/login/", body, expect=400)
        self.assert_shape(res.json(), field_errors_of("non_field_errors"))

    def test_no_token_and_dead_token_are_401_with_detail(self):
        # 403 이 아니라 401 이다. 앱은 401 을 보고 로그인 화면으로 보낸다.
        for token in ("", "0" * 40):
            with self.subTest(token=token):
                res = self.call("get", "/api/accounts/me/", token=token, expect=401)
                self.assert_shape(res.json(), DETAIL)

    def test_dead_token_is_401_even_where_login_is_not_needed(self):
        # 로그인 없이 되는 주소도 죽은 토큰을 실으면 401 이다. 앱은 토큰을 떼고 다시 부른다.
        res = self.call("get", "/api/vocab/words/", token="0" * 40, expect=401)
        self.assert_shape(res.json(), DETAIL)
        self.call("get", "/api/vocab/words/")

    def test_too_many_requests_has_detail_and_retry_after_seconds(self):
        user = self.make_user()
        body = {"email": user.email, "password": PASSWORD}
        with mock.patch.object(LoginIpThrottle, "get_rate", return_value="1/min"):
            self.call("post", "/api/accounts/login/", body)
            res = self.call("post", "/api/accounts/login/", body, expect=429)
        self.assert_shape(res.json(), DETAIL)
        # 기다릴 시간은 본문이 아니라 머리에 초로 온다.
        self.assertTrue(res["Retry-After"].isdigit())


class ProblemsTest(TestCase):
    """모양을 견주는 함수가 실제로 무는지."""

    def test_same_shape_has_no_problems(self):
        shape = {
            "id": int,
            "tags": ListOf(str),
            "next": Nullable(str),
            "who": OneOf({"a": int}, {"b": str}),
        }
        value = {"id": 1, "tags": ["x"], "next": None, "who": {"b": "y"}}
        self.assertEqual(problems(value, shape), [])

    def test_missing_added_and_retyped_fields_are_all_reported(self):
        found = problems({"id": "1", "extra": 0}, {"id": int, "name": str})
        self.assertEqual(len(found), 3)
        self.assertTrue(any("name" in line and "없어졌다" in line for line in found))
        self.assertTrue(any("extra" in line and "늘었다" in line for line in found))
        self.assertTrue(any("id" in line and "정수" in line for line in found))

    def test_true_is_not_a_number_and_null_is_not_text(self):
        self.assertTrue(problems(True, int))
        self.assertTrue(problems(None, str))
        self.assertEqual(problems(None, Nullable(str)), [])

    def test_empty_list_hides_item_shape_unless_allowed(self):
        self.assertTrue(problems([], ListOf(int)))
        self.assertEqual(problems([], ListOf(int, allow_empty=True)), [])
        self.assertTrue(problems([1, "2"], ListOf(int)))

    def test_one_of_needs_one_full_match(self):
        self.assertTrue(problems({"a": 1, "b": "x"}, OneOf({"a": int}, {"b": str})))

    def test_a_written_value_must_be_that_value(self):
        # 그림의 type 처럼 값이 모양을 가르는 칸. 값과 칸이 어긋나면 잡는다.
        self.assertEqual(problems({"type": "photo", "url": "/p/"}, AVATAR), [])
        self.assertEqual(problems({"type": "preset", "key": "a1"}, AVATAR), [])
        self.assertTrue(problems({"type": "preset", "url": "a1"}, AVATAR))
        self.assertTrue(problems({"type": "emoji", "key": "x"}, AVATAR))

    def test_shapes_that_would_skip_the_inside_are_refused(self):
        for careless in (list, dict, [str], (str, int)):
            with self.subTest(shape=careless), self.assertRaises(TypeError):
                problems([], careless)
