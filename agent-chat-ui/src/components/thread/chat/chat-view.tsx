import { useState } from "react";
import { StickToBottom } from "use-stick-to-bottom";
import { cn } from "@/lib/utils";
import { useStreamContext } from "@/providers/stream";
import { Composer } from "../composer/composer";
import {
  JumpToLatestOnOpen,
  ScrollToBottom,
  StickyToBottomContent,
} from "./chat-scroll";
import { MessageList } from "./message-list";
import { OpenStatus, useOpenFailed } from "./open-status";
import type { MessageSender } from "./use-message-sender";
import type { OpenConversation } from "./use-open-conversation";

/** 顶栏以下的聊天区：会滚动的消息，加上贴在底部的输入区。 */
export function ChatView({
  threadId,
  conversation,
  chatStarted,
  sender,
  inert,
  onOpenVoice,
  onReopen,
}: {
  threadId: string | null;
  conversation: OpenConversation;
  chatStarted: boolean;
  sender: MessageSender;
  /** 抽屉盖着时点不到 */
  inert: boolean;
  onOpenVoice: () => void;
  onReopen: () => void;
}) {
  const { loadedThreadId, shownThreadId } = useStreamContext();
  const [restoring, setRestoring] = useState(false);
  const failed = useOpenFailed(threadId);
  return (
    <StickToBottom
      inert={inert}
      className="relative flex-1 overflow-hidden"
      initial="instant"
    >
      <JumpToLatestOnOpen
        threadId={threadId}
        settled={!!threadId && shownThreadId === threadId}
        onRestoring={setRestoring}
      />
      <OpenStatus
        threadId={threadId}
        onRetry={onReopen}
      />
      <StickyToBottomContent
        className={cn(
          restoring && "opacity-0",
          "absolute inset-0 overflow-y-auto overscroll-contain px-4",
          !chatStarted && "flex flex-col items-stretch justify-center",
          chatStarted && "grid grid-cols-[minmax(0,1fr)] grid-rows-[1fr_auto]",
        )}
        contentClassName="chat-column pt-4 pb-10 mx-auto flex flex-col gap-6 w-full min-w-0 max-w-[45rem]"
        contentInert={shownThreadId !== loadedThreadId}
        content={
          <MessageList
            emptyHint={chatStarted && !failed ? conversation.emptyHint : undefined}
            readOnly={conversation.readOnly}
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
            <ScrollToBottom className="animate-in fade-in-0 zoom-in-95 bg-menu text-ink-secondary hover:text-ink shadow-float ring-ink/10 absolute bottom-full left-1/2 mb-4 h-8 -translate-x-1/2 gap-1.5 rounded-full border-0 px-3 text-[13px] ring-[0.5px]" />
            {conversation.readOnly && (
              <div
                data-testid="routine-readonly"
                className="text-ink-tertiary mx-auto w-full max-w-[47rem] px-4 py-2 text-center text-[13px]"
              >
                这条对话由系统定时写入，只能查看。想追问，请到主对话里说。
              </div>
            )}
            <Composer
              sender={sender}
              hidden={conversation.readOnly}
              onOpenVoice={onOpenVoice}
            />
          </div>
        }
      />
    </StickToBottom>
  );
}
