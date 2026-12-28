"use client";

import { useEffect, useState } from "react";
import * as DialogPrimitive from "@radix-ui/react-dialog";
import { Bug, ChevronRight, LoaderCircle, XIcon } from "lucide-react";
import { useQueryState } from "nuqs";
import { cn } from "@/lib/utils";
import { TooltipIconButton } from "../tooltip-icon-button";

/* 单条消息的 Debug：展示这条消息所属那一轮的真实运行记录（后端 debug_view.py）。
   没有记录的字段后端不返回，这里就不画，不放占位。 */

type Raw = Record<string, unknown>;
interface Run {
  run_id: string;
  status?: string;
  outcome?: string;
  started_at?: string;
  finished_at?: string;
  duration_ms?: number;
  engine?: string;
  loop?: string;
  model?: string;
  resume?: boolean;
  paused_for_approval?: boolean;
  replica?: string;
  attempt?: number;
  langgraph_version?: string;
  subconversation_id?: string;
  raw?: Raw;
}
interface LlmCall {
  message_id: string;
  model?: string;
  finish_reason?: string;
  usage?: {
    input_tokens?: number;
    output_tokens?: number;
    input_token_details?: { cache_read?: number };
  };
  step?: number;
  input_messages?: number;
  duration_ms?: number;
  tool_calls?: string[];
}
interface ToolRun {
  tool_call_id: string;
  name: string;
  args?: Raw;
  result?: unknown;
  status?: string;
  duration_ms?: number;
  attempts?: number;
}
interface DebugData {
  thread_id: string;
  message: Raw & { id: string; type: string };
  turn_messages: Raw[];
  runs: Run[];
  llm_calls: LlmCall[];
  tools: ToolRun[];
  totals: Record<string, number>;
  gates: (Raw & { at: string; action?: string; verdict?: string; level?: string; reason?: string })[];
  approvals: { kind: string; checkpoint_id: string; value: unknown }[];
  errors: { at?: string; source: string; tool?: string; error: unknown }[];
  pace: { at: string; from?: string | null; to: string; reason?: string }[];
  checkpoints: (Raw & { checkpoint_id: string })[];
  events: { id: number; at: string; kind: string; step?: number; payload: Raw }[];
}

const ms = (n?: number) =>
  n === undefined ? undefined : n < 1000 ? `${n} ms` : `${(n / 1000).toFixed(2)} s`;
const num = (n?: number) => n?.toLocaleString("en-US");
const clock = (iso?: string) => {
  if (!iso) return undefined;
  const d = new Date(iso);
  return `${d.toLocaleString("zh-CN", { hour12: false })}.${String(d.getMilliseconds()).padStart(3, "0")}`;
};
const text = (v: unknown) => (typeof v === "string" ? v : JSON.stringify(v, null, 2));

const codeBox =
  "bg-code-bg text-ink max-h-96 overflow-auto rounded-lg px-3 py-2 font-mono text-[12px] leading-[18px] whitespace-pre-wrap break-words";

function Json({ label, value }: { label: string; value: unknown }) {
  const [open, setOpen] = useState(false);
  return (
    <div>
      <button
        type="button"
        aria-expanded={open}
        onClick={() => setOpen((o) => !o)}
        className="text-ink-secondary hover:text-ink flex items-center gap-1 py-1 text-[12px]"
      >
        <ChevronRight className={cn("size-3.5 transition-transform", open && "rotate-90")} />
        {label}
      </button>
      {open && <pre className={codeBox}>{text(value)}</pre>}
    </div>
  );
}

function Section({
  title,
  count,
  children,
}: {
  title: string;
  count?: number;
  children: React.ReactNode;
}) {
  return (
    <section data-testid="debug-section" className="flex flex-col gap-2">
      <h3 className="text-ink text-[13px] font-semibold">
        {title}
        {count !== undefined && <span className="text-ink-tertiary ml-1.5 font-normal">{count}</span>}
      </h3>
      {children}
    </section>
  );
}

function Fields({ rows }: { rows: [string, React.ReactNode][] }) {
  const shown = rows.filter(([, v]) => v !== undefined && v !== null && v !== "");
  return (
    <dl className="grid grid-cols-[7.5rem_minmax(0,1fr)] gap-x-3 gap-y-1 text-[13px]">
      {shown.map(([k, v]) => (
        <div key={k} className="contents">
          <dt className="text-ink-tertiary">{k}</dt>
          <dd className="text-ink font-mono text-[12px] leading-5 break-words">{v}</dd>
        </div>
      ))}
    </dl>
  );
}

const box = "bg-card ring-ink/10 flex flex-col gap-1 rounded-xl px-3 py-2.5 ring-[0.5px]";

function Badge({ tone, children }: { tone?: "ok" | "bad" | "warn"; children: React.ReactNode }) {
  return (
    <span
      className={cn(
        "bg-control text-ink-secondary rounded-full px-2 py-0.5 text-[11px]",
        tone === "ok" && "bg-success/15 text-success",
        tone === "bad" && "bg-danger/15 text-danger",
        tone === "warn" && "bg-warning/15 text-warning",
      )}
    >
      {children}
    </span>
  );
}

function Body({ d }: { d: DebugData }) {
  const t = d.totals;
  return (
    <>
      <Section title="基本信息">
        <Fields
          rows={[
            ["消息", `${d.message.type} · ${d.message.id}`],
            ["对话线程", d.thread_id],
            ["这一轮", `${d.turn_messages.length} 条消息，${d.runs.length} 个 run`],
          ]}
        />
        {d.runs.map((r) => (
          <div key={r.run_id} className={box}>
            <Fields
              rows={[
                ["run", r.run_id],
                ["状态", [r.status, r.outcome && `outcome=${r.outcome}`, r.resume && "审批后续跑", r.paused_for_approval && "停在审批卡上"].filter(Boolean).join(" · ")],
                ["开始", clock(r.started_at)],
                ["结束", clock(r.finished_at)],
                ["引擎", [r.engine, r.loop && `loop=${r.loop}`].filter(Boolean).join(" · ")],
                ["配置的模型", r.model],
                ["副本", r.replica],
                ["LangGraph", r.langgraph_version],
                ["第几次尝试", r.attempt],
                ["子对话", r.subconversation_id],
              ]}
            />
            {r.raw && <Json label="run 原文（LangGraph）" value={r.raw} />}
          </div>
        ))}
        {d.pace.length > 0 && (
          <Fields
            rows={d.pace.map((p, i) => [
              i === 0 ? "pace 档位" : "切换为",
              `${p.to}（${clock(p.at)} 起；${p.reason ?? ""}）`,
            ])}
          />
        )}
      </Section>

      {(d.llm_calls.length > 0 || Object.keys(t).length > 0) && (
        <Section title="耗时与用量">
          <Fields
            rows={[
              ["run 总耗时", ms(t.run_ms)],
              ["模型耗时", ms(t.model_ms)],
              ["工具耗时", ms(t.tool_ms)],
              [
                "token",
                t.total_tokens !== undefined
                  ? `输入 ${num(t.input_tokens)}（缓存命中 ${num(t.cache_read_tokens)}）· 输出 ${num(t.output_tokens)} · 合计 ${num(t.total_tokens)}`
                  : undefined,
              ],
            ]}
          />
          {d.llm_calls.map((c, i) => (
            <div key={c.message_id} className={box}>
              <div className="flex flex-wrap items-center gap-2 text-[13px]">
                <span className="font-medium">模型调用 {i + 1}</span>
                <span className="font-mono text-[12px]">{c.model}</span>
                {c.finish_reason && <Badge>{c.finish_reason}</Badge>}
                <span className="text-ink-tertiary ml-auto font-mono text-[12px]">{ms(c.duration_ms)}</span>
              </div>
              <div className="text-ink-secondary font-mono text-[12px]">
                {[
                  c.step !== undefined && `step ${c.step}`,
                  c.input_messages !== undefined && `上下文 ${c.input_messages} 条`,
                  c.usage && `输入 ${num(c.usage.input_tokens)} / 输出 ${num(c.usage.output_tokens)} token`,
                ]
                  .filter(Boolean)
                  .join(" · ")}
              </div>
              <Json label="JSON 原文" value={c} />
            </div>
          ))}
        </Section>
      )}

      {d.tools.length > 0 && (
        <Section title="工具调用" count={d.tools.length}>
          {d.tools.map((c) => (
            <div key={c.tool_call_id} data-testid="debug-tool" className={box}>
              <div className="flex flex-wrap items-center gap-2 text-[13px]">
                <span className="font-mono font-medium">{c.name}</span>
                {c.status && <Badge tone={c.status === "success" ? "ok" : "bad"}>{c.status}</Badge>}
                {c.attempts && <Badge>进入 {c.attempts} 次（审批后重进）</Badge>}
                <span className="text-ink-tertiary ml-auto font-mono text-[12px]">{ms(c.duration_ms)}</span>
              </div>
              <div className="text-ink-tertiary font-mono text-[11px]">{c.tool_call_id}</div>
              <Json label="入参" value={c.args} />
              {c.result !== undefined && <Json label="结果全文" value={c.result} />}
              <Json label="JSON 原文" value={c} />
            </div>
          ))}
        </Section>
      )}

      {d.errors.length > 0 && (
        <Section title="错误" count={d.errors.length}>
          {d.errors.map((e, i) => (
            <div key={i} className={cn(box, "ring-danger/50")}>
              <div className="text-danger text-[12px]">
                {[e.source, e.tool, clock(e.at)].filter(Boolean).join(" · ")}
              </div>
              <pre className={codeBox}>{text(e.error)}</pre>
            </div>
          ))}
        </Section>
      )}

      {d.gates.length + d.approvals.length > 0 && (
        <Section title="审批与拒绝" count={d.gates.length + d.approvals.length}>
          {d.gates.map((g, i) => (
            <div key={`g${i}`} className={box}>
              <div className="flex flex-wrap items-center gap-2 text-[13px]">
                <span>闸门</span>
                <span className="font-mono">{g.action}</span>
                <Badge tone={g.verdict === "allow" ? "ok" : g.verdict === "deny" ? "bad" : "warn"}>
                  {g.verdict}
                </Badge>
                <span className="text-ink-secondary font-mono text-[12px]">
                  {[g.level && `等级 ${g.level}`, g.reason && `依据 ${g.reason}`].filter(Boolean).join(" · ")}
                </span>
                <span className="text-ink-tertiary ml-auto font-mono text-[12px]">{clock(g.at)}</span>
              </div>
              <Json label="JSON 原文" value={g} />
            </div>
          ))}
          {d.approvals.map((a, i) => (
            <div key={`a${i}`} className={box}>
              <span className="text-[13px]">{a.kind === "interrupt" ? "审批卡弹出" : "主人的决定"}</span>
              <Json label="JSON 原文" value={a} />
            </div>
          ))}
        </Section>
      )}

      {d.events.length > 0 && (
        <Section title="事件时间线" count={d.events.length}>
          <div className={box}>
            {d.events.map((e) => (
              <Json
                key={e.id}
                label={`${clock(e.at)}  ${e.kind}${e.step !== undefined ? `  ·  第 ${e.step} 步` : ""}`}
                value={e}
              />
            ))}
          </div>
        </Section>
      )}

      <Section title="原始数据">
        <div className={box}>
          <Json label="这条消息" value={d.message} />
          <Json label={`这一轮的全部消息（${d.turn_messages.length}）`} value={d.turn_messages} />
          {d.checkpoints.length > 0 && (
            <Json label={`检查点（${d.checkpoints.length}）`} value={d.checkpoints} />
          )}
        </div>
      </Section>
    </>
  );
}

function Loader({ tid, mid }: { tid: string; mid: string }) {
  const [data, setData] = useState<DebugData | null>(null);
  const [error, setError] = useState<string | null>(null);
  useEffect(() => {
    const ac = new AbortController();
    fetch(`/api/hub/conversations/${encodeURIComponent(tid)}/messages/${encodeURIComponent(mid)}/debug`, {
      signal: ac.signal,
    })
      .then(async (r) => {
        const body = await r.json();
        if (!r.ok) throw new Error(body.error ?? `HTTP ${r.status}`);
        setData(body);
      })
      .catch((e) => {
        if (!ac.signal.aborted) setError(e instanceof Error ? e.message : String(e));
      });
    return () => ac.abort();
  }, [tid, mid]);

  if (error)
    return (
      <p role="alert" className="text-danger text-sm">
        读取失败：{error}
      </p>
    );
  if (!data)
    return (
      <p className="text-ink-secondary flex items-center gap-2 text-sm">
        <LoaderCircle className="size-4 animate-spin" />
        正在读取运行记录…
      </p>
    );
  return <Body d={data} />;
}

export function DebugButton({ messageId }: { messageId?: string }) {
  const [threadId] = useQueryState("threadId");
  const [open, setOpen] = useState(false);
  if (!threadId || !messageId) return null;
  return (
    <DialogPrimitive.Root open={open} onOpenChange={setOpen}>
      <TooltipIconButton
        tooltip="运行记录"
        variant="ghost"
        data-testid="debug-button"
        onClick={() => setOpen(true)}
      >
        <Bug />
      </TooltipIconButton>
      <DialogPrimitive.Portal>
        <DialogPrimitive.Overlay className="data-[state=open]:animate-in data-[state=open]:fade-in-0 fixed inset-0 z-50 bg-black/50" />
        <DialogPrimitive.Content
          data-testid="debug-dialog"
          aria-describedby={undefined}
          className="bg-app text-ink ring-ink/10 shadow-float fixed top-1/2 left-1/2 z-50 flex h-[88vh] w-[min(60rem,94vw)] -translate-x-1/2 -translate-y-1/2 flex-col overflow-hidden rounded-2xl ring-[0.5px] outline-none"
        >
          <div className="border-edge flex shrink-0 items-center justify-between border-b-[0.5px] px-5 py-3">
            <DialogPrimitive.Title className="text-sm font-semibold">运行记录 · 这条消息所属的一轮（原始数据）</DialogPrimitive.Title>
            <DialogPrimitive.Close className="text-ink-secondary hover:text-ink rounded-md p-1">
              <XIcon className="size-4" />
              <span className="sr-only">关闭</span>
            </DialogPrimitive.Close>
          </div>
          <div className="flex min-h-0 flex-1 flex-col gap-6 overflow-y-auto px-5 py-4">
            <Loader tid={threadId} mid={messageId} />
          </div>
        </DialogPrimitive.Content>
      </DialogPrimitive.Portal>
    </DialogPrimitive.Root>
  );
}
