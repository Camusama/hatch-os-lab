"use client";

import { useQueryState } from "nuqs";
import { useState } from "react";
import { CalendarClock, MessageSquare, Plus, Star, Trash2 } from "lucide-react";
import { type Conversation, isFinished } from "@/lib/api/hub";
import { cn } from "@/lib/utils";
import { useHub } from "@/providers/hub";
import { SettingsPanel } from "@/components/settings-panel";
import { COLUMN, drawerStyle } from "./side-drawer";
import { CloseDrawerButton } from "./side-drawer-buttons";

/** 左栏：主对话在最上面，下面是定时任务的对话（只读，不可删），再下面是侧聊，+ 新建一条空白侧聊；侧聊可删除（主对话不可删）。1280 以下是抽屉。 */
export function ConversationRail({
  open,
  onClose,
}: {
  open: boolean;
  onClose: () => void;
}) {
  const { main, routines } = useHub();
  return (
    <aside
      data-testid="conversation-rail"
      data-sidebar
      style={drawerStyle("left", open)}
      className={cn(
        "bg-panel shadow-float animate-in slide-in-from-left border-edge flex-col gap-0.5 border-r-[0.5px] px-2 pt-3 pb-16 duration-200",
        COLUMN,
        "xl:w-[240px]!",
      )}
    >
      <div className="flex items-center gap-2 px-2.5 pb-3">
        <span className="bg-ink text-app flex size-6 items-center justify-center rounded-md text-[13px] leading-none font-semibold">
          M
        </span>
        <span className="text-[15px] font-semibold tracking-tight">Muse</span>
        <CloseDrawerButton
          side="left"
          placement="ml-auto"
          onClose={onClose}
        />
      </div>
      <div className="text-ink-tertiary px-2.5 pt-1 pb-1 text-[12px]">
        主对话
      </div>
      {main ? (
        <RailItem
          key={main.thread_id}
          conversation={main}
          onNavigate={onClose}
          testId="rail-main"
          icon={<Star className="size-4 shrink-0" />}
        />
      ) : (
        <div className="text-ink-tertiary px-2.5 py-2 text-sm">加载中…</div>
      )}
      {routines.length > 0 && (
        <>
          <div className="text-ink-tertiary mt-4 px-2.5 pt-1 pb-1 text-[12px]">
            定时任务
          </div>
          {routines.map((routine) => (
            <RailItem
              key={routine.thread_id}
              conversation={routine}
              onNavigate={onClose}
              testId={`rail-routine-${routine.thread_id}`}
              icon={<CalendarClock className="size-4 shrink-0" />}
            />
          ))}
        </>
      )}
      <SideChats onNavigate={onClose} />
      <SettingsPanel />
    </aside>
  );
}

/** 侧聊一组：标题、新建按钮、可删除的列表 */
function SideChats({ onNavigate }: { onNavigate: () => void }) {
  const { sides, createSide, deleteSide, pendingSideId } = useHub();
  /** 正在问「删除这条侧聊？」的那一条，同时只有一条 */
  const [confirmingId, setConfirmingId] = useState<string | null>(null);
  return (
    <>
      <div className="mt-4 flex items-center justify-between px-2.5 pb-1">
        <span className="text-ink-tertiary text-[12px]">侧聊</span>
        <button
          data-testid="rail-add-side"
          title="新建一条空白侧聊"
          onClick={() => {
            void createSide();
            onNavigate();
          }}
          className="text-ink-tertiary hover:bg-menu-hover hover:text-ink rounded-md p-1 transition-colors"
        >
          <Plus className="size-4" />
        </button>
      </div>
      <div className="flex min-h-0 flex-1 flex-col gap-0.5 overflow-y-auto overscroll-contain">
        {sides.length === 0 && (
          <div className="text-ink-tertiary px-2.5 py-1 text-[13px]">
            还没有侧聊，点 + 新建
          </div>
        )}
        {sides.map((side) => {
          const id = side.thread_id;
          const deletable = id !== pendingSideId;
          return (
            <div
              key={id}
              className="group relative"
            >
              <RailItem
                conversation={side}
                onNavigate={onNavigate}
                testId={`rail-side-${id}`}
                icon={<MessageSquare className="size-4 shrink-0" />}
                deletable={deletable}
              />
              {deletable && (
                <DeleteSideControl
                  id={id}
                  confirming={confirmingId === id}
                  onAsk={() => setConfirmingId(id)}
                  onCancel={() => setConfirmingId(null)}
                  onConfirm={() => {
                    setConfirmingId(null);
                    void deleteSide(id);
                  }}
                />
              )}
            </div>
          );
        })}
      </div>
    </>
  );
}

function RailItem({
  conversation,
  icon,
  testId,
  deletable = false,
  onNavigate,
}: {
  conversation: Conversation;
  icon: React.ReactNode;
  testId: string;
  deletable?: boolean;
  /** 点开之后，收起抽屉用 */
  onNavigate: () => void;
}) {
  const { pendingSideId } = useHub();
  const [threadId, setThreadId] = useQueryState("threadId");
  const id = conversation.thread_id;
  const selected = threadId === id || pendingSideId === id;
  const open = () => {
    if (id === pendingSideId) return; // 占位条还没有真实 id，打不开
    setThreadId(id);
    onNavigate();
  };
  return (
    <button
      data-testid={testId}
      onClick={open}
      className={cn(
        "text-ink-secondary hover:bg-menu-hover hover:text-ink flex h-9 w-full items-center gap-2.5 rounded-lg px-2.5 text-left text-[14px] transition-colors",
        selected && "bg-raised text-ink hover:bg-raised",
        // 删除按钮常显时给它让出位置，不压标题和角标
        deletable && "pr-12 xl:[@media(hover:hover)]:pr-2.5",
      )}
    >
      {icon}
      <span className="min-w-0 flex-1 truncate">{conversation.title}</span>
      <UnfinishedBadge threadId={conversation.thread_id} />
    </button>
  );
}

/** 这条对话派出去、还没结束的任务数；有等主人处理的就变色。 */
function UnfinishedBadge({ threadId }: { threadId: string }) {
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

/** 侧聊右边的垃圾桶；点了先在原地问一句。 */
function DeleteSideControl({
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
        className="text-ink-tertiary hover:text-danger hover:bg-menu-active absolute top-1/2 right-0 flex size-9 -translate-y-1/2 items-center justify-center rounded-md p-1 xl:[@media(hover:hover)]:right-2 xl:[@media(hover:hover)]:size-[22px] xl:[@media(hover:hover)]:not-group-hover:not-focus:opacity-0"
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
