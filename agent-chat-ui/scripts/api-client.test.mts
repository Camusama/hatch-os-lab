// 取数出口：响应读到一半断掉要报错，不能当成「成功但内容是空的」。node --experimental-transform-types scripts/api-client.test.mts
import assert from "node:assert/strict";

import { api } from "../src/lib/api/client.ts";

const reply = (ok: boolean, json: () => Promise<unknown>) => {
  globalThis.fetch = (async () => ({ ok, status: ok ? 200 : 502, json })) as any;
};
const cut = () => Promise.reject(new DOMException("signal timed out", "TimeoutError"));
const notJson = () => Promise.reject(new SyntaxError("Unexpected token"));

reply(true, async () => ({ a: 1 }));
assert.deepEqual(await api("x"), { a: 1 });
reply(true, cut);
await assert.rejects(api("x"), /timed out/);
reply(true, notJson);
assert.equal(await api("x"), null);
reply(false, cut);
await assert.rejects(api("x"), /HTTP 502/);
console.log("ok");
