"use client";

import { useQueryState } from "nuqs";
import { useRememberedScroll } from "@/hooks/use-remembered-scroll";
import { type HubTask, isFinished } from "@/lib/api/hub";
import { cn } from "@/lib/utils";
import { useHub } from "@/providers/hub";
import { ArchStatus } from "@/components/thread/arch/arch-status";
import { COLUMN, drawerStyle } from "@/components/thread/side-drawer";
import { CloseDrawerButton } from "@/components/thread/side-drawer-buttons";
import { DispatchInfo } from "./dispatch-info";
import { TaskCard } from "./task-card";

/** 右栏：只显示当前对话派出的任务（任务名 / 真实状态 / 所属对话），状态实时变化，完成后带结果。1280 以下是抽屉。 */
export function TaskPanel({
  open,
  onClose,
}: {
  open: boolean;
  onClose: () => void;
}) {
  const { tasks: allTasks, main, routines, sides, live } = useHub();
  const [threadId] = useQueryState("threadId");
  const conversationName = (id: string | null) => {
    if (!id) return "—";
    if (id === main?.thread_id) return "主对话";
    return (
      [...routines, ...sides].find((c) => c.thread_id === id)?.title ?? "侧聊"
    );
  };
  const tasks = allTasks.filter(
    (t) => !!threadId && t.conversation_id === threadId,
  );
  const active = tasks.filter((t) => !isFinished(t.status));
  const finished = tasks.filter((t) => isFinished(t.status));

  const scrollRef = useRememberedScroll(threadId ? `panel:${threadId}` : null, {
    empty: tasks.length === 0,
    loaded: live,
  });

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
      <CloseDrawerButton
        side="right"
        placement="absolute top-2 right-2.5"
        onClose={onClose}
      />
      <ArchStatus threadId={threadId} />
      <TasksHeader live={live} />
      <div
        ref={scrollRef}
        data-testid="task-panel-scroll"
        className="min-h-0 flex-1 [scrollbar-gutter:stable] space-y-4 overflow-y-auto overscroll-contain px-3 pt-1 pb-4"
      >
        {tasks.length === 0 && (
          <div className="text-ink-tertiary text-[13px] leading-5">
            这条对话还没有派出去的任务。要动手的活会自动派出去，在这里实时显示每一步。
          </div>
        )}
        <TaskGroup
          title="进行中"
          tasks={active}
          nameOf={conversationName}
        />
        <TaskGroup
          title="已结束"
          tasks={finished}
          nameOf={conversationName}
        />
      </div>
    </aside>
  );
}

/** 标题、通信说明图标、实时灯 */
function TasksHeader({ live }: { live: boolean }) {
  return (
    <div className="flex h-[52px] shrink-0 items-center justify-between px-4">
      <div className="flex items-center gap-1.5">
        <h2 className="text-[15px] font-medium">任务</h2>
        <DispatchInfo />
      </div>
      <span className="text-ink-tertiary flex items-center gap-1.5 text-xs">
        <span
          className={cn(
            "size-2 rounded-full",
            live ? "bg-success" : "bg-ink-tertiary/50",
          )}
        />
        {live ? "实时" : "重连中"}
      </span>
    </div>
  );
}

function TaskGroup({
  title,
  tasks,
  nameOf,
}: {
  title: string;
  tasks: HubTask[];
  nameOf: (conversationId: string | null) => string;
}) {
  if (tasks.length === 0) return null;
  return (
    <section className="space-y-2">
      <div className="text-ink-tertiary px-1 text-[12px]">
        {title} · {tasks.length}
      </div>
      {tasks.map((t) => (
        <TaskCard
          key={t.id}
          task={t}
          conversationName={nameOf(t.conversation_id)}
        />
      ))}
    </section>
  );
}
