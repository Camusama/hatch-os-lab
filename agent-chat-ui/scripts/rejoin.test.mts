/**
 * 离开对话再回来：真的 StreamProvider 和 SDK，后台应答是假的，不开浏览器。
 *   node --experimental-strip-types scripts/rejoin.test.mts
 * 升级 LangGraph SDK 后，「对照」那条要是变了，说明 SDK 自己会清掉重放的内容了。
 */
import fs from "node:fs";
import { createRequire, registerHooks } from "node:module";
import { fileURLToPath } from "node:url";

const ts = createRequire(import.meta.url)("@typescript/typescript6");
const src = new URL("../src/", import.meta.url);
registerHooks({
  resolve(spec, context, next) {
    // 整页替换的连接表单用不到，它牵着一串界面零件
    if (spec.endsWith("/connect-form")) return { url: "data:text/javascript,export const ConnectForm=()=>null", shortCircuit: true };
    const base = spec.startsWith("@/") ? new URL(spec.slice(2), src)
      : /^\.\.?\//.test(spec) && context.parentURL?.startsWith(src.href) ? new URL(spec, context.parentURL) : null;
    const file = base && [".ts", ".tsx"].map((x) => base.href + x).find((u) => fs.existsSync(fileURLToPath(u)));
    return next(file || spec, context);
  },
  load(url, context, next) {
    if (!url.startsWith(src.href)) return next(url, context);
    const { outputText } = ts.transpileModule(fs.readFileSync(fileURLToPath(url), "utf8"),
      { fileName: fileURLToPath(url), compilerOptions: { module: ts.ModuleKind.ESNext, target: ts.ScriptTarget.ES2022, jsx: ts.JsxEmit.ReactJSX } });
    return { format: "module", source: outputText, shortCircuit: true };
  },
});

// React 只要这几样：页面上什么都不画，只看 hook 给出的消息
const node: any = (nodeName: string) => ({ nodeType: 1, nodeName, tagName: nodeName, namespaceURI: "http://www.w3.org/1999/xhtml",
  style: {}, addEventListener() {}, removeEventListener() {}, setAttribute() {}, appendChild() {}, removeChild() {}, ownerDocument: null });
const store = new Map<string, string>();
const storage = { getItem: (k: string) => store.get(k) ?? null, setItem: (k: string, v: string) => void store.set(k, v), removeItem: (k: string) => void store.delete(k) };
const document: any = { ...node("#document"), nodeType: 9, createElement: node, createTextNode: () => node("#text"), head: node("HEAD"), body: node("BODY"),
  documentElement: node("HTML"), getElementsByTagName: () => [node("HEAD")], activeElement: null, visibilityState: "visible" };
Object.assign(globalThis, { document, sessionStorage: storage, localStorage: storage, location: new URL("http://x.test/"), addEventListener() {}, removeEventListener() {}, HTMLIFrameElement: class {} });
(globalThis as any).window = globalThis;
document.defaultView = globalThis;
process.env.NEXT_PUBLIC_API_URL = "http://x.test/api";
process.env.NEXT_PUBLIC_ASSISTANT_ID = "agent";

const say = (id: string, type: string) => ({ id, type, content: id });
const LEFT = [say("问", "human"), say("派出去了", "ai")];
const LATEST = [...LEFT, say("结果卡", "ai"), say("最终答复", "ai")];
let activeRuns: string[] | null | undefined; // ensure 的回答；undefined = 旧后端没有这个字段
let latest: unknown[] = LATEST;
let joined = 0;
let changed = 0; // 最近一次请求或重画的时刻
const json = (body: unknown) => new Response(JSON.stringify(body), { headers: { "content-type": "application/json" } });
globalThis.fetch = (async (input: any) => {
  changed = Date.now();
  const path = new URL(input?.url ?? String(input), "http://x.test").pathname;
  if (path.endsWith("/info")) return json({});
  if (path.endsWith("/ensure")) return json({ thread_id: "t", active_runs: activeRuns });
  if (path.endsWith("/history"))
    return json([{ values: { messages: latest }, next: [], tasks: [], metadata: {}, created_at: "2026-12-29", parent_checkpoint: null,
      checkpoint: { thread_id: "t", checkpoint_ns: "", checkpoint_id: `c${latest.length}` } }]);
  if (/\/runs\/r1\/stream$/.test(path)) {
    joined++;
    return new Response(`id: 1\nevent: values\ndata: ${JSON.stringify({ messages: LEFT })}\n\n`, { headers: { "content-type": "text/event-stream" } });
  }
  throw new Error(`没料到的请求 ${path}`);
}) as any;

const { createElement: h } = await import("react");
const { createRoot } = await import("react-dom/client");
const { NuqsTestingAdapter } = await import("nuqs/adapters/testing");
const { StreamProvider, useStreamContext } = await import(new URL("providers/stream.tsx", src).href);

let shown: string[] = [];
const Probe = () => {
  changed = Date.now();
  shown = useStreamContext().messages.map((m: any) => m.id);
  return null;
};
/** 打开对话 t，等画面定下来，返回看得到的消息 */
async function comeBack() {
  joined = 0;
  changed = Date.now();
  shown = [];
  store.set("lg:stream:t", "r1"); // 离开时那一轮，本标签页还记着
  const root = createRoot(Object.assign(node("DIV"), { ownerDocument: document }));
  root.render(h(NuqsTestingAdapter, { searchParams: "?threadId=t" } as any, h(StreamProvider, null, h(Probe))));
  // 有内容、且 300 毫秒没有新请求也没有重画，才算定下来；机器忙时第一次渲染就可能要半秒
  const until = Date.now() + 10_000;
  while (Date.now() < until && !(shown.length && Date.now() - changed > 300)) await new Promise((done) => setTimeout(done, 20));
  root.unmount();
  return shown;
}

let bad = 0;
const check = (name: string, got: unknown, want: unknown) => {
  const ok = JSON.stringify(got) === JSON.stringify(want);
  if (!ok) bad++;
  console.log(ok ? "过  " : `不过 ${JSON.stringify(got)} ≠ ${JSON.stringify(want)} `, name);
};
const ids = (all: { id: string }[]) => all.map((m) => m.id);

activeRuns = undefined;
check("对照：不核对就去接，画面停在离开时那一轮", [await comeBack(), joined], [ids(LEFT), 1]);
activeRuns = [];
check("那一轮已经结束：不接，直接是最新的", [await comeBack(), joined], [ids(LATEST), 0]);
check("它的编号也删了", store.get("lg:stream:t") ?? null, null);
activeRuns = ["r1"];
latest = LEFT;
check("还在跑：照常接回，每条只出现一次", [await comeBack(), joined], [ids(LEFT), 1]);
console.log(bad ? `${bad} 条不过` : "全过");
process.exit(bad ? 1 : 0);
