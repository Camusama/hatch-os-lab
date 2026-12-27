"use client";

import { useState } from "react";
import { useQueryState } from "nuqs";
import { cn } from "@/lib/utils";
import { useHub, HubTask, TaskStatus } from "@/providers/Hub";

const LABEL: Record<TaskStatus, string> = {
  queued: "排队中",
  working: "进行中",
  waiting_user: "等你处理",
  done: "已完成",
  failed: "失败",
};
const STYLE: Record<TaskStatus, string> = {
  queued: "bg-muted text-muted-foreground",
  working: "bg-blue-500/15 text-blue-700 dark:text-blue-300",
  waiting_user: "bg-amber-500/15 text-amber-700 dark:text-amber-300",
  done: "bg-green-500/15 text-green-700 dark:text-green-300",
  failed: "bg-red-500/15 text-red-700 dark:text-red-300",
};
const KIND: Record<string, string> = {
  subconversation: "子对话",
  peer: "peer",
  fork: "fork",
  worker: "worker",
};

function TaskCard({ t, convName }: { t: HubTask; convName: string }) {
  const [open, setOpen] = useState(false);
  const [events, setEvents] = useState<{ status: TaskStatus; note: string | null; at: string }[] | null>(null);
  const [, setThreadId] = useQueryState("threadId");
  const toggle = async () => {
    const next = !open;
    setOpen(next);
    if (next) {
      const r = await fetch(`/api/hub/tasks/${t.id}/events`, { cache: "no-store" });
      if (r.ok) setEvents((await r.json()).events);
    }
  };
  return (
    <div
      data-testid={`task-${t.id}`}
      data-status={t.status}
      className="rounded-lg border bg-card p-3 text-sm shadow-xs"
    >
      <div className="mb-1 flex items-center gap-2">
        <span
          data-testid={`task-status-${t.id}`}
          className={cn("rounded-full px-2 py-0.5 text-xs font-medium", STYLE[t.status])}
        >
          {LABEL[t.status]}
        </span>
        <span className="text-xs text-muted-foreground">{KIND[t.kind] ?? t.kind}</span>
        <button
          className="ml-auto text-xs text-muted-foreground hover:underline"
          onClick={() => t.conversation_id && setThreadId(t.conversation_id)}
          title="切到派出它的对话"
        >
          {convName}
        </button>
      </div>
      <button className="w-full text-left" onClick={toggle}>
        <div className={cn("break-words", !open && "line-clamp-2")}>{t.title}</div>
      </button>
      {t.status !== "done" && t.status !== "failed" && t.progress && (
        <div className="mt-1 text-xs text-muted-foreground">{t.progress}</div>
      )}
      {(t.status === "done" || t.status === "failed") && t.result && (
        <div
          className={cn(
            "mt-1 rounded bg-muted/50 p-2 text-xs whitespace-pre-wrap",
            !open && "line-clamp-4",
          )}
        >
          {t.result}
        </div>
      )}
      {open && events && (
        <ol className="mt-2 space-y-0.5 border-l pl-2 text-xs text-muted-foreground">
          {events.map((e, i) => (
            <li key={i}>
              {new Date(e.at).toLocaleTimeString()} · {LABEL[e.status]}
              {e.note ? ` · ${e.note}` : ""}
            </li>
          ))}
        </ol>
      )}
    </div>
  );
}

/** 右栏：所有派出去的任务，状态实时变化，完成后带结果。 */
export function TaskPanel() {
  const { tasks, main, sides, live } = useHub();
  const name = (id: string | null) =>
    !id ? "—" : id === main?.thread_id ? "主对话" : (sides.find((s) => s.thread_id === id)?.title ?? "侧聊");
  const active = tasks.filter((t) => ["queued", "working", "waiting_user"].includes(t.status));
  const finished = tasks.filter((t) => t.status === "done" || t.status === "failed");
  return (
    <aside
      data-testid="task-panel"
      className="hidden h-screen w-[320px] shrink-0 flex-col border-l bg-background xl:flex"
    >
      <div className="flex items-center justify-between border-b px-4 py-3">
        <h2 className="text-sm font-semibold">任务</h2>
        <span className="flex items-center gap-1 text-xs text-muted-foreground">
          <span className={cn("size-2 rounded-full", live ? "bg-green-500" : "bg-muted-foreground/40")} />
          {live ? "实时" : "重连中"}
        </span>
      </div>
      <div className="flex-1 space-y-4 overflow-y-auto p-3">
        {tasks.length === 0 && (
          <div className="text-sm text-muted-foreground">
            还没有派出去的任务。让 agent 派个子对话、问 peer 或 fork 沙箱，这里会实时出现。
          </div>
        )}
        {active.length > 0 && (
          <section className="space-y-2">
            <div className="text-xs font-semibold text-muted-foreground">进行中 · {active.length}</div>
            {active.map((t) => <TaskCard key={t.id} t={t} convName={name(t.conversation_id)} />)}
          </section>
        )}
        {finished.length > 0 && (
          <section className="space-y-2">
            <div className="text-xs font-semibold text-muted-foreground">已结束 · {finished.length}</div>
            {finished.map((t) => <TaskCard key={t.id} t={t} convName={name(t.conversation_id)} />)}
          </section>
        )}
      </div>
    </aside>
  );
}
