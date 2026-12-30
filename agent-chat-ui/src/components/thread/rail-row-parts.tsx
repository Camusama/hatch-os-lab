"use client";

/** 左栏每一行右边的东西：正在运行 / 有未读、没结束的任务数、改名和删除。 */
import { useRef, useState } from "react";
import { Pencil, Trash2 } from "lucide-react";
import { isFinished } from "@/lib/api/hub";
import { cn } from "@/lib/utils";
import { useHub } from "@/providers/hub";
import { useUnread } from "./use-unread";

/** 正在回复的转圈；有没看过的新内容时一个点。打开着的那条不标未读。 */
export function ActivityMark({ threadId }: { threadId: string }) {
  const { running } = useHub();
  const unread = useUnread(threadId);
  if (running.includes(threadId))
    return (
      <span
        data-testid={`rail-running-${threadId}`}
        title="正在运行"
        aria-label="正在运行"
        className="border-brand size-3 shrink-0 animate-spin rounded-full border-[1.5px] border-t-transparent"
      />
    );
  if (!unread) return null;
  return (
    <span
      data-testid={`rail-unread-${threadId}`}
      title="有未读"
      aria-label="有未读"
      className="bg-brand size-2 shrink-0 rounded-full"
    />
  );
}

export function RenameButton({ id, onClick }: { id: string; onClick: () => void }) {
  return (
    <button
      data-testid={`rail-rename-${id}`}
      title="给这条侧聊改名"
      aria-label="给这条侧聊改名"
      onClick={onClick}
      className={cn(ROW_BUTTON, "right-9 xl:[@media(hover:hover)]:right-8")}
    >
      <Pencil className="size-3.5" />
    </button>
  );
}

/** 原地改名：回车或点别处保存，Esc 不改。 */
export function RenameInput({
  id,
  title,
  onDone,
}: {
  id: string;
  title: string;
  /** 没改、或改成空的，给 null */
  onDone: (title: string | null) => void;
}) {
  const [text, setText] = useState(title);
  const done = useRef(false); // 回车之后输入框消失还会再失焦一次
  const finish = (save: boolean) => {
    if (done.current) return;
    done.current = true;
    const next = text.trim();
    onDone(save && next && next !== title ? next : null);
  };
  return (
    <input
      autoFocus
      data-testid={`rail-rename-input-${id}`}
      aria-label="侧聊的新名字"
      maxLength={80}
      value={text}
      onChange={(e) => setText(e.target.value)}
      onFocus={(e) => e.target.select()}
      onBlur={() => finish(true)}
      onKeyDown={(e) => {
        if (e.nativeEvent.isComposing) return;
        if (e.key === "Enter") finish(true);
        if (e.key === "Escape") finish(false);
      }}
      className="bg-raised text-ink ring-brand h-9 w-full shrink-0 rounded-lg px-2.5 text-[14px] ring-1 outline-none"
    />
  );
}

/** 这条对话派出去、还没结束的任务数；有等主人处理的就变色。 */
export function UnfinishedBadge({ threadId }: { threadId: string }) {
  const { tasks } = useHub();
  const unfinished = tasks.filter(
    (t) => t.conversation_id === threadId && !isFinished(t.status),
  );
  if (unfinished.length === 0) return null;
  const waiting = unfinished.some((t) => t.status === "waiting_user");
  return (
    <span
      data-testid={`rail-badge-${threadId}`}
      className={cn(
        "ml-auto rounded-full px-1.5 text-[11px] leading-[18px] font-medium tabular-nums",
        waiting ? "bg-warning/15 text-warning" : "bg-brand/15 text-brand",
      )}
    >
      {unfinished.length}
    </span>
  );
}

/** 侧聊右边的小按钮：手指够得着，鼠标悬停才显示 */
const ROW_BUTTON =
  "text-ink-tertiary hover:text-ink hover:bg-menu-active absolute top-1/2 flex size-9 -translate-y-1/2 items-center justify-center rounded-md p-1 xl:[@media(hover:hover)]:size-[22px] xl:[@media(hover:hover)]:not-group-hover:not-focus:opacity-0";

/** 侧聊右边的垃圾桶；点了先在原地问一句。 */
export function DeleteSideControl({
  id,
  confirming,
  onAsk,
  onCancel,
  onConfirm,
}: {
  id: string;
  confirming: boolean;
  onAsk: () => void;
  onCancel: () => void;
  onConfirm: () => void;
}) {
  if (!confirming)
    return (
      <button
        data-testid={`rail-delete-${id}`}
        title="删除这条侧聊"
        aria-label="删除这条侧聊"
        onClick={onAsk}
        className={cn(
          ROW_BUTTON,
          "hover:text-danger right-0 xl:[@media(hover:hover)]:right-2",
        )}
      >
        <Trash2 className="size-3.5" />
      </button>
    );
  return (
    <div
      data-testid={`rail-confirm-${id}`}
      className="bg-raised absolute inset-0 flex items-center justify-end gap-1 rounded-lg px-2 text-xs"
    >
      <span className="text-ink-secondary mr-auto pl-1">删除这条侧聊？</span>
      <button
        data-testid={`rail-delete-yes-${id}`}
        className="bg-danger h-8 rounded-md px-3 py-1 text-white hover:opacity-90 xl:[@media(hover:hover)]:h-auto xl:[@media(hover:hover)]:px-2"
        onClick={onConfirm}
      >
        删除
      </button>
      <button
        data-testid={`rail-delete-no-${id}`}
        className="hover:bg-menu-active h-8 rounded-md px-3 py-1 xl:[@media(hover:hover)]:h-auto xl:[@media(hover:hover)]:px-2"
        onClick={onCancel}
      >
        取消
      </button>
    </div>
  );
}
