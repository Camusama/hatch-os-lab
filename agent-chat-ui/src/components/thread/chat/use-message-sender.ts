import { useEffect, useRef, useState } from "react";
import type { Checkpoint, Message } from "@langchain/langgraph-sdk";
import { v4 as uuidv4 } from "uuid";
import { RUN_OPTIONS } from "@/lib/run-options";
import { ensureToolCallsHaveResponses } from "@/lib/tool-responses";
import { useStreamContext } from "@/providers/stream";
import { useArtifactContext } from "../artifact";

type RunContext = Record<string, unknown> | undefined;
export type QueuedMessage = {
  threadId: string;
  message: Message;
  context: RunContext;
};
export type MessageSender = ReturnType<typeof useMessageSender>;

/** 上一轮刚结束时状态还在收尾，稍等一下再发排队的消息 */
const SEND_QUEUED_AFTER_MS = 150;

/**
 * 往当前对话发消息的唯一出口：空闲就直接发，忙就排队，轮到了按先后发出
 * （SDK 的 React 版没有实现排队）。换到别的对话时，排着的留在原来那条上。
 */
export function useMessageSender(threadId: string | null) {
  const stream = useStreamContext();
  const { messages } = stream;
  // 正在停的那一轮还没收尾，这时发会从旧位置接着走
  const isLoading = stream.isLoading || stream.stopping;
  const sentIds = useRef(new Set<string>());
  const [artifactContext] = useArtifactContext();
  const [outbox, setOutbox] = useState<QueuedMessage[]>([]);
  const queued = outbox.filter((q) => q.threadId === threadId);
  const { replyStarted, expectReply, expectRegeneratedReply } =
    useReplyStarted(messages);

  const submit = (message: Message, context?: RunContext) => {
    // 接回上一轮和轮到排队的消息会撞在一起，同一条只发一次
    if (sentIds.current.has(message.id!)) return;
    sentIds.current.add(message.id!);
    const toolMessages = ensureToolCallsHaveResponses(messages);
    stream.submit(
      { messages: [...toolMessages, message], context },
      {
        ...RUN_OPTIONS,
        optimisticValues: (prev) => ({
          ...prev,
          context,
          messages: [...(prev.messages ?? []), ...toolMessages, message],
        }),
      },
    );
  };

  const send = (content: Message["content"]) => {
    if (!isLoading) expectReply();
    const message: Message = { id: uuidv4(), type: "human", content };
    const context =
      Object.keys(artifactContext).length > 0 ? artifactContext : undefined;
    // 正在回复、对话还没装载好、或前面还有排着的：都排到最后，不插队
    const mustWait =
      isLoading || queued.length > 0 || stream.loadedThreadId !== threadId;
    if (threadId && mustWait)
      setOutbox((all) => [...all, { threadId, message, context }]);
    else submit(message, context);
  };

  // 轮到排队的消息：本对话空闲、已装载、没有挂着的审批卡，就发最早的一条
  const next = queued[0];
  useEffect(() => {
    if (!next || isLoading || stream.interrupt) return;
    if (stream.loadedThreadId !== threadId) return;
    const timer = setTimeout(() => {
      setOutbox((all) => all.filter((x) => x !== next));
      expectReply();
      submit(next.message, next.context);
    }, SEND_QUEUED_AFTER_MS);
    return () => clearTimeout(timer);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [next, isLoading, stream.interrupt, stream.loadedThreadId, threadId]);

  return {
    send,
    /** 语音模式用：不排队，识别出来就发 */
    sendText: (text: string) =>
      submit({ id: uuidv4(), type: "human", content: [{ type: "text", text }] }),
    regenerate: (checkpoint: Checkpoint | null | undefined) => {
      expectRegeneratedReply();
      stream.submit(undefined, { ...RUN_OPTIONS, checkpoint });
    },
    queued,
    cancelQueued: (item: QueuedMessage) =>
      setOutbox((all) => all.filter((x) => x !== item)),
    /** 发出去了，助手还没吐第一个字 */
    waitingForReply: isLoading && !replyStarted,
  };
}

/** 这一轮助手开始吐字了没有：消息条数变了、且最后一条是助手的，就算开始。 */
function useReplyStarted(messages: Message[]) {
  const [replyStarted, setReplyStarted] = useState(false);
  const seenCount = useRef(0);
  useEffect(() => {
    if (
      messages.length !== seenCount.current &&
      messages.at(-1)?.type === "ai"
    )
      setReplyStarted(true);
    seenCount.current = messages.length;
  }, [messages]);

  return {
    replyStarted,
    expectReply: () => setReplyStarted(false),
    expectRegeneratedReply: () => {
      // 重新回答不增加条数，先记少一条，新回复来了才认得出
      seenCount.current -= 1;
      setReplyStarted(false);
    },
  };
}
