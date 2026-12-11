/**
 * 처리방침·약관 v7(2026-12-12 공고, 2026-12-19 시행)의 날짜를 실제 달력 날짜로 못 박는다.
 *
 * 실행: cd frontend && npx tsx --test --experimental-test-module-mocks src/components/policy-notice-v7.test.mts
 *
 * policy-notice.test.mts 는 PRIVACY_CHANGE 에서 날짜를 계산해 견준다. 그래서 상수를
 * 잘못 적으면(예: effective 를 12-18 로) 같이 틀려 통과한다. 여기서는 v7 동안만
 * 날짜를 글자로 박아 둔다.
 *   - v7 은 약관도 같은 날 바뀐다. 홈 알림은 "처리방침과 이용약관이 12월 19일부터
 *     바뀝니다" 라고 쓰고, 한국 시간 12-12 ~ 12-18 내내 뜬다.
 *   - 한국 시간 12-19 0시(UTC 12-18 15시)부터 안 뜬다.
 *   - 처리방침과 약관의 버전 줄은 v7 과 12월 19일을 적는다. 14절은 v7 공고일·시행일을 적고
 *     v2~v6 이력은 없다.
 *
 * v7 이 아니면 건너뛴다. 다음 개정 때 이 파일을 지운다.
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

const IS_V7 = DOC_VERSION === "v7";
const NOTICE_TEXT = "처리방침과 이용약관이 12월 19일부터 바뀝니다";

function renderAt(iso: string): string {
  mock.timers.enable({ apis: ["Date"], now: Date.parse(iso) });
  try {
    return renderToStaticMarkup(createElement(PolicyNotice));
  } finally {
    mock.timers.reset();
  }
}

afterEach(() => mock.timers.reset());

describe("v7 홈 알림의 날짜", { skip: !IS_V7 }, () => {
  for (const iso of [
    "2026-12-12T00:00:00+09:00", // 공고일 0시
    "2026-12-15T12:00:00+09:00",
    "2026-12-18T23:59:59.999+09:00",
    "2026-12-18T14:59:59.999Z", // 한국은 12-18 막바지
  ]) {
    it(`${iso} 에는 뜨고 처리방침과 약관이 19일부터 바뀐다고 쓴다`, () => {
      const html = renderAt(iso);
      assert.ok(html.includes(NOTICE_TEXT), html);
      assert.match(html, /href="\/privacy#changes"/);
    });
  }

  for (const iso of [
    "2026-12-19T00:00:00+09:00",
    "2026-12-18T15:00:00Z", // 한국 12-19 0시. UTC 날짜로 고르면 여기서 뜬다.
    "2026-12-18T23:59:59Z",
    "2026-12-25T09:00:00+09:00",
  ]) {
    it(`${iso} 에는 안 뜬다`, () => {
      assert.equal(renderAt(iso), "");
    });
  }
});

describe("v7 처리방침·약관 본문의 날짜", { skip: !IS_V7 }, () => {
  const privacy = renderToStaticMarkup(createElement(PrivacyPage));
  const terms = renderToStaticMarkup(createElement(TermsPage));
  const changes =
    privacy.match(/<section[^>]*id="changes"[^>]*>([\s\S]*?)<\/section>/)?.[1] ?? "";

  it("두 문서의 버전 줄이 v7 과 12월 19일을 쓴다", () => {
    assert.ok(privacy.includes("버전 v7 · 시행일 2026년 12월 19일"), "처리방침 버전 줄");
    assert.ok(terms.includes("버전 v7 · 시행일 2026년 12월 19일"), "약관 버전 줄");
  });

  it("약관 부칙이 시행일과 이번 개정의 공고일·이유를 적는다", () => {
    const text = terms.replace(/<[^>]+>/g, "");
    assert.ok(text.includes("이 약관은 2026년 12월 19일부터 시행합니다"), text);
    assert.match(text, /이번 개정\(2026년 12월 12일 공고\)은 Android 앱에서 폰의 음성 인식을/);
  });

  it("14절이 v7 공고일·시행일과 바뀐 내용을 적는다", () => {
    assert.ok(changes, "14절을 못 찾았다");
    assert.ok(changes.includes("공고일: 2026년 12월 12일"));
    assert.ok(changes.includes("시행일: 2026년 12월 19일"));
    assert.ok(changes.includes("Android 앱에서 처리하는 방식을 적었습니다"));
  });

  it("14절에 v2~v6 이력이 없다", () => {
    // 태그의 클래스 이름 등에 걸리지 않게 글자만 본다.
    const text = changes.replace(/<[^>]+>/g, "");
    assert.ok(!text.includes("이전 버전"), text);
    assert.ok(!/v[2-6]\b/.test(text), text);
  });
});
