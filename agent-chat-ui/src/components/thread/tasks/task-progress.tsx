import { useEffect, useState } from "react";
import {
  type HubTask,
  isFinished,
  taskProgress,
  type TaskStatus,
} from "@/lib/api/hub";
import { plainStep } from "@/lib/plain-words";
import { TaskApproval, type TaskApprovalRequest } from "./task-approval";

type Progress = {
  task_id: string;
  status: TaskStatus;
  started_at: string;
  finished_at: string | null;
  /** 服务端此刻的时间，用来校准本机时钟 */
  now: string;
  round: number;
  step: number | null;
  step_limit: number | null;
  current: string | null;
  source: "loop_events" | "task_events";
  approval: TaskApprovalRequest | null;
  steps: {
    at: string;
    kind: string;
    step: number | null;
    label: string;
    command?: string | null;
  }[];
};

const REFRESH_MS = 2000;

const duration = (ms: number) => {
  const s = Math.max(0, Math.round(ms / 1000));
  return s < 60 ? `${s} 秒` : `${Math.floor(s / 60)} 分 ${s % 60} 秒`;
};

/** 任务没结束就每 2 秒重取一次；结束后再取最后一次。 */
function useTaskProgress(task: HubTask) {
  const [progress, setProgress] = useState<Progress | null>(null);
  const [failed, setFailed] = useState(false);
  const [clockSkew, setClockSkew] = useState(0); // 服务端时钟 - 本机时钟
  const [reloads, setReloads] = useState(0);
  const [, redraw] = useState(0);
  const finished = isFinished(task.status);

  useEffect(() => {
    let off = false;
    let timer: ReturnType<typeof setTimeout> | undefined;
    const load = async () => {
      try {
        const next = await taskProgress<Progress>(task.id);
        if (off) return;
        setProgress(next);
        setFailed(false);
        setClockSkew(new Date(next.now).getTime() - Date.now());
      } catch {
        if (!off) setFailed(true);
      }
      if (!off && !finished) timer = setTimeout(load, REFRESH_MS);
    };
    void load();
    return () => {
      off = true;
      if (timer) clearTimeout(timer);
    };
    // 状态变化时重取一次（比如刚变成已完成）
  }, [task.id, task.status, finished, reloads]);

  // 已耗时每秒走一下
  useEffect(() => {
    if (finished) return;
    const timer = setInterval(() => redraw((n) => n + 1), 1000);
    return () => clearInterval(timer);
  }, [finished]);

  return {
    progress,
    failed,
    finished,
    serverNow: () => Date.now() + clockSkew,
    reload: () => setReloads((n) => n + 1),
  };
}

/** 任务详情：第几步、当前在做什么、已耗时、步骤时间线，全部来自后端 /hub/tasks/{id}/progress。 */
export function TaskProgress({ task }: { task: HubTask }) {
  const { progress, failed, finished, serverNow, reload } =
    useTaskProgress(task);

  if (failed && !progress)
    return <div className="text-danger mt-2 text-xs">进度读取失败</div>;
  if (!progress)
    return <div className="text-ink-tertiary mt-2 text-xs">读取进度…</div>;

  const startedAt = new Date(progress.started_at).getTime();
  const endedAt = progress.finished_at
    ? new Date(progress.finished_at).getTime()
    : serverNow();
  const stepText =
    progress.source === "loop_events" && progress.round > 0
      ? `第 ${progress.round} 步` +
        (progress.step != null && progress.step_limit
          ? ` · 已用 ${progress.step}/${progress.step_limit} 步`
          : "")
      : "暂无逐步记录";
  return (
    <div
      data-testid={`task-progress-${task.id}`}
      className="bg-ink/[0.04] mt-2 space-y-1 rounded-lg p-2.5 text-xs"
    >
      <div className="flex justify-between gap-2">
        <span
          data-testid="task-step"
          className="font-medium"
        >
          {stepText}
        </span>
        <span
          data-testid="task-elapsed"
          className="text-ink-tertiary shrink-0"
        >
          {finished ? "用时" : "已耗时"} {duration(endedAt - startedAt)}
        </span>
      </div>
      <div
        data-testid="task-current"
        className="text-ink-secondary break-words"
      >
        {finished ? "" : "当前："}
        {progress.current ? plainStep(progress.current) : "暂无"}
      </div>
      {progress.approval && (
        <TaskApproval
          key={progress.approval.interrupt_id}
          taskId={task.id}
          approval={progress.approval}
          onDone={reload}
        />
      )}
      {progress.steps.length > 0 && (
        <ol className="text-ink-secondary border-edge mt-1.5 max-h-48 space-y-1 overflow-y-auto overscroll-contain border-l-[0.5px] pl-2.5">
          {progress.steps.map((e, i) => (
            <li
              key={i}
              className="break-words whitespace-pre-wrap"
            >
              +{duration(new Date(e.at).getTime() - startedAt)} ·{" "}
              {e.command ? `运行命令：${e.command}` : plainStep(e.label)}
            </li>
          ))}
        </ol>
      )}
    </div>
  );
}
