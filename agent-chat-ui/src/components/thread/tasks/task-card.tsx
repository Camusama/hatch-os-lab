import { useState } from "react";
import { type HubTask, isFinished, type TaskStatus } from "@/lib/api/hub";
import {
  kindLabel,
  plainResult,
  plainStep,
  taskTitle,
} from "@/lib/plain-words";
import { stripMarkdown } from "@/lib/strip-markdown";
import { cn } from "@/lib/utils";
import { TaskProgress } from "./task-progress";

const STATUS_LABEL: Record<TaskStatus, string> = {
  queued: "排队中",
  working: "进行中",
  waiting_user: "等你处理",
  done: "已完成",
  failed: "失败",
};
const STATUS_STYLE: Record<TaskStatus, string> = {
  queued: "bg-ink/[0.07] text-ink-secondary",
  working: "bg-brand/15 text-brand",
  waiting_user: "bg-warning/15 text-warning",
  done: "bg-success/15 text-success",
  failed: "bg-danger/15 text-danger",
};

export function TaskCard({
  task,
  conversationName,
}: {
  task: HubTask;
  conversationName: string;
}) {
  const finished = isFinished(task.status);
  // 在跑的任务默认展开，直接看到逐步记录；手动点过以后听用户的
  const [toggled, setToggled] = useState<boolean | null>(null);
  const open = toggled ?? !finished;
  return (
    <div
      data-testid={`task-${task.id}`}
      data-status={task.status}
      className="bg-card ring-ink/10 min-w-0 rounded-xl p-3 text-[13px] leading-[19px] ring-[0.5px]"
    >
      <div className="mb-1.5 flex items-center gap-2">
        <span
          data-testid={`task-status-${task.id}`}
          className={cn(
            "rounded-full px-2 py-0.5 text-[11px] leading-4 font-medium",
            STATUS_STYLE[task.status],
          )}
        >
          {STATUS_LABEL[task.status]}
        </span>
        <span className="text-ink-tertiary text-[11px]">
          {kindLabel(task.kind)}
        </span>
        <span
          data-testid={`task-conv-${task.id}`}
          className="text-ink-tertiary ml-auto max-w-[40%] truncate text-[11px]"
          title="所属对话"
        >
          {conversationName}
        </span>
      </div>
      <button
        className="w-full text-left"
        onClick={() => setToggled(!open)}
      >
        <div
          className={cn(
            "text-ink text-[14px] leading-5 font-medium break-words",
            !open && "line-clamp-2",
          )}
        >
          {taskTitle(task.kind, task.title)}
        </div>
      </button>
      {!open && !finished && task.progress && (
        <div className="text-ink-tertiary mt-1 text-xs">
          {plainStep(task.progress)}
        </div>
      )}
      {open && <TaskProgress task={task} />}
      {finished && task.result && (
        <div
          className={cn(
            "bg-ink/[0.04] text-ink-secondary mt-2 rounded-lg p-2.5 text-xs leading-[18px] break-words whitespace-pre-wrap",
            !open && "line-clamp-4",
          )}
        >
          {open
            ? plainResult(task.result)
            : stripMarkdown(plainResult(task.result))}
        </div>
      )}
    </div>
  );
}
