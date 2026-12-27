"use client";

import { useQueryState } from "nuqs";
import { useState } from "react";
import { MessageSquare, Plus, Star, Trash2 } from "lucide-react";
import { cn } from "@/lib/utils";
import { useHub, HubTask } from "@/providers/Hub";

const ACTIVE: HubTask["status"][] = ["queued", "working", "waiting_user"];

/** 左栏：主对话在最上面，侧聊在它下面，+ 新建一条空白侧聊；侧聊可删除（主对话不可删）。 */
export function ConversationRail() {
  const { main, sides, tasks, createSide, deleteSide, pendingSideId } = useHub();
  const [confirming, setConfirming] = useState<string | null>(null);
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
          waiting ? "bg-amber-500/15 text-amber-700 dark:text-amber-300" : "bg-blue-500/15 text-blue-700 dark:text-blue-300",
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
      onClick={() => c.thread_id !== pendingSideId && setThreadId(c.thread_id)}
      className={cn(
        "flex w-full items-center gap-2 rounded-md px-3 py-2 text-left text-sm hover:bg-accent",
        (threadId === c.thread_id || pendingSideId === c.thread_id) && "bg-accent font-medium",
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
          title="新建一条空白侧聊"
          onClick={() => void createSide()}
          className="rounded p-1 hover:bg-accent"
        >
          <Plus className="size-4" />
        </button>
      </div>
      <div className="flex min-h-0 flex-1 flex-col gap-1 overflow-y-auto overscroll-contain [&::-webkit-scrollbar]:w-1.5 [&::-webkit-scrollbar-thumb]:rounded-full [&::-webkit-scrollbar-thumb]:bg-muted-foreground/30 [&::-webkit-scrollbar-track]:bg-transparent">
        {sides.length === 0 && (
          <div className="px-3 py-1 text-xs text-muted-foreground">
            还没有侧聊，点 + 新建
          </div>
        )}
        {sides.map((s) => (
          <div key={s.thread_id} className="group relative">
            {item(s, <MessageSquare className="size-4 shrink-0" />, `rail-side-${s.thread_id}`)}
            {s.thread_id === pendingSideId ? null : confirming === s.thread_id ? (
              <div
                data-testid={`rail-confirm-${s.thread_id}`}
                className="absolute inset-0 flex items-center justify-end gap-1 rounded-md bg-background px-2 text-xs"
              >
                <span className="mr-auto pl-1 text-muted-foreground">删除？</span>
                <button
                  data-testid={`rail-delete-yes-${s.thread_id}`}
                  className="rounded bg-red-600 px-2 py-0.5 text-white hover:bg-red-700"
                  onClick={async () => {
                    setConfirming(null);
                    await deleteSide(s.thread_id);
                  }}
                >
                  删除
                </button>
                <button
                  data-testid={`rail-delete-no-${s.thread_id}`}
                  className="rounded px-2 py-0.5 hover:bg-accent"
                  onClick={() => setConfirming(null)}
                >
                  取消
                </button>
              </div>
            ) : (
              <button
                data-testid={`rail-delete-${s.thread_id}`}
                title="删除这条侧聊"
                onClick={() => setConfirming(s.thread_id)}
                className="absolute top-1/2 right-2 -translate-y-1/2 rounded p-1 opacity-0 hover:bg-background group-hover:opacity-100 focus:opacity-100"
              >
                <Trash2 className="size-3.5" />
              </button>
            )}
          </div>
        ))}
      </div>
    </aside>
  );
}
