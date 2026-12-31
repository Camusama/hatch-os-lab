"use client";

import { useQueryState } from "nuqs";
import { useState } from "react";
import { CalendarClock, MessageSquare, Plus, Star } from "lucide-react";
import { type Conversation } from "@/lib/api/hub";
import { cn } from "@/lib/utils";
import { useHub } from "@/providers/hub";
import { SettingsPanel } from "@/components/settings-panel";
import { COLUMN, drawerStyle } from "@/components/thread/side-drawer";
import { CloseDrawerButton } from "@/components/thread/side-drawer-buttons";
import {
  ActivityMark,
  DeleteSideControl,
  RenameButton,
  RenameInput,
  UnfinishedBadge,
} from "./rail-row-parts";

/** 左栏：主对话在最上面，下面是定时任务的对话（只读，不可删），再下面是侧聊，+ 新建一条空白侧聊；侧聊可改名、可删除（主对话不行）。1280 以下是抽屉。 */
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
  const { main, sides, createSide, deleteSide, renameSide, pendingSideId } = useHub();
  /** 正在问「删除这条侧聊？」的那一条，同时只有一条 */
  const [confirmingId, setConfirmingId] = useState<string | null>(null);
  /** 正在改名的那一条，同时只有一条 */
  const [renamingId, setRenamingId] = useState<string | null>(null);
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
            {main ? "还没有侧聊，点 + 新建" : "加载中…"}
          </div>
        )}
        {sides.map((side) => {
          const id = side.thread_id;
          const deletable = id !== pendingSideId;
          if (renamingId === id)
            return (
              <RenameInput
                key={id}
                id={id}
                title={side.title}
                onDone={(title) => {
                  setRenamingId(null);
                  if (title) void renameSide(id, title);
                }}
              />
            );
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
              {deletable && confirmingId !== id && (
                <RenameButton
                  id={id}
                  onClick={() => setRenamingId(id)}
                />
              )}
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
        deletable && "pr-20 xl:[@media(hover:hover)]:pr-2.5",
      )}
    >
      {icon}
      <span className="min-w-0 flex-1 truncate">{conversation.title}</span>
      <ActivityMark threadId={conversation.thread_id} />
      <UnfinishedBadge threadId={conversation.thread_id} />
    </button>
  );
}
