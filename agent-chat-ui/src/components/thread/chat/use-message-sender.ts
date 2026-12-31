import { useEffect, useRef, useState } from "react";
import type { Checkpoint, Message } from "@langchain/langgraph-sdk";
import { toast } from "sonner";
import { v4 as uuidv4 } from "uuid";
import {
  cancelQueuedMessage,
  queueMessage,
  type QueuedMessage,
} from "@/lib/api/hub";
import { refusalOf } from "@/lib/refusal";
import { RUN_OPTIONS } from "@/lib/run-options";
import { rememberRun } from "@/lib/running-run";
import { ensureToolCallsHaveResponses } from "@/lib/tool-responses";
import { useHub } from "@/providers/hub";
import { useStreamContext } from "@/providers/stream";
import { useArtifactContext } from "../artifact";

type RunContext = Record<string, unknown> | undefined;
type Outgoing = { threadId: string; message: Message; context: RunContext };
export type MessageSender = ReturnType<typeof useMessageSender>;

const NO_QUEUE: QueuedMessage[] = [];

/**
 * 往当前对话发消息的唯一出口：空闲就直接发，忙、或停着等批准就交给后端排队。
 * 队列在后端（agent/threads/message_queue.py），这里只显示它，轮到时接上那一轮看流式输出。
 */
export function useMessageSender(threadId: string | null) {
  const stream = useStreamContext();
  const hub = useHub();
  const { messages } = stream;
  // 正在停的那一轮还没收尾，这时发会从旧位置接着走
  const isLoading = stream.isLoading || stream.stopping;
  const [artifactContext] = useArtifactContext();
  const queue = (threadId && hub.queues[threadId]) || NO_QUEUE;
  const { queued, enqueue, cancelQueued } = useQueue(threadId, queue);
  const { replyStarted, expectReply, expectRegeneratedReply } =
    useReplyStarted(messages);
  /** 直接发出去、还不知道后端收没收的那条 */
  const direct = useRef<Outgoing | null>(null);

  const submit = (message: Message, context?: RunContext) => {
    if (threadId) direct.current = { threadId, message, context };
    const toolMessages = ensureToolCallsHaveResponses(messages);
    stream.submit(
      { messages: [...toolMessages, message], context },
      {
        ...RUN_OPTIONS,
        // 后端据此认出是新消息：对话忙就不收，回 must_queue
        metadata: { send: "new" },
        optimisticValues: (prev) => ({
          ...prev,
          context,
          messages: [...(prev.messages ?? []), ...toolMessages, message],
        }),
      },
    );
  };

  const send = (content: Message["content"]) => {
    const message: Message = { id: uuidv4(), type: "human", content };
    const context =
      Object.keys(artifactContext).length > 0 ? artifactContext : undefined;
    // 正在回复（含别的页面发起的）、等你批准、对话还没装载好、或前面还有排着的：都排到最后，不插队
    const mustWait =
      isLoading ||
      !!stream.interrupt ||
      queue.length > 0 ||
      queued.length > 0 ||
      (!!threadId && hub.running.includes(threadId)) ||
      stream.loadedThreadId !== threadId;
    if (threadId && mustWait) return enqueue({ threadId, message, context });
    expectReply();
    submit(message, context);
  };

  // 直接发的那条后端没收（别的页面刚好占着）：改成排队，不丢
  useEffect(() => {
    const text = (stream.error as { message?: string } | undefined)?.message;
    if (!text || refusalOf(text)?.code !== "must_queue") return;
    const refused = direct.current;
    direct.current = null;
    if (refused) enqueue(refused);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [stream.error]);

  useJoinTurn(threadId, queue.find((item) => item.run_id)?.run_id, expectReply);

  return {
    send,
    /** 语音模式用 */
    sendText: (text: string) => send([{ type: "text", text }]),
    regenerate: (checkpoint: Checkpoint | null | undefined) => {
      expectRegeneratedReply();
      stream.submit(undefined, { ...RUN_OPTIONS, checkpoint });
    },
    queued,
    cancelQueued,
    /** 发出去了，助手还没吐第一个字 */
    waitingForReply: isLoading && !replyStarted,
  };
}

/** 排着的那条轮到了（turn 是它那一轮）：接上，流式输出照常显示。 */
function useJoinTurn(
  threadId: string | null,
  turn: string | null | undefined,
  expectReply: () => void,
) {
  const stream = useStreamContext();
  const busy = stream.isLoading || stream.stopping;
  const joined = useRef<string | null>(null);
  useEffect(() => {
    if (!threadId || !turn || joined.current === turn || busy) return;
    if (stream.loadedThreadId !== threadId) return;
    joined.current = turn;
    rememberRun(threadId, turn);
    expectReply();
    void stream.joinStream(turn);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [turn, busy, stream.loadedThreadId, threadId]);
}

/** 还没轮到的消息：后端那一份，加上刚交出去、快照里还没出现的。 */
function useQueue(threadId: string | null, queue: QueuedMessage[]) {
  const [handing, setHanding] = useState<Outgoing[]>([]);
  const [cancelled, setCancelled] = useState<string[]>([]);
  const known = new Set(queue.map((item) => item.id));
  const drop = (id: string) =>
    setHanding((all) => all.filter((x) => x.message.id !== id));

  // 快照里出现过的就由快照说了算，发出去之后不能又从这里冒出来
  useEffect(() => {
    setHanding((all) => {
      const left = all.filter(
        (x) => !queue.some((item) => item.id === x.message.id),
      );
      return left.length === all.length ? all : left;
    });
  }, [queue]);

  const enqueue = (item: Outgoing) => {
    const id = item.message.id!;
    setHanding((all) => [...all, item]);
    queueMessage(item.threadId, {
      id,
      content: item.message.content,
      context: item.context,
    })
      // 空着时后端马上就发，快照可能一次都没显示它在排
      .then(() => setTimeout(() => drop(id), 3000))
      .catch((e) => {
        drop(id);
        toast.error("这条消息没有排上，请再发一次", {
          description: (e as Error).message,
          richColors: true,
          closeButton: true,
        });
      });
  };

  const cancelQueued = (item: QueuedMessage) => {
    if (!threadId) return;
    setCancelled((all) => [...all, item.id]);
    cancelQueuedMessage(threadId, item.id)
      .then(() => drop(item.id))
      .catch((e) => {
        setCancelled((all) => all.filter((id) => id !== item.id));
        toast.info((e as Error).message, { closeButton: true });
      });
  };

  const queued: QueuedMessage[] = [
    ...queue.filter((item) => !item.run_id),
    ...handing
      .filter((x) => x.threadId === threadId && !known.has(x.message.id!))
      .map((x) => ({
        id: x.message.id!,
        content: x.message.content,
        run_id: null,
      })),
  ].filter((item) => !cancelled.includes(item.id));
  return { queued, enqueue, cancelQueued };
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
