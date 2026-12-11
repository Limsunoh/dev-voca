/**
 * 처리방침·약관 v7 을 렌더해서, 14절이 하는 말이 가리키는 곳에 실제로 있는지 본다.
 *
 * 실행: cd frontend && npx tsx --test --experimental-test-module-mocks --test-reporter=spec src/app/privacy/privacy-v7-crossref-dynamic.test.mts
 *
 * 계약:
 *   - 14절의 바뀐 내용 항목이 괄호로 가리키는 절·목(예: "2절 바목", "11절")에는 모두
 *     "Android" 가 있다. 항목마다 핵심 말(음성이 폰 밖으로 안 나감, Keystore 등)이 그
 *     자리에 있다. "이용약관 부칙" 을 가리키면 약관 부칙에 그 개정 이유가 있다.
 *   - 화면에 보이는 글에 두 번 바뀐 엔티티(&amp;quot; 처럼 "&quot;" 가 글자로 보이는 것)나
 *     undefined·NaN·[object Object] 가 없다.
 *   - (v7 일 때만) 옛 v6 문장(12월 2일 시행, 11월 25일 공고, 11월 28일, 옛 약관 시행일
 *     11월 9일)이 두 문서에 남지 않는다. 약관 제4조에는 "브라우저나 폰" 이 부칙이 말한
 *     대로 두 곳 있고 옛 "브라우저 음성 인식" 문장이 없다.
 *
 * 검사 함수(missingRefs, brokenEntities)는 일부러 틀린 입력을 넣어 실패를 내는지도
 * 같이 본다. 통과만 하는 검사는 지키는지 알 수 없다.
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

const { DOC_VERSION } = await import("../../components/LegalDoc");
const { default: PrivacyPage } = await import("./page");
const { default: TermsPage } = await import("../terms/page");
const { default: DeleteAccountPage } = await import("../delete-account/page");

const IS_V7 = DOC_VERSION === "v7";

const privacy = renderToStaticMarkup(createElement(PrivacyPage));
const terms = renderToStaticMarkup(createElement(TermsPage));
const deleteAccount = renderToStaticMarkup(createElement(DeleteAccountPage));

/** 태그를 지운 글. 엔티티는 그대로 둔다(브라우저가 한 번 푸는 것과 같은 단계). */
function text(html: string): string {
  return html.replace(/<[^>]+>/g, "");
}

/** 브라우저처럼 엔티티를 한 번만 푼다. */
function decodeOnce(s: string): string {
  return s
    .replace(/&quot;/g, '"')
    .replace(/&#x27;/g, "'")
    .replace(/&lt;/g, "<")
    .replace(/&gt;/g, ">")
    .replace(/&amp;/g, "&");
}

/** 화면에 글자로 보일 엔티티 조각. 비어 있어야 한다. */
function brokenEntities(html: string): string[] {
  const shown = decodeOnce(text(html));
  return [...shown.matchAll(/&(?:[a-z]+|#\d+|#x[0-9a-f]+);/gi)].map((m) => m[0]);
}

/** 절 번호(처리방침 "3. ..." 의 3)나 약관 조 이름("제4조", "부칙")으로 section 안쪽을 꺼낸다. */
function sections(html: string): Map<string, string> {
  const out = new Map<string, string>();
  for (const m of html.matchAll(/<section[^>]*>([\s\S]*?)<\/section>/g)) {
    const title = text(m[1].match(/<h2[^>]*>([\s\S]*?)<\/h2>/)?.[1] ?? "");
    const key = title.match(/^(\d+)\./)?.[1] ?? title.match(/^(제\d+조|부칙)/)?.[1];
    if (key) out.set(key, m[1]);
  }
  return out;
}

/** 절 안의 "가. ..." 목. 다음 h3 나 절 끝까지. */
function mok(sectionHtml: string, letter: string): string | undefined {
  const parts = sectionHtml.split(/(?=<h3)/);
  return parts.find((p) => text(p.match(/<h3[^>]*>([\s\S]*?)<\/h3>/)?.[1] ?? "").startsWith(`${letter}.`));
}

const P = sections(privacy);
const T = sections(terms);

/** 14절 항목 하나가 괄호로 가리키는 곳들. "2절 마목, 3절, 10절, 11절" 을 넷으로 푼다. */
function refsOf(item: string): string[] {
  const refs: string[] = [];
  for (const paren of item.matchAll(/\(([^()]*)\)/g)) {
    for (const r of paren[1].matchAll(/(\d+)절(?:\s*([가-힣])목)?|이용약관 부칙/g)) {
      refs.push(r[0]);
    }
  }
  return refs;
}

/** 가리킨 곳의 HTML. 없으면 undefined. */
function target(ref: string): string | undefined {
  if (ref === "이용약관 부칙") return T.get("부칙");
  const m = ref.match(/^(\d+)절(?:\s*([가-힣])목)?$/);
  if (!m) return undefined;
  const sec = P.get(m[1]);
  if (!sec || !m[2]) return sec;
  return mok(sec, m[2]);
}

/**
 * 14절 항목들 중 가리키는 곳이 없거나 그곳에 Android(약관 부칙이면 "폰")가 없는 것.
 * 비어 있어야 한다.
 */
function missingRefs(items: string[]): string[] {
  const bad: string[] = [];
  for (const item of items) {
    for (const ref of refsOf(item)) {
      const html = target(ref);
      const needle = ref === "이용약관 부칙" ? "폰" : "Android";
      if (!html) bad.push(`${ref}: 그런 곳이 없다`);
      else if (!text(html).includes(needle)) bad.push(`${ref}: "${needle}" 이 없다`);
    }
  }
  return bad;
}

const changes = P.get("14") ?? "";
const changeItems = [...changes.matchAll(/<li[^>]*>([\s\S]*?)<\/li>/g)].map((m) => text(m[1]));
const bulletsWithRefs = changeItems.filter((item) => refsOf(item).length > 0);

describe("검사 함수가 틀린 입력을 잡는다", () => {
  it("절·목 나누기가 처리방침 14개 절과 2절의 가~사목을 찾는다", () => {
    for (let n = 1; n <= 14; n += 1) assert.ok(P.has(String(n)), `${n}절이 없다`);
    for (const letter of ["가", "나", "다", "라", "마", "바", "사"]) {
      assert.ok(mok(P.get("2")!, letter), `2절 ${letter}목이 없다`);
    }
    assert.ok(T.has("제4조") && T.has("부칙"));
  });

  it("Android 가 없는 목을 가리키면 잡는다", () => {
    // 2절 다목(입력하는 항목)과 9절(아동)은 Android 를 말하지 않는다.
    assert.ok(!text(mok(P.get("2")!, "다")!).includes("Android"));
    assert.deepEqual(missingRefs(["가짜 항목(2절 다목)"]), ['2절 다목: "Android" 이 없다']);
    assert.deepEqual(missingRefs(["가짜 항목(9절)"]), ['9절: "Android" 이 없다']);
  });

  it("없는 절·목을 가리키면 잡는다", () => {
    assert.deepEqual(missingRefs(["가짜 항목(15절)"]), ["15절: 그런 곳이 없다"]);
    assert.deepEqual(missingRefs(["가짜 항목(2절 차목)"]), ["2절 차목: 그런 곳이 없다"]);
  });

  it("두 번 바뀐 엔티티를 잡는다", () => {
    const doubled = renderToStaticMarkup(createElement("p", null, "&quot;폰&quot; 을 더합니다"));
    assert.deepEqual(brokenEntities(doubled), ["&quot;", "&quot;"]);
    // JSX 의 &quot; 는 한 번만 바뀌어 화면에 " 로 보인다.
    const once = renderToStaticMarkup(createElement("p", null, '"폰" 을 더합니다'));
    assert.deepEqual(brokenEntities(once), []);
  });
});

describe("14절이 가리키는 곳", () => {
  it("괄호로 절을 가리키는 항목이 있다", () => {
    assert.ok(bulletsWithRefs.length > 0, changeItems.join("\n"));
  });

  it("가리키는 절·목에 모두 Android(약관 부칙이면 폰)가 있다", () => {
    assert.deepEqual(missingRefs(bulletsWithRefs), []);
  });

  it("음성 인식 항목: 2절 바목이 폰 밖으로 안 나가는 경우와 마이크 선택 권한을 적는다", { skip: !IS_V7 }, () => {
    const item = changeItems.find((i) => i.includes("음성 인식"));
    assert.ok(item && refsOf(item).includes("2절 바목"), item);
    const ba = text(mok(P.get("2")!, "바")!);
    assert.ok(ba.includes("음성은 폰 밖으로 나가지 않습니다"), ba);
    assert.ok(ba.includes("선택 권한"), ba);
  });

  it("앱 저장 공간 항목: 가리킨 네 곳이 각자 그 말을 한다", { skip: !IS_V7 }, () => {
    const item = changeItems.find((i) => i.includes("앱 저장 공간"));
    assert.ok(item, changeItems.join("\n"));
    assert.deepEqual(refsOf(item), ["2절 마목", "3절", "10절", "11절"]);
    assert.ok(text(mok(P.get("2")!, "마")!).includes("Android 앱에서는 폰의 앱 저장 공간에"));
    assert.ok(text(P.get("3")!).includes("Android 앱이 폰에 두는 로그인 정보"));
    assert.ok(text(P.get("10")!).includes("Android 앱은 쿠키 대신 폰의 앱 저장 공간에"));
    assert.ok(text(P.get("11")!).includes("Keystore"));
    // 10절은 3절·11절을 다시 가리킨다. 그쪽이 이 말을 받아야 한다.
    assert.ok(text(P.get("11")!).includes("앱 저장 공간"));
  });

  it("오류 알림 항목: 2절 사목이 싣는 것과 안 싣는 것을, 6절이 Android 앱이 바로 보낸다고 적는다", { skip: !IS_V7 }, () => {
    const item = changeItems.find((i) => i.includes("Sentry"));
    assert.ok(item && refsOf(item).includes("2절 사목") && refsOf(item).includes("6절"), item);
    const sa = text(mok(P.get("2")!, "사")!);
    assert.ok(sa.includes("기기 제조사·모델"), sa);
    assert.ok(sa.includes("보내지 않습니다"), sa);
    assert.ok(text(P.get("6")!).includes("Android 앱이 Sentry 로 바로"));
  });

  it("약관 항목: 약관 부칙이 공고일과 바꾼 이유를 적는다", { skip: !IS_V7 }, () => {
    const item = changeItems.find((i) => i.includes("이용약관"));
    assert.ok(item && refsOf(item).includes("이용약관 부칙"), item);
    const add = decodeOnce(text(T.get("부칙")!));
    assert.ok(add.includes("2026년 12월 12일 공고"), add);
    assert.ok(add.includes('"폰"'), add);
  });
});

describe("화면에 보이는 글", () => {
  for (const [name, html] of [
    ["처리방침", privacy],
    ["약관", terms],
    ["계정 삭제 안내", deleteAccount],
  ] as const) {
    it(`${name}: 두 번 바뀐 엔티티가 없다`, () => {
      assert.deepEqual(brokenEntities(html), []);
    });

    it(`${name}: undefined·NaN·[object Object] 가 없다`, () => {
      assert.doesNotMatch(text(html), /undefined|NaN|\[object Object\]/);
    });
  }

  it("계정 삭제 안내에는 버전 줄이 없다", () => {
    assert.doesNotMatch(deleteAccount, /버전 v\d/);
  });
});

describe("v7 에서 옛 v6 문장이 남지 않는다", { skip: !IS_V7 }, () => {
  const both = { 처리방침: decodeOnce(text(privacy)), 약관: decodeOnce(text(terms)) };

  for (const [name, body] of Object.entries(both)) {
    it(`${name}: v6 공고·시행일과 옛 약관 시행일이 없다`, () => {
      for (const old of ["12월 2일", "11월 25일", "11월 28일", "11월 9일", "2026-12-02", "v6", "이전 버전"]) {
        assert.ok(!body.includes(old), `${name}에 "${old}" 가 남았다`);
      }
    });

    it(`${name}: 버전 줄이 v7 · 2026년 12월 19일이다`, () => {
      assert.ok(body.includes("버전 v7 · 시행일 2026년 12월 19일"), body.slice(0, 200));
    });
  }

  it("약관 제4조: 브라우저나 폰이 두 곳이고 옛 브라우저만의 문장이 없다", () => {
    const art4 = decodeOnce(text(T.get("제4조")!));
    assert.equal(art4.match(/브라우저나 폰/g)?.length, 2, art4);
    assert.ok(!art4.includes("(브라우저 음성 인식 사용)"), art4);
    assert.ok(!art4.includes("브라우저가 알아들은"), art4);
    // 부칙의 "두 곳" 과 실제 수가 맞는다.
    assert.ok(decodeOnce(text(T.get("부칙")!)).includes("두 곳"));
  });

  it("처리방침 2절 바목: 웹 문장이 웹으로 한정되고 Android 문장이 따로 있다", () => {
    const ba = text(mok(P.get("2")!, "바")!);
    assert.ok(ba.includes("웹에서는 이용자의 브라우저에 내장된"), ba);
    assert.ok(!ba.includes("이 기능은 이용자의 브라우저에 내장된"), ba);
  });
});
