/**
 * 처리방침 v7 에 2026-12-29 로 합친 Android 앱 공부 알림(FCM)을 렌더해서, 본문과 14절이 서로
 * 맞는 곳을 가리키는지와 문서의 틀이 깨지지 않았는지 본다.
 *
 * 실행: cd frontend && npx tsx --test --experimental-test-module-mocks src/app/privacy/push-reminder-wording-dynamic.test.mts
 *
 * 계약:
 *   - 처리방침은 1~14절이 차례로 하나씩 있고, 2절의 목은 가~아 여덟이 차례로 있다.
 *   - 1절 목적은 일곱이고, 아래 근거 문단이 1~7번을 모두 한 번 이상 말하며 각 번호가 맞는 목적이다.
 *   - 14절의 "N월 N일에 더한 내용" 항목은 날짜 없는 항목 뒤에 날짜 순으로 있다. 시행일 전에 더한
 *     것은 "위 시행일부터", 시행일부터 더한 것은 "이 날부터" 적용한다(v7 일 때만).
 *   - 12-29 공부 알림 항목이 괄호로 가리키는 절·목("2절 바목·아목" 은 둘로 푼다)은 모두 있고
 *     그 안에 "알림" 이 있다. 거꾸로, 본문에서 "공부 알림" 을 말하는 절은 모두 그 항목이 가리킨다.
 *   - 본문의 "(2절 아목)", 바목의 "(아목, ...)", 7절의 "(14절)" 이 실제 그 내용이 있는 곳을 가리킨다.
 *   - 알림을 말하는 세 곳(2절 아목, 10절, 14절)의 앱 버전이 같고, 22시와 6~23시가 서버 값과 같다.
 *   - 10절의 "다섯 가지" 목록은 다섯 그대로이고 알림 표시는 그 밖에 따로 적으며 백업에서 뺀다고 한다.
 *   - 계정 삭제 안내 3절과 처리방침 4절이 공부 알림 설정을 함께 지운다고 적는다.
 *   - 렌더한 글에 JSX 줄바꿈 때문에 붙거나 떨어진 자리(" .", "( ", 두 칸 띄움)가 없다.
 *
 * 검사 함수(refsOf, unreferenced)는 일부러 틀린 입력을 넣어 실패를 내는지도 같이 본다.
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

const { default: PrivacyPage } = await import("./page");
const { default: DeleteAccountPage } = await import("../delete-account/page");
const { DOC_VERSION, PRIVACY_CHANGE } = await import("../../components/LegalDoc");

const V7_ONLY = { skip: DOC_VERSION !== "v7" };

const privacy = renderToStaticMarkup(createElement(PrivacyPage));
const deleteAccount = renderToStaticMarkup(createElement(DeleteAccountPage));

/** 화면에 보이는 글자. 태그는 지우고 공백은 하나로 접는다. */
function text(html: string): string {
  return html
    .replace(/<[^>]+>/g, "")
    .replace(/&quot;/g, '"')
    .replace(/&#x27;/g, "'")
    .replace(/&amp;/g, "&")
    .replace(/\s+/g, " ")
    .trim();
}

/** 처리방침 절을 번호("3")로. h2 가 "3. ..." 꼴이다. 같은 번호가 둘이면 테스트가 잡도록 목록으로 둔다. */
function numbered(html: string): Array<[string, string]> {
  return [...html.matchAll(/<section[^>]*>([\s\S]*?)<\/section>/g)].map((m) => {
    const title = text(m[1].match(/<h2[^>]*>([\s\S]*?)<\/h2>/)?.[1] ?? "");
    return [title.match(/^(\d+)\./)?.[1] ?? title, m[1]];
  });
}

const P = new Map(numbered(privacy));

/** 절 안의 "가. ..." 목. 다음 h3 나 절 끝까지. */
function mok(sectionHtml: string, letter: string): string | undefined {
  return sectionHtml
    .split(/(?=<h3)/)
    .find((p) => text(p.match(/<h3[^>]*>([\s\S]*?)<\/h3>/)?.[1] ?? "").startsWith(`${letter}.`));
}

function items(html: string): string[] {
  return [...html.matchAll(/<li[^>]*>([\s\S]*?)<\/li>/g)].map((m) => text(m[1]));
}

/** 괄호 안의 절·목. "2절 마목, 3절" 은 둘, "2절 바목·아목" 은 "2절 바목"·"2절 아목" 둘로 푼다. */
function refsOf(item: string): string[] {
  const out: string[] = [];
  for (const paren of item.matchAll(/\(([^()]*)\)/g)) {
    for (const r of paren[1].matchAll(/(\d+)절((?:\s*[가-힣]목)(?:·[가-힣]목)*)?/g)) {
      const letters = [...(r[2] ?? "").matchAll(/([가-힣])목/g)].map((m) => m[1]);
      if (letters.length === 0) out.push(`${r[1]}절`);
      for (const letter of letters) out.push(`${r[1]}절 ${letter}목`);
    }
  }
  return out;
}

function target(ref: string): string | undefined {
  const m = ref.match(/^(\d+)절(?: ([가-힣])목)?$/);
  if (!m) return undefined;
  const sec = P.get(m[1]);
  return sec && m[2] ? mok(sec, m[2]) : sec;
}

/** 본문(14절 밖)에서 "공부 알림" 을 말하는데 item 이 가리키지 않는 절 번호. 비어 있어야 한다. */
function unreferenced(item: string): string[] {
  const pointed = new Set(refsOf(item).map((r) => r.match(/^\d+/)![0]));
  return [...P.entries()]
    .filter(([n, html]) => n !== "14" && text(html).includes("공부 알림") && !pointed.has(n))
    .map(([n]) => n);
}

const changeItems = items(P.get("14") ?? "");
const DATED = /^(\d{4})년 (\d{1,2})월 (\d{1,2})일에 더한 내용:/;
const pushItem = changeItems.find((i) => i.includes("공부 알림")) ?? "";

function isoOf(item: string): string {
  const m = item.match(DATED)!;
  return `${m[1]}-${m[2].padStart(2, "0")}-${m[3].padStart(2, "0")}`;
}

// ---------------------------------------------------------------------------

describe("검사 함수가 틀린 입력을 잡는다", () => {
  it("refsOf 가 가운뎃점으로 이은 목을 둘로 풀고, 쉼표로 이은 절을 따로 센다", () => {
    assert.deepEqual(refsOf("가짜(2절 바목·아목)"), ["2절 바목", "2절 아목"]);
    assert.deepEqual(refsOf("가짜(2절 마목, 3절, 10절)"), ["2절 마목", "3절", "10절"]);
    assert.deepEqual(refsOf("괄호 없는 2절 아목"), []);
  });

  it("없는 목은 target 이 비어 있다", () => {
    assert.equal(target("2절 자목"), undefined);
    assert.equal(target("15절"), undefined);
  });

  it("공부 알림 항목에서 한 절을 빼면 unreferenced 가 그 절을 잡는다", V7_ONLY, () => {
    assert.ok(pushItem, "14절에 공부 알림 항목이 없다");
    assert.deepEqual(unreferenced(pushItem.replace("(8절)", "")), ["8"]);
  });
});

describe("처리방침의 틀", () => {
  it("절은 1~14 가 차례로 하나씩 있다", () => {
    assert.deepEqual(
      numbered(privacy).map(([n]) => n),
      Array.from({ length: 14 }, (_, i) => String(i + 1)),
    );
  });

  it("2절의 목은 가~아 여덟이 차례로 있다", () => {
    const heads = [...P.get("2")!.matchAll(/<h3[^>]*>([\s\S]*?)<\/h3>/g)].map((m) => text(m[1])[0]);
    assert.deepEqual(heads, ["가", "나", "다", "라", "마", "바", "사", "아"]);
    assert.equal(text(mok(P.get("2")!, "아")!.match(/<h3[^>]*>([\s\S]*?)<\/h3>/)![1]), "아. Android 앱의 공부 알림 (선택)");
  });

  it("1절 목적 일곱이 근거 문단에 모두 나오고, 번호가 맞는 목적을 가리킨다", () => {
    const purpose = P.get("1")!;
    const goals = items(purpose.match(/<ol[^>]*>([\s\S]*?)<\/ol>/)![1]);
    assert.equal(goals.length, 7, goals.join("\n"));
    const basis = text(purpose.slice(purpose.indexOf("</ol>")));
    const said = new Set([...basis.matchAll(/((?:\d·)*\d)번/g)].flatMap((m) => m[1].split("·")));
    assert.deepEqual([...said].sort(), ["1", "2", "3", "4", "5", "6", "7"]);
    // 근거 문단이 묶은 번호가 실제 그 목적이다.
    assert.match(basis, /^1·2·4번과 7번\(회원이 알림을 켰을 때만\)은 회원과 맺은 이용계약을 이행하는 데 필요한 처리입니다/);
    assert.match(basis, /5·6번은 서비스를 안전하게/);
    assert.match(goals[0], /^회원 가입/);
    assert.match(goals[1], /^학습 기능 제공/);
    assert.match(goals[2], /^순위표 운영/);
    assert.match(goals[3], /^안내 메일 발송/);
    assert.match(goals[4], /^부정 이용 방지/);
    assert.match(goals[5], /^서비스 오류 해결/);
    assert.match(goals[6], /^공부 알림 발송: .*\(2절 아목\)\.$/);
  });
});

describe("14절 더한 내용의 순서와 날짜", V7_ONLY, () => {
  it("날짜 붙은 항목은 날짜 없는 항목 뒤에 몰려 있고 날짜가 늘어나며, 마지막은 12월 29일이다", () => {
    const first = changeItems.findIndex((i) => DATED.test(i));
    assert.ok(first > 2, changeItems.join("\n"));
    const dated = changeItems.slice(first);
    for (const item of dated) assert.match(item, DATED, `날짜 없는 항목이 날짜 항목 사이에 끼었다: ${item}`);
    const days = dated.map(isoOf);
    assert.deepEqual(days, [...days].sort(), days.join(", "));
    assert.equal(new Set(days).size, days.length, `같은 날짜가 둘이다: ${days.join(", ")}`);
    assert.equal(days.at(-1), "2026-12-29");
    assert.ok(dated.at(-1)!.includes("공부 알림"));
  });

  it("시행일 전에 더한 것은 위 시행일부터, 시행일부터 더한 것은 이 날부터 적용한다", () => {
    for (const item of changeItems.filter((i) => DATED.test(i))) {
      const before = isoOf(item) < PRIVACY_CHANGE.effective;
      assert.match(
        item,
        before ? /이 내용도 위 시행일부터 적용합니다\.$/ : /이 내용은 이 날부터 적용합니다\.$/,
        item,
      );
    }
  });
});

describe("12-29 공부 알림 항목이 가리키는 곳", V7_ONLY, () => {
  it("가리키는 곳은 1·3·4·6·7·8·10절과 2절 바목·아목이다", () => {
    assert.deepEqual(
      [...new Set(refsOf(pushItem))].sort(),
      ["10절", "1절", "2절 바목", "2절 아목", "3절", "4절", "6절", "7절", "8절"],
    );
  });

  it("가리킨 절·목이 모두 있고 그 안에 알림 이야기가 있다", () => {
    const bad = refsOf(pushItem).filter((r) => !text(target(r) ?? "").includes("알림"));
    assert.deepEqual(bad, []);
  });

  it("본문에서 공부 알림을 말하는 절은 모두 이 항목이 가리킨다", () => {
    assert.deepEqual(unreferenced(pushItem), []);
  });

  it("가리킨 절마다 항목이 말한 내용이 있다", () => {
    assert.match(text(P.get("1")!), /연속 기록이 끊길 참이거나 복습할 것이 쌓였으면\s*22시에 한 번 더 알립니다/);
    assert.match(text(target("2절 아목")!), /저장하는 항목: 그 폰의 알림 주소/);
    assert.match(text(target("2절 바목")!), /앱이 묻는 권한은 마이크와 알림\(아목, Android 13 이상\) 둘입니다\./);
    assert.match(text(P.get("3")!), /공부 알림 설정\(2절 아목\): 알림을 끄면 바로 지웁니다\./);
    assert.match(text(P.get("4")!), /구글 사진 주소, 공부 알림 설정이 데이터베이스에서 함께 삭제됩니다\./);
    assert.match(text(P.get("6")!), /Android 앱 공부 알림 전달\(Firebase 클라우드 메시징\)/);
    assert.match(text(P.get("7")!), /Android 앱에서 공부 알림을 켜거나 끄거나 로그아웃할 때, 켜 둔 동안 앱을 켜거나 알림 주소가 바뀔 때, 알림을 보낼 때 네트워크로 전송/);
    // 7절은 켜기 전에는 넘어가지 않는다고만 하고, 기능 전 가입자 이야기는 하지 않는다.
    assert.doesNotMatch(text(P.get("7")!), /이 기능이 생기기 전에 가입한 회원/);
    assert.match(text(P.get("8")!), /Android 앱의 내정보에서는 공부 알림을 받을 시각을 바꿀 수 있습니다\./);
    assert.match(text(P.get("8")!), /처리 정지: 공부 알림은 Android 앱의 내정보에서 끄면 바로 멈추고 저장한 설정도 지웁니다\(3절\)\./);
    assert.match(text(P.get("10")!), /이 폰에서 알림을 켰는지와 고른 시각은 앱을 켤 때 바뀐 알림 주소를 서버에 다시 적기 위해 둡니다\./);
  });

  it("본문의 (2절 아목)·(아목 ...)·(14절) 이 맞는 곳을 가리킨다", () => {
    for (const n of ["1", "3", "6"]) assert.ok(text(P.get(n)!).includes("(2절 아목)"), `${n}절`);
    // 바목의 "(아목, ...)" 은 같은 2절의 아목이다. 아목이 알림 권한을 말해야 한다.
    assert.match(text(target("2절 아목")!), /Android 13 이상에서는 알림을 켤 때 알림 권한을 묻습니다/);
    // 3절의 "(10절)" 은 앱이 다시 켜는 경우를 10절이 설명한다는 뜻이다.
    assert.match(text(P.get("3")!), /앱이 고른 시각으로 다시 켭니다\(10절\)/);
    assert.match(text(P.get("10")!), /다음에 앱을 켜거나 내정보를 열 때 고른 시각으로 다시 켭니다\./);
    assert.ok(refsOf(pushItem).includes("7절"));
  });
});

describe("알림의 앱 버전과 시각이 문서 안에서 맞다", () => {
  // 서버의 고를 수 있는 시각(backend/apps/push/models.py FIRST_HOUR·LAST_HOUR)과 22시 알림
  // (reminders.EVENING_HOUR, 고른 시각이 22 미만일 때만)을 문서에 옮긴 값이다. 서버를 바꾸면 여기도 바꾼다.
  const a = text(target("2절 아목")!);

  it("2절 아목·10절·14절의 앱 버전이 같다", () => {
    const tenth = text(P.get("10")!);
    const pushPara = tenth.slice(tenth.indexOf("공부 알림") - 40);
    const versions = [a, pushPara, ...(DOC_VERSION === "v7" ? [pushItem] : [])].map(
      (s) => s.match(/Android 앱 (\d+\.\d+\.\d+) 이상/)?.[1],
    );
    assert.deepEqual(versions, versions.map(() => "2.4.0"));
  });

  it("고를 수 있는 시각은 6~23시이고, 22시 알림은 고른 시각이 22시 이후면 없다", () => {
    assert.match(a, /받을 시각\(6~23시 중 고른 값\)/);
    // 서버 backend/apps/push/reminders.py 의 note_for·evening_for 와 같은 규칙이다.
    assert.match(
      a,
      /22시에 한 번 더\s*보냅니다\(고른 시각이 22시 이후, 곧 22시나 23시면 22시 알림은 따로 없고, 고른\s*시각에 22시 알림을 먼저 고르고 없으면 일일공부 알림을 보냅니다\)/,
    );
    assert.match(a, /고른 시각에는 그날 일일공부를 아직 끝내지 않았으면\s*하나를 보냅니다\./);
    assert.match(a, /일일공부를 끝냈는데 복습할 단어·문장이 20개 이상이면/);
    assert.match(a, /연속\s*기록이 이틀 이상 이어지는 중인데/);
    assert.match(a, /이메일과 닉네임은 들어가지 않습니다\./);
  });
});

describe("10절 앱 저장 공간의 알림 표시", () => {
  const raw = P.get("10")!;

  it("다섯 가지 목록은 다섯 그대로이고 알림은 거기 없다", () => {
    const five = raw.slice(raw.indexOf("다음 다섯 가지를 둡니다")).match(/<ul[^>]*>([\s\S]*?)<\/ul>/)![1];
    const list = items(five);
    assert.equal(list.length, 5, list.join("\n"));
    for (const li of list) assert.doesNotMatch(li, /알림/);
  });

  it("알림 문단은 서버로 보내는 것을 둘로 한정하고, 백업에서 뺀다고 한다", () => {
    const para = text(raw.match(/<p>((?:(?!<\/p>)[\s\S])*공부 알림[\s\S]*?)<\/p>/)![1]);
    assert.match(para, /서비스 서버로는 알림 주소와 받을 시각만 보냅니다\./);
    assert.match(para, /폰 백업과 기기 옮기기에서 뺍니다\./);
    assert.doesNotMatch(para, /함께 들어가/);
    assert.match(para, /물었는지 표시는\s*로그아웃이나 계정 삭제 뒤에도 남아/);
    assert.match(para, /이 폰에서 비밀번호를 바꿔 로그인이 새로 됐거나 알림 주소가 바뀐 경우/);
    // 알림 주소는 앱 저장 공간에 있어야 백업에서 뺄 수 있다. Play 서비스 쪽이라고 하면 뒤 문장과 어긋난다.
    assert.match(para, /알림 주소는 FCM 이 앱 저장 공간에 따로 둡니다\./);
    // 앱은 켠 회원 번호도 둔다(앱 저장소 PushSetting 의 KEY_USER). 두는 것과 지우는 때를 함께 적는다.
    assert.match(para, /켠 회원의 번호도 함께\s*두어, 같은 폰에서 다른 계정으로 로그인하면 앞 사람의 알림을 켜지 않고 그 표시를 지웁니다\./);
    assert.match(para, /켰는지, 켠 회원의 번호, 고른 시각은 알림을 끄거나/);
    assert.doesNotMatch(para, /Play 서비스가 폰에/);
    assert.match(para, /로그인이 끝난 것을 앱이 알게 되면 알림 주소와 함께 지웁니다\./);
  });
});

describe("계정 삭제 안내와 처리방침 4절", () => {
  it("계정 삭제 안내 3절이 공부 알림 설정을 지워지는 것으로 적는다", () => {
    const deleted = items(deleteAccount.match(/<section[^>]*id="deleted"[^>]*>([\s\S]*?)<\/section>/)![1]);
    assert.equal(deleted.length, 3, deleted.join("\n"));
    assert.equal(deleted[2], "공부 알림 설정: Android 앱의 알림 주소와 받을 시각");
    // 처리방침 4절 2번이 같은 것을 함께 지운다고 적는다.
    assert.match(items(P.get("4")!)[1], /공부 알림 설정이 데이터베이스에서 함께 삭제됩니다/);
  });
});

describe("렌더한 글의 띄어쓰기", () => {
  for (const [name, html] of [
    ["처리방침", privacy],
    ["계정 삭제 안내", deleteAccount],
  ] as const) {
    it(`${name}: 문장부호 앞뒤가 떨어지거나 두 칸 띄운 자리가 없다`, () => {
      // 공백을 접지 않은 글. JSX 의 줄바꿈은 공백 하나가 되므로 두 칸은 {" "} 를 겹친 흔적이다.
      const raw = html.replace(/<[^>]+>/g, "");
      const bad = [...raw.matchAll(/.{0,12}(?: {2,}| [.,)]|\( ).{0,12}/g)].map((m) => m[0]);
      assert.deepEqual(bad, []);
    });
  }
});
