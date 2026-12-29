// 前端分层守门。跑法：node --experimental-strip-types scripts/layers.test.mts
import assert from "node:assert/strict";
import fs from "node:fs";
import path from "node:path";
import { allowed } from "../src/lib/server/chat-routes.ts";

const files = fs.readdirSync("src", { recursive: true, encoding: "utf8" })
  .filter((f) => /\.tsx?$/.test(f)).map((f) => path.join("src", f));
const hits = (inDir: RegExp, what: RegExp) =>
  files.filter((f) => inDir.test(f) && what.test(fs.readFileSync(f, "utf8")));

// lib 不引用组件和 provider；provider 不引用界面零件（连接表单除外，它是整页替换）
assert.deepEqual(hits(/^src\/lib\//, /from "@\/(components|providers)\//), []);
assert.deepEqual(hits(/^src\/providers\//, /from "@\/components\/(?!connect-form")/), []);
// 组件和 provider 取数只走 lib/api；唯一例外是探活（地址可能不是本站）
assert.deepEqual(hits(/^src\/(components|providers)\//, /\bfetch\(|new EventSource\(/), ["src/providers/stream.tsx"]);
// 前端服务端只转发：不跑命令、不读文件
assert.deepEqual(hits(/^src\/(app|lib|proxy)/, /from "(node:)?(child_process|fs|fs\/promises)"/), []);
// 主 agent 口令不在前端
assert.deepEqual(hits(/./, /MAIN_AGENT_TOKEN/), []);

for (const [m, p] of [["GET", "info"], ["POST", "threads/a-1/history"], ["POST", "threads/a/runs/stream"],
  ["GET", "threads/a/runs/b/stream"], ["POST", "threads/a/runs/b/cancel"]]) assert.ok(allowed(m, p), `${m} ${p}`);
for (const [m, p] of [["DELETE", "threads/a"], ["PATCH", "threads/a"], ["POST", "threads"], ["POST", "threads/search"],
  ["POST", "threads/a/state"], ["GET", "threads/a"], ["POST", "threads/a/runs"], ["POST", "runs/stream"], ["GET", "docs"],
  ["POST", "threads/a/../b/history"], ["DELETE", "threads/a/history"], ["POST", "threads/a/history/x"], ["GET", "info/x"]])
  assert.ok(!allowed(m, p), `${m} ${p} 不该放行`);
console.log("前端分层：全过");
