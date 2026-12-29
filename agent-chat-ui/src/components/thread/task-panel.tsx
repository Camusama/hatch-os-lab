"use client";

import { useEffect, useLayoutEffect, useRef, useState } from "react";
import { useQueryState } from "nuqs";
import { XIcon } from "lucide-react";
import { cn } from "@/lib/utils";
import { useHub, HubTask, TaskStatus } from "@/providers/Hub";
import { approvalContent, approvalReason, kindLabel, plainResult, plainStep, taskTitle, toolLabel } from "@/lib/plain-words";
import { ArchStatus } from "./arch-status";
import { COLUMN, drawerStyle } from "./side-drawer";
import { getScroll, saveScroll, restoreTop, isAtBottomEl } from "@/lib/scroll-memory";

/** 预览用纯文本：剥掉常见 markdown 标记符号（不做富文本渲染）。 */
function stripMarkdown(s: string): string {
  return s
    .replace(/```[a-zA-Z0-9_-]*\n?/g, "")
    .replace(/^\s{0,3}#{1,6}\s+/gm, "")
    .replace(/^\s{0,3}>\s?/gm, "")
    .replace(/^\s*[-*+]\s+/gm, "• ")
    .replace(/!?\[([^\]]*)\]\(([^)]*)\)/g, "$1")
    .replace(/(\*\*|__)(.*?)\1/g, "$2")
    .replace(/(\*|_)(?=\S)(.*?\S)\1/g, "$2")
    .replace(/~~(.*?)~~/g, "$1")
    .replace(/`([^`]*)`/g, "$1")
    .replace(/^\s*([-*_]){3,}\s*$/gm, "")
    .replace(/\n{3,}/g, "\n\n")
    .trim();
}

const LABEL: Record<TaskStatus, string> = {
  queued: "排队中",
  working: "进行中",
  waiting_user: "等你处理",
  done: "已完成",
  failed: "失败",
};
const STYLE: Record<TaskStatus, string> = {
  queued: "bg-ink/[0.07] text-ink-secondary",
  working: "bg-brand/15 text-brand",
  waiting_user: "bg-warning/15 text-warning",
  done: "bg-success/15 text-success",
  failed: "bg-danger/15 text-danger",
};

type Approval = { interrupt_id: string; value: Record<string, unknown> | null };

type Progress = {
  task_id: string;
  status: TaskStatus;
  started_at: string;
  finished_at: string | null;
  now: string;
  round: number;
  step: number | null;
  step_limit: number | null;
  current: string | null;
  source: "loop_events" | "task_events";
  approval: Approval | null;
  steps: { at: string; kind: string; step: number | null; label: string; command?: string | null }[];
};

const fmtDur = (ms: number) => {
  const s = Math.max(0, Math.round(ms / 1000));
  return s < 60 ? `${s} 秒` : `${Math.floor(s / 60)} 分 ${s % 60} 秒`;
};

/** 子对话停在审批卡上时，在面板里直接批：批完它从原处继续。 */
function TaskApproval({ taskId, a, onDone }: { taskId: string; a: Approval; onDone: () => void }) {
  const [busy, setBusy] = useState(false);
  const [err, setErr] = useState("");
  const decide = async (decision: "approve" | "reject") => {
    setBusy(true);
    setErr("");
    try {
      const r = await fetch(`/api/hub/tasks/${taskId}/approval`, {
        method: "POST",
        headers: { "content-type": "application/json" },
        body: JSON.stringify({ interrupt_id: a.interrupt_id, decision }),
      });
      if (!r.ok) throw new Error((await r.json().catch(() => null))?.error ?? `HTTP ${r.status}`);
    } catch (e) {
      setErr(String((e as Error).message));
      setBusy(false);
    }
    onDone();
  };
  const v = a.value ?? {};
  return (
    <div data-testid={`task-approval-${taskId}`} className="bg-warning/10 mt-2 space-y-1.5 rounded-lg p-2.5 text-xs">
      <div className="font-medium">需要你批准：{toolLabel(v.action as string)}</div>
      <pre className="max-h-40 overflow-y-auto font-mono break-all whitespace-pre-wrap">{approvalContent(v.action, v.content)}</pre>
      {!!v.reason && <div className="text-ink-tertiary">{approvalReason(v.reason)}</div>}
      {err && <div className="text-danger">{err}</div>}
      <div className="flex gap-2 pt-0.5">
        <button disabled={busy} onClick={() => void decide("approve")} className="bg-ink text-app rounded-md px-2.5 py-1 disabled:opacity-40">
          批准
        </button>
        <button disabled={busy} onClick={() => void decide("reject")} className="ring-ink/20 rounded-md px-2.5 py-1 ring-[0.5px] disabled:opacity-40">
          拒绝
        </button>
      </div>
    </div>
  );
}

/** 任务详情：第几步、当前在做什么、已耗时 + 步骤时间线——全部来自后端 /hub/tasks/{id}/progress。 */
function TaskProgress({ t }: { t: HubTask }) {
  const [p, setP] = useState<Progress | null>(null);
  const [err, setErr] = useState(false);
  const [skew, setSkew] = useState(0); // 服务端时钟 - 本机时钟
  const [, tick] = useState(0);
  const [again, setAgain] = useState(0);
  const terminal = t.status === "done" || t.status === "failed";

  useEffect(() => {
    let off = false;
    let timer: ReturnType<typeof setTimeout> | undefined;
    const load = async () => {
      try {
        const r = await fetch(`/api/hub/tasks/${t.id}/progress`, { cache: "no-store" });
        if (!r.ok) throw new Error(String(r.status));
        const j = (await r.json()) as Progress;
        if (off) return;
        setP(j);
        setErr(false);
        setSkew(new Date(j.now).getTime() - Date.now());
      } catch {
        if (!off) setErr(true);
      }
      if (!off && !terminal) timer = setTimeout(load, 2000);
    };
    void load();
    return () => {
      off = true;
      if (timer) clearTimeout(timer);
    };
    // 状态变化时重取一次（比如刚变成已完成）
  }, [t.id, t.status, terminal, again]);

  useEffect(() => {
    if (terminal) return;
    const i = setInterval(() => tick((n) => n + 1), 1000);
    return () => clearInterval(i);
  }, [terminal]);

  if (err && !p) return <div className="text-danger mt-2 text-xs">进度读取失败</div>;
  if (!p) return <div className="text-ink-tertiary mt-2 text-xs">读取进度…</div>;

  const start = new Date(p.started_at).getTime();
  const end = p.finished_at ? new Date(p.finished_at).getTime() : Date.now() + skew;
  const stepText =
    p.source === "loop_events" && p.round > 0
      ? `第 ${p.round} 步` +
        (p.step != null && p.step_limit ? ` · 已用 ${p.step}/${p.step_limit} 步` : "")
      : "暂无逐步记录";
  return (
    <div data-testid={`task-progress-${t.id}`} className="bg-ink/[0.04] mt-2 space-y-1 rounded-lg p-2.5 text-xs">
      <div className="flex justify-between gap-2">
        <span data-testid="task-step" className="font-medium">{stepText}</span>
        <span data-testid="task-elapsed" className="text-ink-tertiary shrink-0">
          {terminal ? "用时" : "已耗时"} {fmtDur(end - start)}
        </span>
      </div>
      <div data-testid="task-current" className="text-ink-secondary break-words">
        {terminal ? "" : "当前："}
        {p.current ? plainStep(p.current) : "暂无"}
      </div>
      {p.approval && (
        <TaskApproval
          key={p.approval.interrupt_id}
          taskId={t.id}
          a={p.approval}
          onDone={() => setAgain((n) => n + 1)}
        />
      )}
      {p.steps.length > 0 && (
        <ol className="text-ink-secondary border-edge mt-1.5 max-h-48 space-y-1 overflow-y-auto overscroll-contain border-l-[0.5px] pl-2.5">
          {p.steps.map((e, i) => (
            <li key={i} className="break-words whitespace-pre-wrap">
              +{fmtDur(new Date(e.at).getTime() - start)} · {e.command ? `运行命令：${e.command}` : plainStep(e.label)}
            </li>
          ))}
        </ol>
      )}
    </div>
  );
}

function TaskCard({ t, convName }: { t: HubTask; convName: string }) {
  // 在跑的任务默认展开，直接看到逐步记录；手动点过以后听用户的
  const [toggled, setOpen] = useState<boolean | null>(null);
  const open = toggled ?? (t.status !== "done" && t.status !== "failed");
  return (
    <div
      data-testid={`task-${t.id}`}
      data-status={t.status}
      className="bg-card min-w-0 rounded-xl p-3 text-[13px] leading-[19px] ring-[0.5px] ring-ink/10"
    >
      <div className="mb-1.5 flex items-center gap-2">
        <span
          data-testid={`task-status-${t.id}`}
          className={cn("rounded-full px-2 py-0.5 text-[11px] leading-4 font-medium", STYLE[t.status])}
        >
          {LABEL[t.status]}
        </span>
        <span className="text-ink-tertiary text-[11px]">{kindLabel(t.kind)}</span>
        <span
          data-testid={`task-conv-${t.id}`}
          className="text-ink-tertiary ml-auto max-w-[40%] truncate text-[11px]"
          title="所属对话"
        >
          {convName}
        </span>
      </div>
      <button className="w-full text-left" onClick={() => setOpen(!open)}>
        <div className={cn("text-ink text-[14px] leading-5 font-medium break-words", !open && "line-clamp-2")}>{taskTitle(t.kind, t.title)}</div>
      </button>
      {!open && t.status !== "done" && t.status !== "failed" && t.progress && (
        <div className="text-ink-tertiary mt-1 text-xs">{plainStep(t.progress)}</div>
      )}
      {open && <TaskProgress t={t} />}
      {(t.status === "done" || t.status === "failed") && t.result && (
        <div
          className={cn(
            "bg-ink/[0.04] text-ink-secondary mt-2 rounded-lg p-2.5 text-xs leading-[18px] whitespace-pre-wrap break-words",
            !open && "line-clamp-4",
          )}
        >
          {open ? plainResult(t.result) : stripMarkdown(plainResult(t.result))}
        </div>
      )}
    </div>
  );
}

/** 右栏：只显示当前对话派出的任务（任务名 / 真实状态 / 所属对话），状态实时变化，完成后带结果。1280 以下是抽屉。 */
export function TaskPanel({ open, onClose }: { open: boolean; onClose: () => void }) {
  const { tasks: allTasks, main, routines, sides, live } = useHub();
  const [threadId] = useQueryState("threadId");
  const name = (id: string | null) =>
    !id ? "—" : id === main?.thread_id ? "主对话" : ([...routines, ...sides].find((s) => s.thread_id === id)?.title ?? "侧聊");
  const tasks = allTasks.filter((t) => !!threadId && t.conversation_id === threadId);
  const active = tasks.filter((t) => ["queued", "working", "waiting_user"].includes(t.status));
  const finished = tasks.filter((t) => t.status === "done" || t.status === "failed");

  // 滚动位置按对话各记一份：切走再回来恢复到离开处
  const scRef = useRef<HTMLDivElement>(null);
  const activeKey = useRef<string | null>(null);
  const key = threadId ? `panel:${threadId}` : null;
  useLayoutEffect(() => {
    const el = scRef.current;
    activeKey.current = null;
    if (!el || !key) return;
    const saved = getScroll(key);
    if (!saved || tasks.length === 0) {
      el.scrollTop = 0;
      if (tasks.length > 0 || live) activeKey.current = key;
      return;
    }
    restoreTop(el, saved.top, () => (activeKey.current = key));
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [key, tasks.length === 0]);
  useEffect(() => {
    const el = scRef.current;
    if (!el) return;
    const on = () => {
      if (activeKey.current) saveScroll(activeKey.current, { top: el.scrollTop, atBottom: isAtBottomEl(el) });
    };
    el.addEventListener("scroll", on, { passive: true });
    return () => el.removeEventListener("scroll", on);
  }, []);

  return (
    <aside
      data-testid="task-panel"
      style={drawerStyle("right", open)}
      className={cn(
        "bg-panel border-edge shadow-float animate-in slide-in-from-right min-h-0 flex-col overflow-hidden border-l-[0.5px] duration-200",
        COLUMN,
        "xl:w-[320px]!",
      )}
    >
      <button
        type="button"
        data-drawer-close="right"
        aria-label="关闭右侧栏"
        title="关闭右侧栏"
        onClick={onClose}
        className="text-ink-secondary hover:bg-menu-hover hover:text-ink absolute top-2 right-2.5 flex size-9 items-center justify-center rounded-lg xl:hidden"
      >
        <XIcon className="size-[18px]" />
      </button>
      <ArchStatus />
      <div className="flex h-[52px] shrink-0 items-center justify-between px-4">
        <h2 className="text-[15px] font-medium">任务</h2>
        <span className="text-ink-tertiary flex items-center gap-1.5 text-xs">
          <span className={cn("size-2 rounded-full", live ? "bg-success" : "bg-ink-tertiary/50")} />
          {live ? "实时" : "重连中"}
        </span>
      </div>
      <div
        ref={scRef}
        data-testid="task-panel-scroll"
        className="min-h-0 flex-1 space-y-4 overflow-y-auto overscroll-contain px-3 pt-1 pb-4 [scrollbar-gutter:stable]"
      >
        {tasks.length === 0 && (
          <div className="text-ink-tertiary text-[13px] leading-5">
            这条对话还没有派出去的任务。要动手的活会自动派出去，在这里实时显示每一步。
          </div>
        )}
        {active.length > 0 && (
          <section className="space-y-2">
            <div className="text-ink-tertiary px-1 text-[12px]">进行中 · {active.length}</div>
            {active.map((t) => <TaskCard key={t.id} t={t} convName={name(t.conversation_id)} />)}
          </section>
        )}
        {finished.length > 0 && (
          <section className="space-y-2">
            <div className="text-ink-tertiary px-1 text-[12px]">已结束 · {finished.length}</div>
            {finished.map((t) => <TaskCard key={t.id} t={t} convName={name(t.conversation_id)} />)}
          </section>
        )}
      </div>
    </aside>
  );
}
