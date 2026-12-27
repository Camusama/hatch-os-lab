"use client";

import { useQueryState } from "nuqs";
import { MessageSquare, Plus, Star } from "lucide-react";
import { cn } from "@/lib/utils";
import { useHub, HubTask } from "@/providers/Hub";

const ACTIVE: HubTask["status"][] = ["queued", "working", "waiting_user"];

/** 左栏：主对话在最上面，侧聊在它下面，+ 新建侧聊（从主对话分支）。 */
export function ConversationRail() {
  const { main, sides, tasks, createSide } = useHub();
  const [threadId, setThreadId] = useQueryState("threadId");

  const badge = (tid: string) => {
    const mine = tasks.filter((t) => t.conversation_id === tid);
    const waiting = mine.filter((t) => t.status === "waiting_user").length;
    const running = mine.filter((t) => ACTIVE.includes(t.status)).length;
    if (!running) return null;
    return (
      <span
        data-testid={`rail-badge-${tid}`}
        className={cn(
          "ml-auto rounded-full px-1.5 text-xs",
          waiting ? "bg-amber-100 text-amber-800" : "bg-blue-100 text-blue-800",
        )}
      >
        {running}
      </span>
    );
  };

  const item = (c: { thread_id: string; title: string }, icon: React.ReactNode, testid: string) => (
    <button
      key={c.thread_id}
      data-testid={testid}
      onClick={() => setThreadId(c.thread_id)}
      className={cn(
        "flex w-full items-center gap-2 rounded-md px-3 py-2 text-left text-sm hover:bg-accent",
        threadId === c.thread_id && "bg-accent font-medium",
      )}
    >
      {icon}
      <span className="truncate">{c.title}</span>
      {badge(c.thread_id)}
    </button>
  );

  return (
    <aside
      data-testid="conversation-rail"
      className="hidden h-screen w-[220px] shrink-0 flex-col gap-1 border-r bg-background p-2 lg:flex"
    >
      <div className="px-3 pt-2 pb-1 text-xs font-semibold tracking-wide text-muted-foreground">
        主对话
      </div>
      {main ? item(main, <Star className="size-4 shrink-0" />, "rail-main") : (
        <div className="px-3 py-2 text-sm text-muted-foreground">加载中…</div>
      )}
      <div className="mt-3 flex items-center justify-between px-3 pb-1">
        <span className="text-xs font-semibold tracking-wide text-muted-foreground">
          侧聊
        </span>
        <button
          data-testid="rail-add-side"
          title="从主对话分出一条侧聊"
          onClick={() => void createSide()}
          className="rounded p-1 hover:bg-accent"
        >
          <Plus className="size-4" />
        </button>
      </div>
      <div className="flex flex-1 flex-col gap-1 overflow-y-auto">
        {sides.length === 0 && (
          <div className="px-3 py-1 text-xs text-muted-foreground">
            还没有侧聊，点 + 新建
          </div>
        )}
        {sides.map((s) =>
          item(s, <MessageSquare className="size-4 shrink-0" />, `rail-side-${s.thread_id}`),
        )}
      </div>
    </aside>
  );
}
