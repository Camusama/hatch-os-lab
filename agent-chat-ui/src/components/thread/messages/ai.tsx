import { parsePartialJson } from "@langchain/core/output_parsers";
import { AIMessage, Checkpoint, Message } from "@langchain/langgraph-sdk";
import { useStream } from "@langchain/langgraph-sdk/react";
import { LoadExternalComponent } from "@langchain/langgraph-sdk/react-ui";
import { parseAsBoolean, useQueryState } from "nuqs";
import { cn } from "@/lib/utils";
import { useStreamContext } from "@/providers/stream";
import { useArtifact } from "../artifact";
import { DebugButton } from "../debug/debug-button";
import { MarkdownText } from "@/components/thread/markdown/markdown-text";
import { getContentString, hasAssistantOutput } from "./message-content";
import { ApprovalRequestCard, isApprovalRequest } from "./approval-card";
import { GenericInterruptView } from "./generic-interrupt";
import { BranchSwitcher, MessageActions } from "./message-actions";
import { messageKind, TaskReportCard, taskReportOf } from "./task-report-card";
import { ToolCalls, ToolResult } from "./tool-calls";

const FADE_IN_ON_HOVER =
  "opacity-0 transition-opacity group-focus-within:opacity-100 group-hover:opacity-100";

/** 助手这边的一条：任务结果卡、工具结果、或一段回复（带工具调用）。message 为空 = 只为挂审批卡。 */
export function AssistantMessage({
  message,
  isLoading,
  handleRegenerate,
}: {
  message: Message | undefined;
  isLoading: boolean;
  /** 不传 = 只读对话，不显示「重新回答」 */
  handleRegenerate?: (parentCheckpoint: Checkpoint | null | undefined) => void;
}) {
  const [hideToolCalls] = useQueryState(
    "hideToolCalls",
    parseAsBoolean.withDefault(false),
  );
  if (message?.type === "tool" && hideToolCalls) return null;

  const report = taskReportOf(message);
  if (report)
    return (
      <TaskReportCard
        report={report}
        messageId={message?.id}
      />
    );

  return (
    <div className="group mr-auto flex w-full items-start gap-2">
      <div className="flex w-full flex-col gap-2">
        {message?.type === "tool" ? (
          <>
            <ToolResult message={message} />
            <div
              className={`-mt-2 mr-auto flex h-0 overflow-visible ${FADE_IN_ON_HOVER}`}
            >
              <DebugButton messageId={message.id} />
            </div>
            <PendingInterrupt message={message} />
          </>
        ) : (
          <Reply
            message={message}
            isLoading={isLoading}
            hideToolCalls={hideToolCalls}
            handleRegenerate={handleRegenerate}
          />
        )}
      </div>
    </div>
  );
}

function Reply({
  message,
  isLoading,
  hideToolCalls,
  handleRegenerate,
}: {
  message: Message | undefined;
  isLoading: boolean;
  hideToolCalls: boolean;
  handleRegenerate?: (parentCheckpoint: Checkpoint | null | undefined) => void;
}) {
  const stream = useStreamContext();
  const text = getContentString(message?.content ?? []);
  const isCommentary = messageKind(message) === "commentary";
  const meta = message ? stream.getMessagesMetadata(message) : undefined;
  const parentCheckpoint = meta?.firstSeenState?.parent_checkpoint;
  return (
    <>
      {text.length > 0 && (
        <div
          data-chat-bubble="simple"
          data-message-kind={isCommentary ? "commentary" : undefined}
          className={cn(
            "w-fit max-w-full min-w-9 [overflow-wrap:anywhere]",
            isCommentary
              ? "border-edge text-ink-tertiary border-l-2 py-0.5 pl-3 text-[13px]"
              : "bg-card text-ink rounded-[18px] px-4 py-3",
          )}
        >
          {isCommentary && (
            <div className="mb-0.5 text-[11px]">过程，不是最后的答复</div>
          )}
          <MarkdownText>{text}</MarkdownText>
        </div>
      )}
      {!hideToolCalls && <ToolCalls toolCalls={toolCallsToShow(message)} />}
      {message && <CustomComponents message={message} />}
      <PendingInterrupt message={message} />
      <div
        className={cn(
          "-mt-2 mr-auto flex h-0 items-start gap-2 overflow-visible",
          FADE_IN_ON_HOVER,
        )}
      >
        <BranchSwitcher
          branch={meta?.branch}
          branchOptions={meta?.branchOptions}
          onSelect={(branch) => stream.setBranch(branch)}
          isLoading={isLoading}
        />
        <MessageActions
          content={text}
          messageId={message?.id}
          isLoading={isLoading}
          onRegenerate={
            handleRegenerate && (() => handleRegenerate(parentCheckpoint))
          }
        />
      </div>
    </>
  );
}

/** 挂着的审批卡（或别的等人处理的事）画在最后一条消息下面；助手还没说过话时也画。 */
function PendingInterrupt({ message }: { message: Message | undefined }) {
  const { interrupt, messages } = useStreamContext();
  const isLast = messages.at(-1)?.id === message?.id;
  if (!interrupt || !(isLast || !hasAssistantOutput(messages))) return null;
  const value = Array.isArray(interrupt)
    ? (interrupt as Record<string, any>[])
    : ((interrupt.value ?? interrupt) as Record<string, any>);
  return isApprovalRequest(value) ? (
    <ApprovalRequestCard
      key={(interrupt as { id?: string }).id}
      cardId={(interrupt as { id?: string }).id ?? ""}
      value={value}
    />
  ) : (
    <GenericInterruptView interrupt={value} />
  );
}

/**
 * 正常取 tool_calls。流式途中它的参数可能还是空的，而正文里的 tool_use 块
 * （Anthropic 格式）已经有半截参数，这时先显示正文里的。
 */
function toolCallsToShow(
  message: Message | undefined,
): AIMessage["tool_calls"] {
  const calls =
    message && "tool_calls" in message ? message.tool_calls : undefined;
  const hasArgs = calls?.some(
    (tc) => tc.args && Object.keys(tc.args).length > 0,
  );
  if (hasArgs) return calls;
  const streamed = streamedToolCalls(message?.content);
  return streamed.length > 0 ? streamed : calls;
}

function streamedToolCalls(
  content: Message["content"] | undefined,
): NonNullable<AIMessage["tool_calls"]> {
  if (!Array.isArray(content)) return [];
  return (content as Record<string, any>[])
    .filter((block) => block.type === "tool_use" && block.id)
    .map((block) => ({
      name: block.name ?? "",
      id: block.id ?? "",
      args: parseUnfinishedJson(block.input),
      type: "tool_call",
    }));
}

function parseUnfinishedJson(input: any): Record<string, any> {
  if (!input) return {};
  try {
    return parsePartialJson(input) ?? {};
  } catch {
    return {}; // 还没收到能认出来的部分
  }
}

/** 后端随消息推来的自定义界面组件（values.ui），没有就不画 */
function CustomComponents({ message }: { message: Message }) {
  const artifact = useArtifact();
  const stream = useStreamContext();
  const components = stream.values.ui?.filter(
    (ui) => ui.metadata?.message_id === message.id,
  );

  if (!components?.length) return null;
  return (
    <>
      {components.map((component) => (
        <LoadExternalComponent
          key={component.id}
          stream={stream as unknown as ReturnType<typeof useStream>}
          message={component}
          meta={{ ui: component, artifact }}
        />
      ))}
    </>
  );
}

export function AssistantMessageLoading() {
  return (
    <div className="mr-auto flex items-start gap-2">
      <div className="bg-card flex h-9 items-center gap-1 rounded-[18px] px-4 py-2">
        <div className="bg-ink-tertiary h-1.5 w-1.5 animate-[pulse_1.5s_ease-in-out_infinite] rounded-full"></div>
        <div className="bg-ink-tertiary h-1.5 w-1.5 animate-[pulse_1.5s_ease-in-out_0.5s_infinite] rounded-full"></div>
        <div className="bg-ink-tertiary h-1.5 w-1.5 animate-[pulse_1.5s_ease-in-out_1s_infinite] rounded-full"></div>
      </div>
    </div>
  );
}
