/**
 * 처리방침 v8(2026-12-20 공고, 2026-12-27 시행)의 날짜를 실제 달력 날짜로 못 박는다.
 *
 * 실행: cd frontend && npx tsx --test --experimental-test-module-mocks src/components/policy-notice-v8.test.mts
 *
 * policy-notice.test.mts 는 PRIVACY_CHANGE 에서 날짜를 계산해 견준다. 그래서 상수를
 * 잘못 적으면(예: effective 를 12-26 으로) 같이 틀려 통과한다. 여기서는 v8 동안만
 * 날짜를 글자로 박아 둔다.
 *   - v8 은 처리방침만 바뀐다(약관은 v7 의 12-19 시행 그대로). 홈 알림은 "개인정보
 *     처리방침이 12월 27일부터 바뀝니다" 라고 쓰고, 한국 시간 12-20 ~ 12-26 내내 뜬다.
 *   - 한국 시간 12-27 0시(UTC 12-26 15시)부터 안 뜬다.
 *   - 처리방침 버전 줄은 v8 과 12월 27일, 약관 버전 줄은 v8 과 약관 시행일 12월 19일을 적는다.
 *     14절은 v8 공고일·시행일을 적고 v2~v7 이력은 없다.
 *
 * 알림은 시작하는 날을 보지 않고 시행일 전이면 뜬다. 그래서 머지한 순간부터 뜨고, 12-20 보다 먼저
 * 머지하면 v7 알림(약관 12-19 시행)을 일찍 내린다. 이 PR 은 12-20 에 머지한다.
 *
 * v8 이 아니면 건너뛴다. 다음 개정 때 이 파일을 지운다.
 */
import assert from "node:assert/strict";
import { afterEach, describe, it, mock } from "node:test";
import type { ReactNode } from "react";
import { createElement } from "react";
import { renderToStaticMarkup } from "react-dom/server";

mock.module("next/link", {
  defaultExport: (props: { href: string; children: ReactNode }) =>
    createElement("a", { href: props.href }, props.children),
});

const { DOC_VERSION } = await import("./LegalDoc");
const { PolicyNotice } = await import("./PolicyNotice");
const { default: PrivacyPage } = await import("../app/privacy/page");
const { default: TermsPage } = await import("../app/terms/page");

const IS_V8 = DOC_VERSION === "v8";
const NOTICE_TEXT = "개인정보 처리방침이 12월 27일부터 바뀝니다";

function renderAt(iso: string): string {
  mock.timers.enable({ apis: ["Date"], now: Date.parse(iso) });
  try {
    return renderToStaticMarkup(createElement(PolicyNotice));
  } finally {
    mock.timers.reset();
  }
}

afterEach(() => mock.timers.reset());

describe("v8 홈 알림의 날짜", { skip: !IS_V8 }, () => {
  for (const iso of [
    "2026-12-20T00:00:00+09:00", // 공고일 0시
    "2026-12-23T12:00:00+09:00",
    "2026-12-26T23:59:59.999+09:00",
    "2026-12-26T14:59:59.999Z", // 한국은 12-26 막바지
  ]) {
    it(`${iso} 에는 뜨고 처리방침만 27일부터 바뀐다고 쓴다`, () => {
      const html = renderAt(iso);
      assert.ok(html.includes(NOTICE_TEXT), html);
      assert.match(html, /href="\/privacy#changes"/);
    });
  }

  for (const iso of [
    "2026-12-27T00:00:00+09:00",
    "2026-12-26T15:00:00Z", // 한국 12-27 0시. UTC 날짜로 고르면 여기서 뜬다.
    "2026-12-26T23:59:59Z",
    "2027-01-05T09:00:00+09:00",
  ]) {
    it(`${iso} 에는 안 뜬다`, () => {
      assert.equal(renderAt(iso), "");
    });
  }
});

describe("v8 처리방침·약관 본문의 날짜", { skip: !IS_V8 }, () => {
  const privacy = renderToStaticMarkup(createElement(PrivacyPage));
  const terms = renderToStaticMarkup(createElement(TermsPage));
  const changes =
    privacy.match(/<section[^>]*id="changes"[^>]*>([\s\S]*?)<\/section>/)?.[1] ?? "";

  it("처리방침은 12월 27일, 약관은 12월 19일을 버전 줄에 쓴다", () => {
    assert.ok(privacy.includes("버전 v8 · 시행일 2026년 12월 27일"), "처리방침 버전 줄");
    assert.ok(terms.includes("버전 v8 · 시행일 2026년 12월 19일"), "약관 버전 줄");
  });

  it("14절이 v8 공고일·시행일과 바뀐 내용을 적는다", () => {
    assert.ok(changes, "14절을 못 찾았다");
    assert.ok(changes.includes("공고일: 2026년 12월 20일"));
    assert.ok(changes.includes("시행일: 2026년 12월 27일"));
    assert.ok(changes.includes("Android 앱 2.1.0 이상에"));
  });

  it("14절에 v2~v7 이력이 없다", () => {
    // 태그의 클래스 이름 등에 걸리지 않게 글자만 본다.
    const text = changes.replace(/<[^>]+>/g, "");
    assert.ok(!text.includes("이전 버전"), text);
    assert.ok(!/v[2-7]\b/.test(text), text);
    assert.ok(!text.includes("12월 16일에 더한 내용"), text);
  });
});
