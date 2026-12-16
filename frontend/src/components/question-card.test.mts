/**
 * 문제 카드가 그리는 글자를 본다. 한 판·일일공부·복습이 같이 쓴다.
 *
 * 실행: cd frontend && npm test
 */
import assert from "node:assert/strict";
import { describe, it } from "node:test";
import { renderToStaticMarkup } from "react-dom/server";

import { QuestionCard } from "./QuestionCard";
import type { RoundQuestion } from "@/lib/api/rounds";

const base: RoundQuestion = {
  kind: "meaning",
  kind_label: "뜻 고르기",
  question: "이 단어의 뜻은?",
  prompt: "rebase",
  choices: [
    { id: 1, text: "기준을 옮기다" },
    { id: 2, text: "합치다" },
  ],
  category: "git",
  category_label: "git",
};

const draw = (question: RoundQuestion) =>
  renderToStaticMarkup(
    QuestionCard({ question, busy: false, onPick: () => {} }) as never,
  );

describe("문제 카드", () => {
  it("유형 이름, 묻는 말, 지문을 그린다", () => {
    const html = draw(base);
    assert.match(html, /뜻 고르기/);
    assert.match(html, /이 단어의 뜻은\?/);
    assert.match(html, /rebase/);
  });

  it("한 판에서 오는 제한 시간은 그리지 않는다", () => {
    // 문제 옆에 "7초 안에" 가 붙어 거슬린다는 지적으로 뺐다. 서버는 계속 보낸다.
    const html = draw({ ...base, time_limit_ms: 7000 } as RoundQuestion);
    assert.doesNotMatch(html, /초 안에|7000/);
  });
});
