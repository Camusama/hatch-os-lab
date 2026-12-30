// 跑法：node --experimental-strip-types scripts/running-run.test.mts
import assert from "node:assert/strict";
import { canRejoin, forgetRun, runIsGone, runningRun, wasStopped } from "../src/lib/running-run.ts";

const store = new Map<string, string>();
Object.assign(globalThis, { sessionStorage: {
  getItem: (k: string) => store.get(k) ?? null, removeItem: (k: string) => store.delete(k) } });
store.set("lg:stream:t1", "r2");
forgetRun("t1", "r1"); // 上一轮迟到的报错不能删掉这一轮的编号
assert.equal(runningRun("t1"), "r2");
forgetRun("t1", "r2");
assert.equal(runningRun("t1"), null);

const err = (name: string, message: string) => Object.assign(new Error(message), { name });
assert.ok(canRejoin(new TypeError("network error")));
assert.ok(canRejoin(err("Error", "HTTP 502: Bad Gateway")));
for (const e of [err("UserInterrupt", "interrupt requested"), err("HTTPError", 'HTTP 404: {"detail":"run x not found"}'),
  err("BadRequestError", "tool_calls must be followed"), null]) assert.ok(!canRejoin(e), String(e));
assert.ok(wasStopped(err("UserInterrupt", "x")) && !wasStopped(err("Error", "x")) && !wasStopped(null));
assert.ok(runIsGone('HTTP 404: {"detail":"run 1-2 not found"}'));
assert.ok(!runIsGone('HTTP 404: {"error":"not found"}') && !runIsGone("HTTP 502: run not found"));
console.log("ok");
