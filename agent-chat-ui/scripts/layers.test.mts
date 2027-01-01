// 前端分层守门：谁能引用谁、什么只许出现在一处、文件和函数多长算太长。
// 跑法：node --experimental-strip-types scripts/layers.test.mts
import assert from "node:assert/strict";
import fs from "node:fs";
import { createRequire } from "node:module";
import path from "node:path";
import { allowed } from "../src/lib/server/chat-routes.ts";

const ts = createRequire(import.meta.url)("@typescript/typescript6");
const files = fs.readdirSync("src", { recursive: true, encoding: "utf8" })
  .filter((f) => /\.tsx?$/.test(f)).map((f) => path.join("src", f));
const text = Object.fromEntries(files.map((f) => [f, fs.readFileSync(f, "utf8")]));

/** 在 where 里出现 what 的文件 */
const hits = (where: RegExp, what: RegExp) => files.filter((f) => where.test(f) && what.test(text[f]));
const only = (rule: string, what: RegExp, allowedFiles: string[]) =>
  assert.deepEqual(hits(/./, what).sort(), [...allowedFiles].sort(), rule);

// ---------------------------------------------------------------- 引用关系

const resolve = (from: string, spec: string) => {
  const base = spec.startsWith("@/") ? path.join("src", spec.slice(2)) : spec.startsWith(".") ? path.join(path.dirname(from), spec) : null;
  return base && [base, `${base}.ts`, `${base}.tsx`, `${base}/index.ts`, `${base}/index.tsx`].find((f) => f in text);
};
const imports = Object.fromEntries(files.map((f) => [f,
  ts.preProcessFile(text[f], true, true).importedFiles
    .map((i: { fileName: string }) => resolve(f, i.fileName)).filter((x: string | null) => !!x) as string[]]));
/** where 里的文件不许引用 target（except 里的除外），相对路径写法也算 */
const forbid = (rule: string, where: RegExp, target: RegExp, except?: RegExp) =>
  assert.deepEqual(files.filter((f) => where.test(f)).flatMap((f) =>
    imports[f].filter((t) => target.test(t) && !except?.test(t)).map((t) => `${f} → ${t}`)), [], rule);

forbid("lib 是最底层", /^src\/lib\//, /^src\/(components|providers|hooks|app)\//);
forbid("hooks 是通用的，不认识具体业务", /^src\/hooks\//, /^src\/(components|providers|app|lib\/api)\//);
forbid("ui 零件不认识业务", /^src\/components\/ui\//, /^src\/(providers|app|lib\/api|components\/(?!ui\/))/);
forbid("provider 不引用界面零件（连接表单除外，它是整页替换）", /^src\/providers\//, /^src\/(components|app)\//, /connect-form/);
forbid("设置页不引用聊天区", /^src\/components\/settings/, /^src\/components\/thread\//);
forbid("聊天区只从正门打开设置面板", /^src\/components\/thread\//, /^src\/components\/settings\//);
forbid("没有人反过来引用路由", /^src\/(?!app\/)/, /^src\/app\//);
forbid("服务端转发代码不进浏览器", /^src\/(?!app\/api\/|lib\/server\/)/, /^src\/lib\/server\//);

const cyclic = files.filter((start) => {
  const seen = new Set<string>(), todo = [...imports[start]];
  for (let f = todo.pop(); f; f = todo.pop()) {
    if (f === start) return true;
    if (!seen.has(f)) { seen.add(f); todo.push(...imports[f]); }
  }
  return false;
});
assert.deepEqual(cyclic, [], "没有引用环");

// ---------------------------------------------------------------- 只许出现在一处

// 组件和 provider 取数只走 lib/api；唯一例外是探活（地址可能不是本站）
assert.deepEqual(hits(/^src\/(components|providers|hooks)\//, /\bfetch\(|new EventSource\(/), ["src/providers/stream.tsx"]);
// 前端服务端只转发：不跑命令、不读文件
assert.deepEqual(hits(/^src\/(app|lib|proxy)/, /from "(node:)?(child_process|fs|fs\/promises)"/), []);
// 主 agent 口令不在前端；另外几把只在各自的服务端代码里
only("主 agent 口令", /MAIN_AGENT_TOKEN/, []);
only("安全盒口令", /process\.env\.VAULT_ADMIN_TOKEN/, ["src/app/api/vault/route.ts"]);
only("进 Sprites 那台机器的令牌", /process\.env\.SPRITES_TOKEN/, ["src/lib/server/hatchos-outside.ts"]);
only("语音口令", /process\.env\.VOICE_API_TOKEN/, ["src/app/api/voice/route.ts"]);
only("开跑选项", /streamResumable/, ["src/lib/run-options.ts"]);
only("流式连接", /from "@langchain\/langgraph-sdk\/react"/, ["src/components/thread/messages/ai.tsx", "src/providers/stream.tsx"]);
only("偏好的键名（首屏脚本是内联的，引用不了常量）", /["']replica-/, ["src/app/layout.tsx", "src/lib/preferences.ts"]);

// ---------------------------------------------------------------- 易读

assert.deepEqual(files.filter((f) => path.basename(f) !== path.basename(f).toLowerCase() || /_/.test(path.basename(f))), [],
  "文件名用 kebab-case");
only("吞掉异常要写一句为什么（首屏脚本是一行内联字符串，写不了注释）", /catch\s*(\([^)]*\))?\s*\{\s*\}/, ["src/app/layout.tsx"]);

const MAX_FILE = 350, MAX_FUNCTION = 80;
// SVG 图标是一整段路径数据，拆开没有意义；ui/ 是上游零件，照原样留着方便对比
const LENGTH_EXEMPT = /^src\/components\/(icons|ui)\//;
assert.deepEqual(files.filter((f) => text[f].split("\n").length > MAX_FILE), [], `文件不超过 ${MAX_FILE} 行`);
const longFunctions: string[] = [];
for (const f of files.filter((f) => !LENGTH_EXEMPT.test(f))) {
  const source = ts.createSourceFile(f, text[f], ts.ScriptTarget.Latest, true, f.endsWith("x") ? ts.ScriptKind.TSX : ts.ScriptKind.TS);
  const line = (pos: number) => source.getLineAndCharacterOfPosition(pos).line;
  const visit = (node: any) => {
    const length = line(node.end) - line(node.getStart()) + 1;
    if (ts.isFunctionLike(node) && node.body && length > MAX_FUNCTION)
      longFunctions.push(`${f}:${line(node.getStart()) + 1} ${length} 行`);
    ts.forEachChild(node, visit);
  };
  visit(source);
}
assert.deepEqual(longFunctions, [], `函数不超过 ${MAX_FUNCTION} 行`);

// ---------------------------------------------------------------- 转发白名单

for (const [m, p] of [["GET", "info"], ["POST", "threads/a-1/history"], ["POST", "threads/a/runs/stream"],
  ["GET", "threads/a/runs/b/stream"]]) assert.ok(allowed(m, p), `${m} ${p}`);
for (const [m, p] of [["DELETE", "threads/a"], ["PATCH", "threads/a"], ["POST", "threads"], ["POST", "threads/search"],
  ["POST", "threads/a/state"], ["GET", "threads/a"], ["POST", "threads/a/runs"], ["POST", "threads/a/runs/b/cancel"], ["POST", "runs/stream"], ["GET", "docs"],
  ["POST", "threads/a/../b/history"], ["DELETE", "threads/a/history"], ["POST", "threads/a/history/x"], ["GET", "info/x"]])
  assert.ok(!allowed(m, p), `${m} ${p} 不该放行`);
console.log("前端分层：全过");
