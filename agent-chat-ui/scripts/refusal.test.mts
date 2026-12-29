// 跑法：node --experimental-strip-types scripts/refusal.test.mts
import assert from "node:assert/strict";
import { refusalOf } from "../src/lib/refusal.ts";

assert.deepEqual(
  refusalOf('HTTP 409: {"error":"already_decided","message":"这张卡已经决定过了（批准），这次没有再执行","decision":"approve"}'),
  { code: "already_decided", message: "这张卡已经决定过了（批准），这次没有再执行" },
);
assert.equal(refusalOf('HTTP 409: {"detail":"Thread is already running"}'), null);
assert.equal(refusalOf("HTTP 502: Bad Gateway"), null);
assert.equal(refusalOf("HTTP 500: {坏的}"), null);
assert.equal(refusalOf("network error"), null);
console.log("ok");
