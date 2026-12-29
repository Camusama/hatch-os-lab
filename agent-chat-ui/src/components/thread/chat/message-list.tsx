import type { Checkpoint, Message } from "@langchain/langgraph-sdk";
import { DO_NOT_RENDER_ID_PREFIX } from "@/lib/tool-responses";
import { useStreamContext } from "@/providers/stream";
import { hasAssistantOutput } from "../message-content";
import { AssistantMessage, AssistantMessageLoading } from "../messages/ai";
import { HumanMessage } from "../messages/human";

const isVisible = (m: Message) => !m.id?.startsWith(DO_NOT_RENDER_ID_PREFIX);

/** 当前对话的全部消息，以及空白提示、审批卡、等第一个字时的三个点。 */
export function MessageList({
  emptyHint,
  readOnly,
  waitingForReply,
  onRegenerate,
}: {
  /** 空白对话显示的话；不给就不显示 */
  emptyHint?: string;
  readOnly: boolean;
  waitingForReply: boolean;
  onRegenerate: (checkpoint: Checkpoint | null | undefined) => void;
}) {
  const { messages, isLoading, interrupt } = useStreamContext();
  return (
    <>
      {emptyHint && messages.length === 0 && !isLoading && (
        <div
          data-testid="empty-hint"
          className="text-ink-tertiary pt-[22vh] text-center text-[15px]"
        >
          {emptyHint}
        </div>
      )}
      {messages.filter(isVisible).map((message, index) =>
        message.type === "human" ? (
          <HumanMessage
            key={message.id || `${message.type}-${index}`}
            message={message}
            isLoading={isLoading}
            readOnly={readOnly}
          />
        ) : (
          <AssistantMessage
            key={message.id || `${message.type}-${index}`}
            message={message}
            isLoading={isLoading}
            handleRegenerate={readOnly ? undefined : onRegenerate}
          />
        ),
      )}
      {/* 审批卡平时挂在最后一条助手消息下面；助手还没说过话时没处挂，单独画一条 */}
      {!hasAssistantOutput(messages) && !!interrupt && (
        <AssistantMessage
          key="interrupt-msg"
          message={undefined}
          isLoading={isLoading}
          handleRegenerate={onRegenerate}
        />
      )}
      {waitingForReply && <AssistantMessageLoading />}
    </>
  );
}
