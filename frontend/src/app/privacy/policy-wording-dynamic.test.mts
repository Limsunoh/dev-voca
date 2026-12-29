/**
 * 처리방침·약관·계정 삭제 안내와 가입·내정보 입력칸의 말 바꾸기를 렌더해서 본다.
 *
 * 실행: cd frontend && npx tsx --test --experimental-test-module-mocks src/app/privacy/policy-wording-dynamic.test.mts
 *
 * 계약:
 *   - "보여지는 이름" 은 "닉네임", "프로필 그림" 은 "프로필 사진" 이다. 옛 말이 화면 글자에도,
 *     속성(aria-label·title·alt·placeholder)에도 남지 않는다.
 *   - 입력칸은 글자만 바뀌었다. name="display_name", maxLength 12 는 그대로다.
 *   - 처리방침 14절은 공고일·시행일과 바뀐 내용 열 항목이다(v7, 12-16·12-18·12-23·12-29 에
 *     더한 줄 포함). 앞 버전 이력은 "이전 버전" 줄까지 모두 지웠다(2026-11-22 사용자 결정). v2~v6 이 다시 나오지 않는다.
 *   - 14절 밖의 본문에 남는 날짜는 버전 줄, 3절 백업 시작일, 7절 v5 공고일 셋뿐이다.
 *   - 처리방침 3·4절과 계정 삭제 안내 4절의 기간 숫자가 서로 맞다.
 *   - 문장을 줄여도 사실은 남는다: 요청 횟수 1분·1시간 단위와 최대 1시간, 관리자 화면
 *     로그인 세기, 문제풀기 6시간 10분, 사목의 요청 방식.
 *     해시값을 "되돌릴 수 없다" 로 과장하지 않는다.
 *
 * v7 전용 부분이 있다. 14절, 14절 밖 본문의 날짜, 버전 줄, 약관 부칙은 v7 의 날짜와 문장을 글자로 박아
 * 두어 DOC_VERSION 이 v7 이 아니면 건너뛴다. 다음 개정 때 이 파일의 v7 절을
 * 지우거나 새 버전에 맞춘다. 옛 말, 입력칸 속성, 기간 일치, 줄이면 안 되는 사실(14절 제외),
 * 해시 과장, 화면 문구, 약관 6조는 버전과 무관해 늘 돈다.
 */
import assert from "node:assert/strict";
import { describe, it, mock } from "node:test";
import type { ReactNode } from "react";
import { createElement } from "react";
import { renderToStaticMarkup } from "react-dom/server";

// next/link 는 브라우저 라우터를 기대한다. 여기서 볼 것은 글자뿐이다.
mock.module("next/link", {
  defaultExport: (props: { href: string; children: ReactNode }) =>
    createElement("a", { href: props.href }, props.children),
});
// ProfileForm 의 useUnsavedGuard 가 부른다.
mock.module("next/navigation", {
  namedExports: {
    useRouter: () => ({ push() {}, replace() {}, back() {}, refresh() {}, prefetch() {} }),
  },
});
// AuthForm 의 구글 버튼과 게스트 시트가 부르는 서버 액션. 실제 파일은 서버 전용 모듈을 불러 읽히지 않는다.
mock.module("@/app/(auth)/google-actions", {
  namedExports: {
    prepareGoogleButton: async () => null,
    googleCredentialAction: async () => {},
  },
});
mock.module("@/app/start/actions", {
  namedExports: { continueAsGuestAction: async () => {} },
});

const { default: PrivacyPage } = await import("./page");
const { default: TermsPage } = await import("../terms/page");
const { default: DeleteAccountPage } = await import("../delete-account/page");
const { AuthForm } = await import("../../components/AuthForm");
const { ProfileForm } = await import("../../components/ProfileForm");
const { GoogleNameNote } = await import("../(auth)/ConsentChecks");
const { DOC_VERSION } = await import("../../components/LegalDoc");

// v7 의 날짜·14절 문장을 글자로 박은 검사는 v7 일 때만 돈다. 다음 개정 때 지우거나 맞춘다.
const V7_ONLY = { skip: DOC_VERSION !== "v7" };

const noop = async () => ({ error: null });

const html = {
  privacy: renderToStaticMarkup(createElement(PrivacyPage)),
  terms: renderToStaticMarkup(createElement(TermsPage)),
  "delete-account": renderToStaticMarkup(createElement(DeleteAccountPage)),
  "가입 화면": renderToStaticMarkup(
    createElement(AuthForm, { mode: "signup", action: noop as never, googleFailed: false }),
  ),
  "로그인 화면": renderToStaticMarkup(
    createElement(AuthForm, { mode: "login", action: noop as never, googleFailed: false }),
  ),
  "내정보 화면": renderToStaticMarkup(
    createElement(ProfileForm, {
      action: async () => ({}),
      initialName: "초롱",
      initialAvatar: "",
      shown: { type: "preset", key: "a1" },
      googlePicture: "",
      uploadPhoto: async () => ({}),
      deletePhoto: async () => ({}),
      uploadedPhoto: "",
    } as never),
  ),
  "구글 이름 안내": renderToStaticMarkup(createElement(GoogleNameNote)),
};

/** 화면에 보이는 글자. JSX 줄바꿈은 공백 하나로 접힌다. */
function text(markup: string): string {
  return markup
    .replace(/<[^>]+>/g, " ")
    .replace(/&quot;/g, '"')
    .replace(/&#x27;/g, "'")
    .replace(/&amp;/g, "&")
    .replace(/\s+/g, " ");
}

function section(markup: string, id: string): string {
  const body = markup.match(new RegExp(`<section[^>]*id="${id}"[^>]*>([\\s\\S]*?)</section>`))?.[1];
  assert.ok(body, `${id} 절을 못 찾았다`);
  return body;
}

/** 절 안의 li 를 글자로. 중첩 목록은 없다. */
function items(markup: string): string[] {
  return [...markup.matchAll(/<li[^>]*>([\s\S]*?)<\/li>/g)].map((m) => text(m[1]).trim());
}

const privacyText = text(html.privacy);
const changes = section(html.privacy, "changes");
const changesText = text(changes);
const bodyText = text(html.privacy.replace(/<section[^>]*id="changes"[\s\S]*?<\/section>/, ""));

// ---------------------------------------------------------------------------

describe("옛 말이 남지 않는다", () => {
  const OLD = [/보여지/, /프로필\s*그림/];

  for (const [name, markup] of Object.entries(html)) {
    it(`${name}: 보이는 글자와 속성 모두에 "보여지는"·"프로필 그림" 이 없다`, () => {
      for (const re of OLD) {
        assert.doesNotMatch(text(markup), re, `${name} 글자`);
        assert.doesNotMatch(markup, re, `${name} 속성`);
      }
    });
  }

  it("세 문서는 새 말을 실제로 쓴다(지우기만 하고 비워 두지 않았다)", () => {
    for (const name of ["privacy", "terms", "delete-account"] as const) {
      assert.match(text(html[name]), /닉네임/, name);
    }
    assert.match(privacyText, /닉네임·프로필 사진·점수를 순위표에/);
    assert.match(text(html.terms), /제7조 \(닉네임과 프로필 사진\)/);
    assert.match(text(html.terms), /표시되는 이름과 사진을 말합니다/);
  });

  it("약관 제7조 1항: 닉네임 최대 12자, 프로필 사진은 아바타·올린 사진·구글 사진 중 하나", () => {
    // 1항을 두 문장으로 나누며 "무엇 중 하나" 가 빠지기 쉽다. 세 가지가 모두 남아야 한다.
    const first = items(section(html.terms, "art7"))[0] ?? "";
    assert.match(first, /^회원은 닉네임\(최대 12자\)과 프로필 사진을 정할 수 있습니다\./);
    assert.match(
      first,
      /프로필 사진은 제공되는 아바타, 직접 올린 사진, 구글 프로필 사진 중 하나입니다\.$/,
    );
  });

  it("약관 목차가 바뀐 제7조 제목으로 art7 을 가리킨다", () => {
    assert.match(html.terms, /<a href="#art7"[^>]*>제7조 \(닉네임과 프로필 사진\)<\/a>/);
    assert.match(html.terms, /<section[^>]*id="art7"/);
  });
});

describe("입력칸은 글자만 바뀌었다", () => {
  it("가입 화면: 닉네임 label 이 display_name 칸을 가리키고 maxLength 12·nickname 자동완성이 그대로다", () => {
    const signup = html["가입 화면"];
    const input = signup.match(/<input[^>]*name="display_name"[^>]*>/)?.[0];
    assert.ok(input, "display_name 칸이 없다");
    assert.match(input, /maxLength="12"/);
    assert.match(input, /type="text"/);
    assert.match(input, /autoComplete="nickname"/);
    const id = input.match(/id="([^"]+)"/)?.[1];
    assert.ok(id, "칸에 id 가 없다");
    const label = signup.match(new RegExp(`<label[^>]*for="${id}"[^>]*>([\\s\\S]*?)</label>`))?.[1];
    assert.ok(label, "칸을 가리키는 label 이 없다");
    // 가입 화면 label 에는 "(선택)" 표시가 붙는다. 이름 자리는 닉네임이다.
    assert.match(text(label).trim(), /^닉네임(?: \(선택\))?$/);
    assert.match(text(signup), /순위표에 뜰 닉네임입니다\. 12자까지 쓸 수 있고, 비워두면 알아서 지어드립니다\./);
  });

  it("로그인 화면에는 닉네임 칸이 없다", () => {
    assert.doesNotMatch(html["로그인 화면"], /name="display_name"/);
    assert.doesNotMatch(text(html["로그인 화면"]), /닉네임/);
  });

  it("내정보 화면: label 이 닉네임이고 칸은 display_name·maxLength 12·required 그대로다", () => {
    const profile = html["내정보 화면"];
    const label = profile.match(/<label[^>]*for="display_name"[^>]*>([\s\S]*?)<\/label>/)?.[1];
    assert.ok(label);
    assert.equal(text(label).trim(), "닉네임");
    const input = profile.match(/<input[^>]*id="display_name"[^>]*>/)?.[0];
    assert.ok(input);
    assert.match(input, /name="display_name"/);
    assert.match(input, /maxLength="12"/);
    assert.match(input, /required=""/);
    assert.match(input, /value="초롱"/);
  });
});

describe("처리방침 14절", V7_ONLY, () => {
  const lis = items(changes);

  it("공고일·시행일, 바뀐 내용 열 항목 - 열두 항목뿐이다", () => {
    assert.equal(lis.length, 12, lis.join("\n"));
    assert.equal(lis[0], "공고일: 2026년 12월 12일");
    assert.equal(lis[1], "시행일: 2026년 12월 19일");
    assert.match(lis[2], /^바뀐 내용: Android 앱에서 처리하는 방식을 적었습니다\. 웹에서 처리하는 방식은 바뀌지 않습니다\.$/);
  });

  it("앞 버전 이력이 남지 않는다", () => {
    assert.equal(changesText.match(/바뀐 내용/g)?.length, 1);
    for (const re of [/이전 버전/, /다른 곳은/, /달랐던/, /바꾼\s*내용/, /공고,/, /11월/, /12월 2일/, /나머지 문장은/, /v[2-6]\b/]) {
      assert.doesNotMatch(changesText, re);
    }
  });

  it("Android 앱의 바뀐 내용이 본문의 제 절을 가리킨다", () => {
    assert.match(changesText, /폰의 음성 인식 기능을 씁니다.*?음성이 폰 밖으로\s*나가지 않습니다\. 지원하지 않거나, 영어를 알아듣지 못하거나, 시작하지\s*못하면.*?마이크는 선택\s*권한입니다\(2절 바목\)/);
    assert.match(changesText, /폰의 앱 저장 공간에\s*두고[^(]*암호화합니다\(2절 마목,\s*3절, 10절, 11절\)/);
    assert.match(changesText, /Android 앱도 오류를 Sentry 로 바로 보냅니다\. 앱 오류에 싣는 기기 정보와\s*싣지 않는 정보를 적었고, 보내지 못한 오류는 폰에 잠시 둡니다\(2절 사목,\s*6절, 10절\)/);
    assert.match(changesText, /구글 계정 선택 창\(Google Play 서비스\)[^.]*바로 요청합니다\. 순위표의 구글 프로필 사진도 앱이 구글 서버에서 직접\s*받습니다\(2절 나목, 5절, 6절, 7절\)/);
    assert.match(changesText, /이용약관도 같은 날부터 제4조[^(]*\(이용약관 부칙\)/);
  });

  // 내정보는 비밀번호가 없는 계정(has_password 가 false)에 비밀번호·이메일 바꾸기를 그리지 않는다.
  it("비밀번호·이메일은 비밀번호가 있는 계정만 바꾼다고 8절, 14절, 약관 6조가 같이 적는다", () => {
    assert.match(text(section(html.privacy, "rights")), /비밀번호가 있는 계정은 비밀번호와 이메일도 바꿀 수 있고[^]*비밀번호가 없는 계정에는 비밀번호와 이메일을 바꾸는 칸이 없고, 가입할 때 받은 구글 이메일을 그대로 씁니다\./);
    assert.match(lis[8], /^2026년 12월 16일에 더한 내용:[^]*8절[^]*이용약관 제6조[^]*운영자가 로그인을 끊는 경우를 3절과 4절에 더했습니다\./);
    const art6 = text(section(html.terms, "art6"));
    assert.match(art6, /비밀번호가 있는 회원은 계정이 도용되면 비밀번호를 바꾸시기 바랍니다\. 바꾸면 다른 기기의 로그인이 모두 끊깁니다\./);
    assert.match(art6, /비밀번호가 없는 회원은 계정이 도용되면 구글 계정의 비밀번호를 바꾸고 운영자에게 알려 주시기 바랍니다\. 운영자가 모든 기기의 로그인을 끊으며/);
  });

  // 개념은 v8 로 따로 내지 않고 v7 에 합쳤다(2026-12-18 사용자 결정). 12-16 줄과 같은 꼴이다.
  it("12-18 에 더한 개념 항목이 제 절을 가리키고, 그 절이 같은 말을 한다", () => {
    assert.match(lis[9], /^2026년 12월 18일에 더한 내용: Android 앱 2\.1\.0 이상에 "개념"/);
    assert.match(lis[9], /로그인한 회원의 주제별 마지막으로 본 카드와 다 본 때, 마지막으로 본 때를 저장합니다\(2절 라목\)\.[^(]*게스트가 본 위치는 저장하지 않습니다\./);
    assert.match(lis[9], /그날 나온 주제와 그 가운데 아직 마치지 않은 주제의 번호를 일일공부 진행 상태와 함께 저장합니다\(2절 라목\)\. 나온 주제의 번호는 모든 주제가 한 번씩 나올 때까지 같은 주제를 다시 내지 않는 데 씁니다\./);
    assert.match(lis[9], /소리를 껐는지는 폰의 앱 저장 공간에 두고 서비스 서버로 보내지 않으며, 로그아웃이나 계정 삭제 뒤에도 남습니다\(10절\)\./);
    assert.match(lis[9], /개념 주제를 본 위치도 함께 삭제됩니다\(4절\)\. 이 내용도 위 시행일부터 적용합니다\.$/);
    const items2 = text(section(html.privacy, "items"));
    assert.match(items2, /일일공부 진행 상태\(그날 나온 개념 주제와 남은 개념 주제\s*포함\)/);
    assert.match(items2, /개념 주제마다 마지막으로 본 카드, 다 본 때, 마지막으로 본 때\(Android 앱 2\.1\.0 이상\)/);
    assert.match(text(section(html.privacy, "destruction")), /Android 앱에서 개념 주제를 본 위치/);
    assert.match(text(section(html.privacy, "purpose")), /Android 앱의\s*개념\(개발 개념을 카드와 그림으로 배우는 기능\)에서 주제를 본 위치/);
  });

  // 비밀번호 재설정도 v8 없이 v7 에 합쳤다(2026-12-22 사용자 결정). 적용일은 더한 날이다(12-23 결정).
  it("12-23 에 더한 비밀번호 재설정 항목이 제 절을 가리키고, 그 절이 같은 말을 한다", () => {
    assert.match(lis[10], /^2026년 12월 23일에 더한 내용: 비밀번호를 잊은 회원이 메일로 받은 숫자 6자리로 비밀번호를 다시 정하는 기능이 생겨/);
    assert.match(lis[10], /구글로만 가입해 비밀번호가 없는 계정에는 숫자를 보내지 않습니다\./);
    assert.match(lis[10], /이 내용은 이 날부터 적용합니다\.$/);
    assert.match(text(section(html.privacy, "purpose")), /비밀번호 재설정 숫자\(구글로만 가입한 계정에는 구글로 로그인하라는 안내\)/);
    assert.match(text(section(html.privacy, "items")), /비밀번호 재설정 숫자의 대조용 해시값·쓸\s*수 있는 마감 시각·틀린 횟수/);
    assert.match(text(section(html.privacy, "retention")), /메일로 보낸 숫자는 10분 동안 쓸 수 있습니다\./);
    assert.match(text(section(html.privacy, "processors")), /비밀번호 재설정 메일 본문에는 재설정 숫자가 들어 있습니다\./);
    assert.match(text(section(html.privacy, "security")), /비밀번호 재설정/);
    // 탭 위치도 같은 날 이 항목에 합쳤다(2026-12-23 사용자 결정). 10절 쪽은 "줄이면 안 되는 사실" 에 있다.
    assert.match(lis[10], /넓은 화면의 탭 위치\(오른쪽·왼쪽\)를\s*고르면 폰의 앱 저장 공간에 두고 서비스 서버로 보내지 않으며, 로그아웃이나 계정 삭제\s*뒤에도 남습니다\(10절\)\./);
  });

  // 공부 알림도 v8 없이 v7 에 합쳤다(2026-12-28 사용자 결정). 적용일은 더한 날이다.
  it("12-29 에 더한 공부 알림 항목이 제 절을 가리키고, 그 절이 같은 말을 한다", () => {
    assert.match(lis[11], /^2026년 12월 29일에 더한 내용: Android 앱 2\.4\.0 이상에 공부 알림이 생겨/);
    assert.match(lis[11], /알림을 켜지 않으면 넘어가는 정보가\s*없습니다\./);
    assert.match(lis[11], /이 내용은 이 날부터 적용합니다\.$/);
    assert.match(text(section(html.privacy, "purpose")), /공부 알림 발송: Android 앱에서 공부 알림을 켠 회원에게/);
    const section2 = text(section(html.privacy, "items"));
    assert.match(section2, /앱이 묻는\s*권한은 마이크와 알림\(아목, Android 13 이상\) 둘입니다\./);
    assert.match(section2, /켤 때만 처리합니다\. 켜지 않으면 아래 정보는 생기지 않습니다\./);
    assert.match(section2, /이메일과\s*닉네임은 들어가지 않습니다\./);
    assert.match(section2, /22시에 한 번 더 보냅니다/);
    assert.match(text(section(html.privacy, "retention")), /알림을 끄면 바로 지웁니다\.[^]*매시 정각에 하는 정리 때 지우며/);
    assert.match(text(section(html.privacy, "transfer")), /켜기 전에는 넘어가지\s*않습니다\./);
    assert.match(text(section(html.privacy, "destruction")), /구글 사진 주소, 공부 알림 설정이 데이터베이스에서 함께\s*삭제됩니다/);
    assert.match(text(section(html.privacy, "processors")), /Android\s*앱 공부 알림 전달\(Firebase 클라우드 메시징\)/);
    assert.match(text(section(html.privacy, "transfer")), /Android 앱에서 공부 알림을 켜거나 끄거나 로그아웃할 때, 켜 둔 동안 앱을\s*켜거나 알림 주소가 바뀔 때/);
    // 끄거나 로그아웃하면 Google 에 알림 주소를 지우라고 요청한다. 7절의 "로그아웃할 때" 가 이것이다.
    assert.match(section2, /로그아웃하면 앱이 Google 에 알림 주소를 지우라고 요청하고 다시 만들지 않습니다\./);
    // 알림 주소를 만들 때 IP 주소도 Google 에 간다. 2절과 6절이 같이 적는다.
    assert.match(section2, /앱·기기 정보, 접속한 IP 주소가 Google 에 전달됩니다/);
    assert.match(text(section(html.privacy, "processors")), /앱·기기 정보, 접속한 IP 주소가\s*넘어갑니다\(2절 아목\)/);
    // 국외 이전을 거부하는 방법: 알림을 켜지 않거나 끈다.
    assert.match(text(section(html.privacy, "transfer")), /알림을 켜지 않거나 Android 앱의 내정보에서 끄면 됩니다\./);
    assert.match(text(section(html.privacy, "cookies")), /폰 백업과 기기 옮기기에서 뺍니다\. 앱 데이터를 지우면 지워집니다\./);
  });
});

describe("계정 삭제 안내", () => {
  it("지워지는 학습 기록에 개념 주제를 본 위치가 있다", () => {
    assert.match(text(html["delete-account"]), /오답 노트,\s*Android 앱의 개념 주제를 본 위치/);
  });

  it("지워지는 것과 남는 것에 공부 알림이 있다", () => {
    const page = text(html["delete-account"]);
    assert.match(page, /공부 알림 설정: Android 앱의 알림 주소와 받을 시각/);
    assert.match(page, /Android 앱이 공부 알림을 이미 물었는지 표시: 서버에는 없고 폰에만 남습니다\./);
    assert.match(page, /폰 백업에서 빼므로 앱을 다시 설치해도 되살아나지 않습니다\./);
    assert.match(page, /프로필 사진\s*주소, 공부 알림을 켰는지와 시각 등\)/);
    assert.match(page, /Google 이 공부 알림 전달을 위해 보관하는 정보: Google 의 정책을 따릅니다/);
  });

  // 처리방침 10절이 "계정을 삭제해도 남는다" 고 적는 것은 이 화면의 남는 것 목록에도 있어야 한다.
  it("남는 것 목록에 개념 소리 설정과 탭 위치가 있다", () => {
    assert.match(text(html["delete-account"]), /Android 앱에서 개념 그림의 소리를 껐는지와 넓은 화면의 탭 위치\(오른쪽·왼쪽\):\s*서버에는 없고 폰에만 남습니다\./);
  });
});

describe("처리방침 본문(14절 밖)의 날짜", V7_ONLY, () => {
  it("남는 날짜는 버전 줄, 3절 백업 시작일, 7절 v5 공고일 셋뿐이다", () => {
    const found = [...bodyText.matchAll(/(?:\d{4}년\s*)?\d{1,2}월\s*\d{1,2}일[^ ]*\s*\S+/g)].map((m) => m[0]);
    assert.deepEqual(found, [
      "2026년 12월 19일 DeVoca",
      "2026년 11월 21일부터 운영자가",
      "2026년 11월 21일 전에",
    ]);
  });

  it("버전 줄은 버전 v7 · 시행일 2026년 12월 19일 이다", () => {
    assert.match(privacyText, /버전 v7 · 시행일 2026년 12월 19일/);
    assert.equal(privacyText.match(/버전 v\d/g)?.length, 1);
  });

  it("3절 백업 시작일과 7절 공고일이 제 절에 있다", () => {
    assert.match(text(section(html.privacy, "retention")), /데이터베이스 백업: 2026년 11월 21일부터 운영자가 매일/);
    assert.match(text(section(html.privacy, "transfer")), /v5 를 공고한 2026년 11월 21일 전에 가입한 회원/);
  });

  it("지난 시작일·옛 버전 이름이 본문에 없다", () => {
    // v5 는 7절("v5 를 공고한 2026년 11월 21일 전에 가입한 회원")에 남아 있어 뺐다.
    for (const re of [/11월 19일/, /11월 22일/, /11월 13일/, /11월 20일/, /12월 2일/, /v[2346]\b/]) {
      assert.doesNotMatch(bodyText, re);
    }
  });

  it("약관에 남은 날짜는 버전 줄과 부칙의 시행일·공고일·더한 날뿐이다", () => {
    const found = [...text(html.terms).matchAll(/\d{4}년\s*\d{1,2}월\s*\d{1,2}일/g)].map((m) => m[0]);
    assert.deepEqual(found.sort(), ["2026년 12월 12일", "2026년 12월 16일", "2026년 12월 19일", "2026년 12월 19일", "2026년 12월 29일"]);
  });
});

// 6조는 판이 바뀌어도 남는 문장이라 V7_ONLY 밖에 둔다.
describe("약관 6조", () => {
  const art6 = section(html.terms, "art6");

  it("6조는 다섯 항이고, 1·4항 문장과 2·3항 앞머리가 제자리에 있다", () => {
    const lis = items(art6);
    assert.equal(lis.length, 5, lis.join("\n"));
    assert.equal(lis[0], "회원은 자신의 비밀번호와 로그인한 기기를 관리할 책임이 있습니다.");
    assert.match(lis[1], /^비밀번호가 있는 회원은 계정이 도용되면/);
    assert.match(lis[2], /^구글로만 가입해 비밀번호가 없는 회원은 계정이 도용되면/);
    assert.equal(lis[3], "운영자는 회원의 비밀번호를 알 수 없으며 묻지 않습니다.");
  });

  // 앱 2.3.0(재설정 화면)이 12-28 에 공개되어 고쳤다. 그 전에는 사실이 아니어서 미뤘다(12-23 사용자 결정).
  // 문의 주소는 앱을 쓰는 사람에게도 남긴다. 메일을 못 받거나 옛 앱인 사람도 있다.
  it("6조 5항은 앱의 재설정 화면을 안내하고, 누구에게나 문의 주소를 남긴다", () => {
    const fifth = items(art6)[4] ?? "";
    assert.match(
      fifth,
      /^비밀번호를 잊은 이메일 가입 회원은 Android 앱 2\.3\.0 이상의 로그인 화면에서 "비밀번호를 잊으셨나요\?" 를 눌러 메일로 받은 숫자 6자리로 비밀번호를 다시 정할 수 있습니다\. 다시 정하면 다른 기기의 로그인이 모두 끊깁니다\. \S+@\S+ ?로 문의할 수도 있습니다\.$/,
    );
  });

  // 글자만 보면 주소가 링크가 아니어도 통과한다. 마크업에서 mailto 링크인지를 본다.
  it("6조 5항의 문의 주소는 15조와 같은 mailto 링크 하나다", () => {
    const fifth = [...art6.matchAll(/<li[^>]*>([\s\S]*?)<\/li>/g)][4]?.[1] ?? "";
    const links = [...fifth.matchAll(/<a href="mailto:([^"]+)">([^<]+)<\/a>/g)];
    assert.equal(links.length, 1, fifth);
    const [, href, label] = links[0];
    assert.equal(href, label);
    assert.match(section(html.terms, "art15"), new RegExp(`<a href="mailto:${href.replace(/\./g, "\\.")}">`));
    // text() 는 태그를 빈칸으로 바꿔 "끊깁니다.<a>" 처럼 붙어도 통과한다. JSX 에서 링크 앞을
    // 줄바꿈하면 빈칸이 사라지므로 마크업에서 직접 본다.
    assert.match(fifth, /끊깁니다\. <a href="mailto:/, fifth);
    assert.match(fifth, /<\/a>로 문의할 수도 있습니다\.$/, fifth);
  });
});

describe("약관 부칙", V7_ONLY, () => {
  it("부칙은 시행일 문단으로 시작하고, 고친 날 문단은 날짜가 오르는 순서로 시행일 뒤에 붙으며 12-29 가 마지막이다", () => {
    const paras = [...section(html.terms, "addendum").matchAll(/<p[^>]*>([\s\S]*?)<\/p>/g)].map((m) => text(m[1]).trim());
    assert.equal(paras[0], "이 약관은 2026년 12월 19일부터 시행합니다.");
    const fixed = paras
      .map((p) => p.match(/^(\d{4})년 (\d{1,2})월 (\d{1,2})일에는 /))
      .filter((m): m is RegExpMatchArray => m !== null)
      .map(([, y, mo, d]) => `${y}-${mo.padStart(2, "0")}-${d.padStart(2, "0")}`);
    assert.deepEqual(fixed, ["2026-12-16", "2026-12-29"]);
    assert.match(paras.at(-1) ?? "", /^2026년 12월 29일에는 제6조 5항을 고쳤습니다\./);
    // 시행일 전에 고친 것은 "위 시행일부터", 시행일 뒤에 고친 것은 "이 날부터" 적용한다.
    assert.match(paras[2], /이 내용도 위 시행일부터 적용합니다\.$/);
    assert.match(paras[3], /이 내용은 이 날부터 적용합니다\.$/);
  });
});

describe("계정 삭제 안내의 날짜", () => {
  // 버전 줄을 띄우지 않는 문서라(showVersion={false}) 버전이 바뀌어도 늘 성립한다.
  it("날짜와 버전 표시가 하나도 없다", () => {
    assert.doesNotMatch(text(html["delete-account"]), /\d{1,2}월\s*\d{1,2}일|버전 v/);
  });
});

describe("처리방침 3·4절과 계정 삭제 안내 4절의 기간", () => {
  const retention = items(section(html.privacy, "retention"));
  const destruction = items(section(html.privacy, "destruction"));
  const kept = items(section(html["delete-account"], "kept"));

  const pick = (list: string[], re: RegExp): string => {
    const hit = list.filter((s) => re.test(s));
    assert.equal(hit.length, 1, `${re} 에 맞는 항목이 ${hit.length}개다:\n${list.join("\n")}`);
    return hit[0];
  };
  const durations = (s: string) => [...s.matchAll(/\d+\s*(?:일|시간|분)/g)].map((m) => m[0]).sort();

  // [항목, 삭제 안내에서 찾는 말, 처리방침 3·4절에서 찾는 말]
  const PAIRS: Array<[string, RegExp, string[], RegExp]> = [
    ["안내 메일", /Gmail 보낸편지함/, retention, /Gmail 보낸편지함/],
    ["호스팅 업체 접속 로그", /호스팅 업체.*접속 로그/, retention, /^호스팅 업체 접속 로그/],
    ["서버 오류 기록", /^서버 오류 기록/, retention, /^서버 오류 기록/],
    ["Sentry 오류 기록", /^오류 알림 서비스 Sentry/, retention, /^Sentry 로 보낸 오류 기록/],
    ["데이터베이스 백업", /^운영자가 매일 만드는 데이터베이스 백업/, retention, /^데이터베이스 백업/],
    ["브라우저에 남은 사진", /브라우저에 남은 사진/, destruction, /브라우저에는 사진이/],
  ];

  for (const [label, kRe, list, pRe] of PAIRS) {
    it(`${label}: 기간 숫자가 같다`, () => {
      const k = durations(pick(kept, kRe));
      const p = durations(pick(list, pRe));
      assert.ok(k.length > 0, `${label}: 삭제 안내에 기간이 없다`);
      for (const d of k) assert.ok(p.includes(d), `${label}: 삭제 안내의 ${d} 가 처리방침에 없다 (${p.join(", ")})`);
    });
  }

  it("백업 기간은 처리방침 3절·4절에서 모두 14일이다", () => {
    for (const s of [
      pick(retention, /^데이터베이스 백업/),
      pick(destruction, /백업에는 최대/),
      pick(destruction, /운영자가 만든 데이터베이스 백업/),
    ]) {
      // 백업을 말하는 문장 안의 일수는 모두 14일이다(같은 항목의 "사진 최대 7일" 은 백업이 아니다).
      const backup = s.split(/(?<=\.)\s/).filter((x) => x.includes("백업"));
      assert.ok(backup.length > 0, s);
      for (const x of backup) {
        const days = x.replace(/\d{4}년\s*\d{1,2}월\s*\d{1,2}일/g, "").match(/\d+일/g) ?? [];
        for (const d of days) assert.equal(d, "14일", x);
      }
    }
  });

  it("로그인 토큰·쿠키는 30일이다", () => {
    assert.match(pick(retention, /^로그인 토큰/), /발급 후 30일/);
    assert.match(pick(retention, /^로그인 쿠키/), /30일/);
  });

  // 문장을 줄이다 처리방침 3절에서 "최대 1시간" 이 빠진 적이 있다. 보관 기간이라 3절과
  // 계정 삭제 안내 4절에 같은 숫자로 남아야 한다(3절 위 주석: 여기를 고치면 그쪽도 고친다).
  it("요청 횟수 제한 기록: 삭제 안내의 최대 1시간이 처리방침 3절에도 있다", () => {
    const k = durations(pick(kept, /^요청을 너무 자주/));
    const p = durations(pick(retention, /^요청 횟수 제한 기록/));
    assert.deepEqual(k, ["1시간"]);
    for (const d of k) assert.ok(p.includes(d), `처리방침 3절에 없다: ${d}`);
  });
});

// ---------------------------------------------------------------------------
// 문장을 줄이다 빠졌다가 되살린 사실들. 다시 줄일 때 또 빠지기 쉬운 자리다.
// ---------------------------------------------------------------------------

describe("처리방침에서 줄이면 안 되는 사실", () => {
  it("앱이 소리를 껐는지 두는 것을 10절이 적고, 다섯 가지 목록에는 넣지 않는다", () => {
    const cookies = text(section(html.privacy, "cookies"));
    assert.match(cookies, /소리를 껐는지도 앱 저장\s*공간에 둡니다/);
    assert.match(cookies, /서비스 서버로 보내지 않습니다/);
    assert.match(cookies, /계정을 삭제해도 남고/);
    assert.match(cookies, /폰 백업과 기기 옮기기에 함께\s*들어가므로/);
    // 다섯 가지 목록에 끼우지 않는다. 그 다섯은 백업에서 빼지만 소리 설정은 빼지 않는다.
    const raw = section(html.privacy, "cookies");
    const five = raw.slice(raw.indexOf("다음 다섯 가지를 둡니다")).match(/<ul[^>]*>([\s\S]*?)<\/ul>/);
    assert.ok(five, "다섯 가지 목록이 없다");
    assert.equal(five[1].match(/<li/g)?.length, 5);
    assert.doesNotMatch(five[1], /소리/);
  });

  // 탭 위치(앱 #63)도 소리 설정과 같이 백업에 들어가므로 다섯 가지 목록 밖에 둔다.
  it("앱이 넓은 화면의 탭 위치를 두는 것을 10절이 적고, 다섯 가지 목록에는 넣지 않는다", () => {
    const cookies = text(section(html.privacy, "cookies"));
    assert.match(cookies, /내정보의 "탭 위치" 에서 오른쪽과 왼쪽 중 하나를 고르면 그것도 앱\s*저장 공간에 둡니다\. 고르지 않으면 오른쪽입니다\./);
    assert.match(cookies, /서비스 서버로는 보내지 않습니다\.\s*로그인하지 않아도 고를 수 있습니다\./);
    assert.match(cookies, /로그아웃하거나\s*계정을 삭제해도 남고, 폰 백업과 기기 옮기기에 함께 들어갑니다\./);
    const raw = section(html.privacy, "cookies");
    const five = raw.slice(raw.indexOf("다음 다섯 가지를 둡니다")).match(/<ul[^>]*>([\s\S]*?)<\/ul>/);
    assert.ok(five, "다섯 가지 목록이 없다");
    assert.doesNotMatch(five[1], /탭/);
  });

  it("운영자가 로그인을 끊는 경우를 3절, 4절, 계정 삭제 안내가 같이 적는다", () => {
    assert.match(text(section(html.privacy, "retention")), /계정 삭제 때와 운영자가 로그인을 끊은 때 삭제하고/);
    assert.match(text(section(html.privacy, "destruction")), /지우거나 고치거나 로그인을 끊은 경우 회원 번호와/);
    assert.match(text(section(html["delete-account"], "kept")), /지우거나 고치거나 로그인을 끊은 적이 있으면 회원 번호와/);
  });

  const items2 = items(section(html.privacy, "items"));
  const retention = items(section(html.privacy, "retention"));
  const pickOne = (list: string[], re: RegExp): string => {
    const hit = list.filter((s) => re.test(s));
    assert.equal(hit.length, 1, `${re} 에 맞는 항목이 ${hit.length}개다:\n${list.join("\n")}`);
    return hit[0];
  };

  it("3절 요청 횟수 제한 기록: 1분·1시간 단위, 관리자 화면 로그인, 서버 비밀값을 섞은 해시값, 최대 1시간", () => {
    const s = pickOne(retention, /^요청 횟수 제한 기록/);
    assert.match(s, /1분 또는 1시간 단위/);
    assert.match(s, /관리자 화면 로그인 시도/);
    assert.match(s, /접속한 IP 주소/);
    assert.match(s, /서버 비밀값을 섞은 해시값/);
    assert.match(s, /제한 시간\(최대 1시간\)/);
    assert.match(s, /회원 번호/);
  });

  it("3절 문제풀기 진행 기록: 유효 시간 10분, 복습은 최대 6시간 10분", () => {
    const s = pickOne(retention, /^문제풀기 진행 기록/);
    assert.match(s, /유효 시간\(10분, 복습은 최대 6시간 10분\)/);
  });

  it("2절 라목: IP 주소를 서버 비밀값을 섞은 해시값으로 바꿔 둔다", () => {
    const s = pickOne(items2, /시도 횟수를 세기 위해 접속한 IP 주소/);
    assert.match(s, /서버 비밀값을 섞은 해시값으로 바꿔/);
  });

  it("2절 사목: 서버 오류 기록과 오류 알림 메일 둘 다 요청 방식을 적는다", () => {
    const record = pickOne(items2, /^서버가 처리하지 못한 오류가 나면/);
    assert.match(record, /코드 위치, 요청 방식, 요청 주소, 오류 메시지/);
    const mail = pickOne(items2, /^운영자에게 가는 오류 알림 메일/);
    assert.match(mail, /코드 위치, 요청 방식,/);
    assert.match(mail, /오류 메시지는 넣지 않습니다/);
  });

  it("해시값을 '되돌릴 수 없다'·'알아볼 수 없다' 로 과장하지 않는다(세 문서 모두)", () => {
    // 서버 비밀값을 섞은 해시값은 비밀값을 가진 쪽이 대조할 수 있다. IP 주소처럼 경우의 수가
    // 적은 값은 더 그렇다. 약관 제10조의 "삭제되며 되돌릴 수 없습니다" 는 해시 얘기가 아니다.
    for (const name of ["privacy", "terms", "delete-account"] as const) {
      for (const sentence of text(html[name]).split(/(?<=[.)])\s/)) {
        if (!sentence.includes("해시")) continue;
        assert.doesNotMatch(sentence, /되돌릴 수 없|되돌리기 어려|알아볼 수 없|복원할 수 없/, `${name}: ${sentence}`);
      }
    }
  });
});

describe("이름을 가리키던 화면 문구", () => {
  it("내정보 안내가 닉네임으로 말한다", () => {
    assert.match(
      text(html["내정보 화면"]),
      /순위표에 뜰 닉네임입니다\. 12자까지 쓸 수 있고, 남이 쓰는 닉네임은 쓸 수 없습니다\./,
    );
  });

  it("구글 가입 안내: 구글 이름이 보이고 내정보에서 닉네임이나 아바타를 바꾼다", () => {
    const t = text(html["구글 이름 안내"]).trim();
    assert.match(t, /구글 이름과 사진이 보입니다/);
    assert.match(t, /내정보에서 닉네임이나 아바타를 바꿀 수 있습니다/);
  });
});
