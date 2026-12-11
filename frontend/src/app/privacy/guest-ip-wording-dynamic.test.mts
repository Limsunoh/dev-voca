/**
 * 처리방침: 로그인하지 않은 문제풀기·순위표·소리내어 읽기를 IP 로 센다는 말이 제 절에 있는가.
 * v6 에서 더했다.
 *
 * 실행: cd frontend && npm test
 *
 * 2절 마목, 3절, 6절에 실제로 그 말이 있는지 본다.
 *
 * 백엔드가 세는 것(apps/learning·vocab 의 throttles)과 말이 어긋나면 안 된다. 세는 자리
 * 셋(문제풀기, 순위표, 소리내어 읽기)을 이름으로 하나씩 찾는다.
 */
import assert from "node:assert/strict";
import { describe, it, mock } from "node:test";
import type { ReactNode } from "react";
import { createElement } from "react";
import { renderToStaticMarkup } from "react-dom/server";

mock.module("next/link", {
  defaultExport: (props: { href: string; children: ReactNode }) =>
    createElement("a", { href: props.href }, props.children),
});

const { default: PrivacyPage } = await import("./page");

const html = renderToStaticMarkup(createElement(PrivacyPage));

function section(id: string): string {
  const match = html.match(new RegExp(`<section[^>]*id="${id}"[^>]*>([\\s\\S]*?)</section>`));
  assert.ok(match, `${id} 절이 렌더돼야 한다`);
  // 줄바꿈이 낀 JSX 글자를 한 칸으로 모은다.
  return match[1].replace(/<[^>]+>/g, "").replace(/\s+/g, " ");
}

/** 세 자리를 모두 말하고, 로그인하지 않았을 때이고, IP 를 말하는 문장이 있다. */
function assertGuestIpSentence(text: string, where: string) {
  const sentences = text.split(/(?<=다\.|\))\s/);
  const hit = sentences.find(
    (s) =>
      s.includes("로그인하지 않고") &&
      s.includes("문제풀기") &&
      s.includes("순위표") &&
      s.includes("소리내어 읽기") &&
      s.includes("IP 주소"),
  );
  assert.ok(hit, `${where} 에 로그인하지 않은 요청의 IP 문장이 없다\n${text}`);
}

// v6 에서 더한 문장이다. v7 부터 14절에서는 빠졌지만 본문(2절 마목·3절·6절)에는 남아 버전과
// 상관없이 본다.
describe("처리방침 - 로그인하지 않은 요청의 IP", () => {
  it("2절 마목(로그인하지 않은 이용자)에 있다", () => {
    const items = section("items");
    const ma = items.slice(items.indexOf("마. 로그인하지 않은 이용자"));
    assert.ok(ma.startsWith("마."), "2절 마목을 못 찾았다");
    assertGuestIpSentence(ma, "2절 마목");
    assert.match(ma, /해시값/);
  });

  it("3절(보유·이용 기간)의 요청 횟수 제한 기록에 있다", () => {
    const retention = section("retention");
    assertGuestIpSentence(retention, "3절");
    // 로그인한 뒤의 요청은 여전히 회원 번호로 센다. 그 말이 지워지면 로그인한 사람도 IP 로
    // 센다고 읽힌다.
    assert.match(retention, /로그인한 뒤의 요청은 회원 번호로 셉니다/);
  });

  it("6절(처리 위탁)의 넘어가는 정보에 있고 원문을 저장하지 않는다고 적는다", () => {
    const processors = section("processors");
    assertGuestIpSentence(processors, "6절");
    assert.match(processors, /원문은 저장하지 않습니다/);
  });
});
