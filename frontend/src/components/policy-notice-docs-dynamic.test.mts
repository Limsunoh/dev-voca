/**
 * 홈 알림(PolicyNotice)이 어느 문서가 바뀐다고 쓰는지, 한국 시간 날짜 경계에서 뜨고
 * 지는지를 서버 시계(Date)를 움직여 본다.
 *
 * 실행: cd frontend && npx tsx --test --experimental-test-module-mocks --test-reporter=spec src/components/policy-notice-docs-dynamic.test.mts
 *
 * 계약:
 *   - 약관 시행일(EFFECTIVE_DATE)이 처리방침 시행일과 같은 날이면 "처리방침과 이용약관이",
 *     다르면 "개인정보 처리방침이" 라고 쓴다. 이용약관만 따로 적는 경우는 없다.
 *     지금 상수로는 한 갈래만 지나므로, PRIVACY_CHANGE 의 날짜를 테스트 안에서 바꿔
 *     다른 갈래도 지나게 한다(끝나면 되돌린다).
 *   - 날짜 비교는 "2026년 12월 9일" 꼴끼리 한다. EFFECTIVE_DATE 를 "12월 09일" 처럼
 *     0 을 붙여 적으면 같은 날이어도 처리방침만 바뀐다고 쓰게 되므로 꼴을 못 박는다.
 *   - 알림 글의 월·일은 0 을 떼고(1월 5일), 링크는 처리방침 14절(id="changes")로 간다.
 *   - (v7 일 때만) 한국 시간 12-12 0시부터 12-18 23:59:59.999 까지 "처리방침과
 *     이용약관이 12월 19일부터 바뀝니다" 가 뜨고, 12-19 0시(UTC 12-18 15시)부터 안 뜬다.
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

const { DOC_VERSION, EFFECTIVE_DATE, PRIVACY_CHANGE, koreanDate } = await import("./LegalDoc");
const { PolicyNotice } = await import("./PolicyNotice");
const { default: PrivacyPage } = await import("../app/privacy/page");

const ORIGINAL = { ...PRIVACY_CHANGE };

afterEach(() => {
  Object.assign(PRIVACY_CHANGE, ORIGINAL);
  mock.timers.reset();
});

/** 오늘 값을 넘겨 그린다. */
function renderOn(today: string): string {
  return renderToStaticMarkup(createElement(PolicyNotice, { today }));
}

/** 서버 시계를 그 시각으로 두고, 오늘 값 없이 그린다(홈이 실제로 부르는 꼴). */
function renderAt(iso: string): string {
  mock.timers.enable({ apis: ["Date"], now: Date.parse(iso) });
  try {
    return renderToStaticMarkup(createElement(PolicyNotice));
  } finally {
    mock.timers.reset();
  }
}

/** "2026년 12월 19일" 을 "2026-12-19" 로. */
function isoOf(korean: string): string {
  const m = korean.match(/^(\d{4})년 (\d{1,2})월 (\d{1,2})일$/);
  assert.ok(m, `EFFECTIVE_DATE 꼴이 다르다: ${korean}`);
  return `${m[1]}-${m[2].padStart(2, "0")}-${m[3].padStart(2, "0")}`;
}

describe("알림이 어느 문서를 적나", () => {
  it("EFFECTIVE_DATE 는 0 을 떼어 적은 한국어 날짜라 koreanDate 와 비교할 수 있다", () => {
    assert.match(EFFECTIVE_DATE, /^\d{4}년 [1-9]\d?월 [1-9]\d?일$/);
    assert.equal(koreanDate(isoOf(EFFECTIVE_DATE)), EFFECTIVE_DATE);
  });

  it("처리방침 시행일이 약관 시행일과 같으면 두 문서를 적는다", () => {
    const termsIso = isoOf(EFFECTIVE_DATE);
    Object.assign(PRIVACY_CHANGE, { firstChange: termsIso, effective: termsIso, announced: "2000-01-01" });
    const html = renderOn("2000-01-01");
    assert.ok(html.includes("처리방침과 이용약관이"), html);
    assert.ok(!html.includes("개인정보 처리방침이"), html);
  });

  it("처리방침 시행일이 약관 시행일과 다르면 처리방침만 적는다", () => {
    // 약관은 그대로 두고 처리방침만 한참 뒤에 바뀐다고 둔다.
    Object.assign(PRIVACY_CHANGE, { announced: "2999-01-01", firstChange: "2999-01-08", effective: "2999-01-08" });
    const html = renderOn("2999-01-01");
    assert.ok(html.includes("개인정보 처리방침이 1월 8일부터 바뀝니다"), html);
    assert.ok(!html.includes("이용약관"), html);
  });

  it("하루만 어긋나도 처리방침만 적는다", () => {
    const termsIso = isoOf(EFFECTIVE_DATE);
    const next = new Date(`${termsIso}T00:00:00Z`);
    next.setUTCDate(next.getUTCDate() + 1);
    const dayAfter = next.toISOString().slice(0, 10);
    Object.assign(PRIVACY_CHANGE, { announced: "2000-01-01", firstChange: dayAfter, effective: dayAfter });
    const html = renderOn("2000-01-01");
    assert.ok(html.includes("개인정보 처리방침이"), html);
  });

  it("월·일에 0 을 붙이지 않는다", () => {
    Object.assign(PRIVACY_CHANGE, { announced: "2999-01-01", firstChange: "2999-01-05", effective: "2999-01-05" });
    const html = renderOn("2999-01-01");
    assert.ok(html.includes("1월 5일부터 바뀝니다"), html);
    assert.doesNotMatch(html, /0\d월|0\d일/);
  });

  it("링크가 가리키는 14절이 처리방침에 있다", () => {
    Object.assign(PRIVACY_CHANGE, { announced: "2000-01-01" });
    const html = renderOn("2000-01-01");
    const anchor = html.match(/href="\/privacy#([^"]+)"/)?.[1];
    assert.ok(anchor, html);
    const privacy = renderToStaticMarkup(createElement(PrivacyPage));
    assert.ok(privacy.includes(`id="${anchor}"`), `처리방침에 #${anchor} 가 없다`);
  });
});

describe("v7 알림의 한국 시간 경계", { skip: DOC_VERSION !== "v7" }, () => {
  const TEXT = "처리방침과 이용약관이 12월 19일부터 바뀝니다";

  for (const iso of [
    "2026-12-11T15:00:00Z", // 한국 12-12 0시(공고일 시작). UTC 로는 아직 12-11.
    "2026-12-12T00:00:00+09:00",
    "2026-12-18T12:00:00+09:00",
    "2026-12-18T23:59:59.999+09:00",
    "2026-12-18T14:59:59.999Z",
  ]) {
    it(`${iso}: 두 문서가 12월 19일부터 바뀐다고 뜬다`, () => {
      const html = renderAt(iso);
      assert.ok(html.includes(TEXT), html);
    });
  }

  for (const iso of [
    "2026-12-18T15:00:00Z", // 한국 12-19 0시. UTC 날짜로 고르면 여기서 9시간 더 뜬다.
    "2026-12-19T00:00:00+09:00",
    "2026-12-19T08:59:59.999+09:00",
    "2027-01-01T00:00:00+09:00",
  ]) {
    it(`${iso}: 안 뜬다`, () => {
      assert.equal(renderAt(iso), "");
    });
  }
});
