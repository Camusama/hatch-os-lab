"use client";

import { useQueryState } from "nuqs";
import { useState } from "react";
import { MessageSquare, Plus, Star, Trash2, XIcon } from "lucide-react";
import { cn } from "@/lib/utils";
import { useHub, HubTask } from "@/providers/Hub";
import { SettingsPanel } from "@/components/settings-panel";

const ACTIVE: HubTask["status"][] = ["queued", "working", "waiting_user"];

/** 左栏：主对话在最上面，侧聊在它下面，+ 新建一条空白侧聊；侧聊可删除（主对话不可删）。1280 以下是抽屉。 */
export function ConversationRail({ open, onClose }: { open: boolean; onClose: () => void }) {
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
          "ml-auto rounded-full px-1.5 text-[11px] leading-[18px] font-medium tabular-nums",
          waiting ? "bg-warning/15 text-warning" : "bg-brand/15 text-brand",
        )}
      >
        {running}
      </span>
    );
  };

  const item = (c: { thread_id: string; title: string }, icon: React.ReactNode, testid: string, deletable = false) => (
    <button
      key={c.thread_id}
      data-testid={testid}
      onClick={() => {
        if (c.thread_id === pendingSideId) return;
        setThreadId(c.thread_id);
        onClose();
      }}
      className={cn(
        "flex h-9 w-full items-center gap-2.5 rounded-lg px-2.5 text-left text-[14px] text-ink-secondary transition-colors hover:bg-menu-hover hover:text-ink",
        (threadId === c.thread_id || pendingSideId === c.thread_id) &&
          "bg-raised text-ink hover:bg-raised",
        // 抽屉形态下删除按钮常显，给它让出位置，不压标题和角标
        deletable && "max-xl:pr-12",
      )}
    >
      {icon}
      <span className="min-w-0 flex-1 truncate">{c.title}</span>
      {badge(c.thread_id)}
    </button>
  );

  return (
    <aside
      data-testid="conversation-rail"
      data-sidebar
      className={cn(
        "bg-panel relative flex h-dvh w-[240px] shrink-0 flex-col gap-0.5 border-r-[0.5px] border-edge px-2 pt-3 pb-16",
        "max-xl:shadow-float max-xl:animate-in max-xl:slide-in-from-left max-xl:fixed max-xl:inset-y-0 max-xl:left-0 max-xl:z-40 max-xl:w-[280px] max-xl:max-w-[85vw] max-xl:duration-200",
        !open && "max-xl:hidden",
      )}
    >
      <div className="flex items-center gap-2 px-2.5 pb-3">
        <span className="bg-ink text-app flex size-6 items-center justify-center rounded-md text-[13px] leading-none font-semibold">
          M
        </span>
        <span className="text-[15px] font-semibold tracking-tight">Muse</span>
        <button
          type="button"
          data-drawer-close="left"
          aria-label="关闭左侧栏"
          title="关闭左侧栏"
          onClick={onClose}
          className="text-ink-secondary hover:bg-menu-hover hover:text-ink ml-auto flex size-9 items-center justify-center rounded-lg xl:hidden"
        >
          <XIcon className="size-[18px]" />
        </button>
      </div>
      <div className="px-2.5 pt-1 pb-1 text-[12px] text-ink-tertiary">
        主对话
      </div>
      {main ? item(main, <Star className="size-4 shrink-0" />, "rail-main") : (
        <div className="px-2.5 py-2 text-sm text-ink-tertiary">加载中…</div>
      )}
      <div className="mt-4 flex items-center justify-between px-2.5 pb-1">
        <span className="text-[12px] text-ink-tertiary">侧聊</span>
        <button
          data-testid="rail-add-side"
          title="新建一条空白侧聊"
          onClick={() => {
            void createSide();
            onClose();
          }}
          className="text-ink-tertiary hover:bg-menu-hover hover:text-ink rounded-md p-1 transition-colors"
        >
          <Plus className="size-4" />
        </button>
      </div>
      <div className="flex min-h-0 flex-1 flex-col gap-0.5 overflow-y-auto overscroll-contain">
        {sides.length === 0 && (
          <div className="px-2.5 py-1 text-[13px] text-ink-tertiary">
            还没有侧聊，点 + 新建
          </div>
        )}
        {sides.map((s) => (
          <div key={s.thread_id} className="group relative">
            {item(s, <MessageSquare className="size-4 shrink-0" />, `rail-side-${s.thread_id}`, s.thread_id !== pendingSideId)}
            {s.thread_id === pendingSideId ? null : confirming === s.thread_id ? (
              <div
                data-testid={`rail-confirm-${s.thread_id}`}
                className="bg-raised absolute inset-0 flex items-center justify-end gap-1 rounded-lg px-2 text-xs"
              >
                <span className="text-ink-secondary mr-auto pl-1">删除这条侧聊？</span>
                <button
                  data-testid={`rail-delete-yes-${s.thread_id}`}
                  className="bg-danger rounded-md px-2 py-1 text-white hover:opacity-90 max-xl:h-8 max-xl:px-3"
                  onClick={async () => {
                    setConfirming(null);
                    await deleteSide(s.thread_id);
                  }}
                >
                  删除
                </button>
                <button
                  data-testid={`rail-delete-no-${s.thread_id}`}
                  className="hover:bg-menu-active rounded-md px-2 py-1 max-xl:h-8 max-xl:px-3"
                  onClick={() => setConfirming(null)}
                >
                  取消
                </button>
              </div>
            ) : (
              <button
                data-testid={`rail-delete-${s.thread_id}`}
                title="删除这条侧聊"
                aria-label="删除这条侧聊"
                onClick={() => setConfirming(s.thread_id)}
                className="text-ink-tertiary hover:text-danger hover:bg-menu-active absolute top-1/2 right-2 -translate-y-1/2 rounded-md p-1 opacity-0 group-hover:opacity-100 focus:opacity-100 max-xl:right-0 max-xl:flex max-xl:size-9 max-xl:items-center max-xl:justify-center max-xl:opacity-100"
              >
                <Trash2 className="size-3.5" />
              </button>
            )}
          </div>
        ))}
      </div>
      <SettingsPanel />
    </aside>
  );
}
