import { useState } from "react";
import { motion } from "framer-motion";
import { parseAsBoolean, useQueryState } from "nuqs";
import { StickToBottom } from "use-stick-to-bottom";
import { useMediaQuery } from "@/hooks/use-media-query";
import { cn } from "@/lib/utils";
import { useHub } from "@/providers/hub";
import { useStreamContext } from "@/providers/stream";
import { useArtifactContext, useArtifactOpen } from "./artifact";
import { ArtifactPane } from "./artifact-pane";
import { ChatHeader } from "./chat/chat-header";
import {
  JumpToLatestOnOpen,
  ScrollToBottom,
  StickyToBottomContent,
} from "./chat/chat-scroll";
import { MessageList } from "./chat/message-list";
import { useBackgroundUpdates } from "./chat/use-background-updates";
import { useMessageSender } from "./chat/use-message-sender";
import { useStreamErrorToast } from "./chat/use-stream-error-toast";
import { Composer } from "./composer/composer";
import { ConversationRail } from "./conversation-rail";
import { HEADER_H, useSideDrawer } from "./side-drawer";
import { TaskPanel } from "./task-panel";
import { VoiceMode } from "./voice/voice-mode";

/** 当前打开的对话：标题、能不能发消息、空白时显示什么 */
function useOpenConversation(threadId: string | null) {
  const { main, routines, sides } = useHub();
  const isMain = !threadId || threadId === main?.thread_id;
  const routine = routines.find((c) => c.thread_id === threadId);
  const side = sides.find((c) => c.thread_id === threadId);
  if (routine)
    return {
      title: routine.title,
      // 定时任务写的对话：发消息、改旧消息、重新回答都会改动它的历史，影响下一次写入
      readOnly: true,
      emptyHint: "还没有内容，定时任务跑过后会写在这里",
    };
  return isMain
    ? { title: "主对话", readOnly: false, emptyHint: "有什么可以帮你？" }
    : {
        title: side?.title ?? "侧聊",
        readOnly: false,
        emptyHint: "这是一条空白侧聊，随便问点什么",
      };
}

/** 主页面：左栏对话列表，中间聊天，右栏任务。这里只摆放和接线，各块的事在各自文件里。 */
export function Thread() {
  const hub = useHub();
  const stream = useStreamContext();
  const [, setArtifactContext] = useArtifactContext();
  const [artifactOpen, closeArtifact] = useArtifactOpen();
  const { drawer, open: openDrawer, close: closeDrawer } = useSideDrawer();
  const [threadId, setThreadId] = useQueryState("threadId");
  const [voiceOpen, setVoiceOpen] = useState(false);
  const [restoring, setRestoring] = useState(false);

  const openThread = (id: string | null) => {
    void setThreadId(id);
    closeArtifact();
    setArtifactContext({});
  };
  const sender = useMessageSender(threadId);
  useBackgroundUpdates({
    threadId,
    busy: stream.isLoading || sender.queued.length > 0,
    openThread,
  });
  useStreamErrorToast();

  const conversation = useOpenConversation(threadId);
  const { readOnly } = conversation;
  const chatStarted = !!threadId || stream.messages.length > 0;

  return (
    // 贴住可见区域四边，高度不靠 vh/dvh 换算，地址栏收起或展开都撑满
    <div style={{ position: "fixed", inset: 0, display: "flex", overflow: "hidden" }}>
      <ConversationRail open={drawer === "left"} onClose={closeDrawer} />
      {drawer && (
        <div
          data-testid="drawer-backdrop"
          aria-hidden
          onClick={closeDrawer}
          style={{ position: "fixed", inset: `${HEADER_H}px 0 0 0`, zIndex: 30 }}
          className="animate-in fade-in-0 bg-black/40 duration-200 xl:hidden"
        />
      )}
      <div
        className={cn(
          "grid min-w-0 flex-1 grid-cols-[minmax(0,1fr)_0fr] transition-all duration-500",
          artifactOpen && "grid-cols-[3fr_2fr]",
        )}
      >
        <ChatColumn chatStarted={chatStarted}>
          <ChatHeader
            title={conversation.title}
            drawer={drawer}
            onOpenDrawer={openDrawer}
            onGoToMain={() => hub.main && openThread(hub.main.thread_id)}
          />
          <StickToBottom inert={!!drawer} className="relative flex-1 overflow-hidden" initial="instant">
            <JumpToLatestOnOpen
              threadId={threadId}
              settled={!!threadId && stream.loadedThreadId === threadId}
              onRestoring={setRestoring}
            />
            <StickyToBottomContent
              className={cn(
                restoring && "opacity-0",
                "absolute inset-0 overflow-y-auto overscroll-contain px-4",
                !chatStarted && "flex flex-col items-stretch justify-center",
                chatStarted && "grid grid-cols-[minmax(0,1fr)] grid-rows-[1fr_auto]",
              )}
              contentClassName="chat-column pt-4 pb-10 mx-auto flex flex-col gap-6 w-full min-w-0 max-w-[45rem]"
              content={
                <MessageList
                  emptyHint={chatStarted ? conversation.emptyHint : undefined}
                  readOnly={readOnly}
                  waitingForReply={sender.waitingForReply}
                  onRegenerate={sender.regenerate}
                />
              }
              footer={
                <div className="bg-app sticky bottom-0 mx-auto flex w-full min-w-0 flex-col items-center gap-6 pb-5">
                  {!chatStarted && (
                    <h1 className="text-[26px] font-semibold tracking-tight">
                      有什么可以帮你？
                    </h1>
                  )}
                  <ScrollToBottom className="animate-in fade-in-0 zoom-in-95 bg-menu text-ink-secondary hover:text-ink shadow-float absolute bottom-full left-1/2 mb-4 h-8 -translate-x-1/2 gap-1.5 rounded-full border-0 px-3 text-[13px] ring-[0.5px] ring-ink/10" />
                  {readOnly && (
                    <div
                      data-testid="routine-readonly"
                      className="text-ink-tertiary mx-auto w-full max-w-[47rem] px-4 py-2 text-center text-[13px]"
                    >
                      这条对话由系统定时写入，只能查看。想追问，请到主对话里说。
                    </div>
                  )}
                  <Composer
                    sender={sender}
                    hidden={readOnly}
                    onOpenVoice={() => setVoiceOpen(true)}
                  />
                </div>
              }
            />
          </StickToBottom>
        </ChatColumn>
        {voiceOpen && (
          <VoiceMode
            messages={stream.messages}
            isLoading={stream.isLoading}
            onSendText={sender.sendText}
            onClose={() => setVoiceOpen(false)}
          />
        )}
        <ArtifactPane inert={!!drawer} />
      </div>
      <TaskPanel open={drawer === "right"} onClose={closeDrawer} />
    </div>
  );
}

const HISTORY_COLUMN_PX = 300;

/**
 * 中间一列。左边距和宽度跟着网址里的 chatHistoryOpen 走：那是上游自带的历史栏，
 * 界面上已经没有入口，只有手写这个网址参数才会让出位置。
 */
function ChatColumn({
  chatStarted,
  children,
}: {
  chatStarted: boolean;
  children: React.ReactNode;
}) {
  const [historyOpen] = useQueryState(
    "chatHistoryOpen",
    parseAsBoolean.withDefault(false),
  );
  const isLargeScreen = useMediaQuery("(min-width: 1024px)");
  const inset = historyOpen && isLargeScreen ? HISTORY_COLUMN_PX : 0;
  return (
    <motion.div
      className={cn(
        "relative flex min-w-0 flex-1 flex-col overflow-hidden",
        !chatStarted && "grid-rows-[1fr]",
      )}
      layout={isLargeScreen}
      animate={{
        marginLeft: inset,
        width: inset ? `calc(100% - ${inset}px)` : "100%",
      }}
      transition={
        isLargeScreen
          ? { type: "spring", stiffness: 300, damping: 30 }
          : { duration: 0 }
      }
    >
      {children}
    </motion.div>
  );
}
