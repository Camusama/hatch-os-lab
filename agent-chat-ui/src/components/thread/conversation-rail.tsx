"use client";

import { useQueryState } from "nuqs";
import { useRef, useState } from "react";
import { CalendarClock, MessageSquare, Pencil, Plus, Star, Trash2 } from "lucide-react";
import { type Conversation, isFinished } from "@/lib/api/hub";
import { cn } from "@/lib/utils";
import { useHub } from "@/providers/hub";
import { SettingsPanel } from "@/components/settings-panel";
import { COLUMN, drawerStyle } from "./side-drawer";
import { CloseDrawerButton } from "./side-drawer-buttons";
import { useUnread } from "./use-unread";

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
  const { sides, createSide, deleteSide, renameSide, pendingSideId } = useHub();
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
            还没有侧聊，点 + 新建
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

/** 正在回复的转圈；有没看过的新内容时一个点。打开着的那条不标未读。 */
function ActivityMark({ threadId }: { threadId: string }) {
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

function RenameButton({ id, onClick }: { id: string; onClick: () => void }) {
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
function RenameInput({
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

/** 侧聊右边的小按钮：手指够得着，鼠标悬停才显示 */
const ROW_BUTTON =
  "text-ink-tertiary hover:text-ink hover:bg-menu-active absolute top-1/2 flex size-9 -translate-y-1/2 items-center justify-center rounded-md p-1 xl:[@media(hover:hover)]:size-[22px] xl:[@media(hover:hover)]:not-group-hover:not-focus:opacity-0";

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
