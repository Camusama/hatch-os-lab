// 跑法：node --experimental-strip-types scripts/live-output.test.mts
import assert from "node:assert/strict";
import { hear, isCommandOutput, onOutput, outputOf } from "../src/lib/live-output.ts";

const say = (call: string, at: number, text: string) => hear({ type: "command_output", call, at, text });
let changes = 0;
const off = onOutput(() => changes++);
say("a", 0, "第1\n");
say("a", 3, "第2\n");
assert.equal(outputOf("a"), "第1\n第2\n");
say("a", 0, "第1\n"); // 刷新后从头重放：不接两遍，也不倒退
say("a", 3, "第2\n");
assert.equal(outputOf("a"), "第1\n第2\n");
assert.equal(changes, 2);
off();
say("a", 6, "第3\n");
assert.equal(changes, 2);
assert.equal(outputOf("b"), "");
for (let i = 0; i < 40; i++) say(`c${i}`, 0, "x");
assert.equal(outputOf("a"), "");
assert.equal(outputOf("c39"), "x");
assert.ok(isCommandOutput({ type: "command_output" }) && !isCommandOutput({ type: "ui" }) && !isCommandOutput(null));
console.log("ok");
