/**
 * 옛 Android 앱(TWA)과 웹을 잇는 확인 파일(assetlinks.json)의 형식 검증.
 *
 * 실행: cd frontend && npm test
 *
 * 2.0.0(2026-12-16)부터 Play 의 앱은 Kotlin 앱이라 이 파일을 쓰지 않는다. 업데이트하지
 * 않은 폰의 옛 앱만 이 파일로 이 웹의 주인을 확인하고, 틀리면 앱 위에 주소창이 뜬다.
 * 그 앱을 만들던 android/ 폴더는 2026-12-28 에 지웠다. 지문 넷이 각각 어떤 키인지는
 * manifest.test.mts 에 있다.
 */
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { dirname, join } from "node:path";
import { describe, it } from "node:test";
import { fileURLToPath } from "node:url";

const HERE = dirname(fileURLToPath(import.meta.url));
const LINKS_FILE = join(HERE, "../../public/.well-known/assetlinks.json");

const linksRaw = readFileSync(LINKS_FILE);
const links = JSON.parse(linksRaw.toString("utf8"));

describe("assetlinks.json 형식", () => {
  it("BOM 없이 배열로 시작한다", () => {
    // Google 의 검사기는 JSON 앞에 BOM 이 붙으면 파일을 못 읽는다.
    assert.equal(linksRaw[0], "[".charCodeAt(0));
    assert.ok(Array.isArray(links) && links.length >= 1);
  });

  it("모든 항목이 android_app 대상이고 relation 이 handle_all_urls 다", () => {
    for (const s of links) {
      assert.deepEqual(s.relation, ["delegate_permission/common.handle_all_urls"]);
      assert.equal(s.target.namespace, "android_app");
    }
  });

  it("지문은 대문자 16진 두 자리씩 콜론으로 이은 32바이트이고 겹치지 않는다", () => {
    for (const s of links) {
      const prints: string[] = s.target.sha256_cert_fingerprints;
      assert.ok(prints.length >= 1);
      for (const p of prints) {
        assert.match(p, /^[0-9A-F]{2}(:[0-9A-F]{2}){31}$/, `지문 형식이 틀리다: ${p}`);
      }
      assert.equal(new Set(prints).size, prints.length, "같은 지문이 두 번 있다");
    }
  });
});
