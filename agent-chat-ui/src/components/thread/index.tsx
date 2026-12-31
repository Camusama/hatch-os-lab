import { useState } from "react";
import { useQueryState } from "nuqs";
import { cn } from "@/lib/utils";
import { useHub } from "@/providers/hub";
import { useStreamContext } from "@/providers/stream";
import { useArtifactContext, useArtifactOpen } from "./artifact";
import { ArtifactPane } from "./artifact-pane";
import { ChatColumn } from "./chat/chat-column";
import { ChatHeader } from "./chat/chat-header";
import { ChatView } from "./chat/chat-view";
import {
  reopenThread,
  useBackgroundUpdates,
} from "./chat/use-background-updates";
import { useMessageSender } from "./chat/use-message-sender";
import { useOpenConversation } from "./chat/use-open-conversation";
import { useOpenFailed } from "./chat/open-status";
import { useStreamErrorToast } from "./chat/use-stream-error-toast";
import { ConversationRail } from "@/components/thread/rail/conversation-rail";
import { HEADER_H, useSideDrawer } from "./side-drawer";
import { TaskPanel } from "@/components/thread/tasks/task-panel";
import { VoiceMode } from "./voice/voice-mode";

/** 当前对话，以及换一条的唯一办法：换对话时成品栏一起收起，它的上下文不带过去。 */
function useCurrentThread() {
  const [threadId, setThreadId] = useQueryState("threadId");
  const [, setArtifactContext] = useArtifactContext();
  const [, closeArtifact] = useArtifactOpen();
  const openThread = (id: string | null) => {
    void setThreadId(id);
    closeArtifact();
    setArtifactContext({});
  };
  return [threadId, openThread] as const;
}

/** 主页面：左栏对话列表，中间聊天，右栏任务。这里只摆放和接线，各块的事在各自文件里。 */
export function Thread() {
  const hub = useHub();
  const stream = useStreamContext();
  const [artifactOpen] = useArtifactOpen();
  const { drawer, open: openDrawer, close: closeDrawer } = useSideDrawer();
  const [threadId, openThread] = useCurrentThread();
  const [voiceOpen, setVoiceOpen] = useState(false);

  const sender = useMessageSender(threadId);
  useBackgroundUpdates({
    threadId,
    busy: stream.isLoading || stream.stopping,
    isUpToDate: stream.isUpToDate,
    openThread,
  });
  const reopen = () => reopenThread(threadId, openThread);
  useStreamErrorToast(reopen, useOpenFailed(threadId));

  const conversation = useOpenConversation(threadId);
  const chatStarted = !!threadId || stream.messages.length > 0;

  return (
    // 贴住可见区域四边，高度不靠 vh/dvh 换算，地址栏收起或展开都撑满
    <div
      style={{
        position: "fixed",
        inset: 0,
        display: "flex",
        overflow: "hidden",
      }}
    >
      <ConversationRail
        open={drawer === "left"}
        onClose={closeDrawer}
      />
      {drawer && <DrawerBackdrop onClose={closeDrawer} />}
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
          <ChatView
            threadId={threadId}
            conversation={conversation}
            chatStarted={chatStarted}
            sender={sender}
            inert={!!drawer}
            onOpenVoice={() => setVoiceOpen(true)}
            onReopen={reopen}
          />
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
      <TaskPanel
        open={drawer === "right"}
        onClose={closeDrawer}
      />
    </div>
  );
}

/** 抽屉打开时盖住聊天区的一层，点它就关。从顶栏下面开始，另一栏的按钮仍点得到。 */
function DrawerBackdrop({ onClose }: { onClose: () => void }) {
  return (
    <div
      data-testid="drawer-backdrop"
      aria-hidden
      onClick={onClose}
      style={{
        position: "fixed",
        inset: `${HEADER_H}px 0 0 0`,
        zIndex: 30,
      }}
      className="animate-in fade-in-0 bg-black/40 duration-200 xl:hidden"
    />
  );
}
