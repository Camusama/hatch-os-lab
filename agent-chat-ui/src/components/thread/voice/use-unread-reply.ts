import { useCallback, useEffect, useRef } from "react";
import type { Message } from "@langchain/langgraph-sdk";

/** 记住哪些回复读过了。进入语音模式时已有的都算读过，不朗读。 */
export function useUnreadReply(messages: Message[]) {
  const readIds = useRef(new Set<string>());
  useEffect(() => {
    messages.forEach((m) => {
      if (m.type === "ai" && m.id) readIds.current.add(m.id);
    });
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);

  /** 取最新一条没读过的回复，取出就算读过 */
  return useCallback((all: Message[]): Message | undefined => {
    const reply = all.findLast(
      (m) => m.type === "ai" && !!m.id && !readIds.current.has(m.id),
    );
    if (reply) readIds.current.add(reply.id!);
    return reply;
  }, []);
}
