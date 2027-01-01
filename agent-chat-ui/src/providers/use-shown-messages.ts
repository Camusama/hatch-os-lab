import { useEffect, useRef } from "react";
import type { Message } from "@langchain/langgraph-sdk";

/**
 * 页面上该摆谁的消息。重读同一条对话时接着摆旧内容，读回来再换，免得整页白一下。
 * SDK 重新拉之前有一瞬间是「没在读、也没有消息」，所以看到空的也先不换；出错了才照实给空的。
 */
export function useShownMessages(
  threadId: string | null,
  /** 登记好、可以去拉的那条；重读时会先空一下 */
  registeredThreadId: string | null,
  stream: { messages: Message[]; isThreadLoading: boolean; error: unknown },
) {
  const { messages, isThreadLoading, error } = stream;
  const loadedThreadId = isThreadLoading ? null : registeredThreadId;
  const kept = useRef<{ threadId: string | null; messages: Message[] }>({
    threadId: null,
    messages: [],
  });
  const ready = loadedThreadId === threadId && messages.length > 0;
  useEffect(() => {
    if (ready) kept.current = { threadId, messages };
  }, [ready, threadId, messages]);
  return !ready && !error && threadId && kept.current.threadId === threadId
    ? {
        messages: kept.current.messages,
        loadedThreadId,
        shownThreadId: threadId,
      }
    : { messages, loadedThreadId, shownThreadId: loadedThreadId };
}
