import type { Message } from "@langchain/langgraph-sdk";
import { api, ApiError, seg } from "./client";

export type Conversation = {
  thread_id: string;
  kind: "main" | "side" | "routine";
  parent_thread_id: string | null;
  title: string;
  created_at: string | null;
};

export type TaskStatus =
  "queued" | "working" | "waiting_user" | "done" | "failed";

/** 不会再变的状态；其余三种都算进行中 */
export const isFinished = (status: TaskStatus) =>
  status === "done" || status === "failed";

export type HubTask = {
  id: string;
  kind: string;
  conversation_id: string | null;
  title: string;
  status: TaskStatus;
  progress: string | null;
  result: string | null;
  ref_id: string | null;
  created_at: string;
  updated_at: string;
  finished_at: string | null;
};

/** 忙的时候发的消息，排在后端。run_id 有值 = 已经轮到，正由那一轮处理 */
export type QueuedMessage = {
  id: string;
  content: Message["content"];
  run_id: string | null;
};

/** 后端每次推来的整份快照 */
export type HubSnapshot = {
  tasks: HubTask[];
  revs: Record<string, number>;
  queues: Record<string, QueuedMessage[]>;
  /** 此刻正在回复的对话 */
  running: string[];
};

type ConversationList = {
  main: Conversation;
  routines?: Conversation[];
  sides?: Conversation[];
};

export const listConversations = () =>
  api<ConversationList>("hub/conversations");
/** 名字由后端起（侧聊 N），规则只有那一份 */
export const createSideConversation = () =>
  api<Conversation>("hub/conversations/side", { method: "POST", body: {} });

export const renameConversation = (tid: string, title: string) =>
  api<Conversation>(`hub/conversations/${seg(tid)}`, {
    method: "PATCH",
    body: { title },
  });

export const queueMessage = (
  tid: string,
  message: { id: string; content: unknown; context?: unknown },
) =>
  api(`hub/conversations/${seg(tid)}/queue`, { method: "POST", body: message });
export const cancelQueuedMessage = (tid: string, id: string) =>
  api(`hub/conversations/${seg(tid)}/queue/${seg(id)}`, { method: "DELETE" });

/** 删对话的唯一入口。已经不存在（404）返回 false；主对话不可删等拒绝会抛错。 */
export async function deleteConversation(tid: string): Promise<boolean> {
  try {
    await api(`hub/conversations/${seg(tid)}`, { method: "DELETE" });
    return true;
  } catch (e) {
    if (e instanceof ApiError && e.status === 404) return false;
    throw e;
  }
}

/** 打开前确保编排服务里有这条线程。exists=false 是对话已被删；activeRuns 是还在跑的那几轮，查不到是 null。 */
export async function ensureConversation(
  tid: string,
): Promise<{ exists: boolean; activeRuns: string[] | null }> {
  try {
    const { active_runs } = await api<{ active_runs?: string[] | null }>(
      `hub/conversations/${seg(tid)}/ensure`,
      { method: "POST" },
    );
    return { exists: true, activeRuns: active_runs ?? null };
  } catch (e) {
    // 后端暂不可达：照常尝试
    const gone = e instanceof ApiError && e.status === 404;
    return { exists: !gone, activeRuns: null };
  }
}

/**
 * 停下正在跑的那一轮，后台确认停了才返回；没停成会抛错。
 * stopped=false：它已经自己结束了。command_unsure：机器里那条命令停没停不确定。
 */
export const stopReply = (tid: string, runId: string) =>
  api<{ stopped: boolean; command_unsure?: boolean }>(
    `hub/conversations/${seg(tid)}/stop`,
    { method: "POST", body: { run_id: runId }, timeoutMs: 45000 },
  );

export const messageDebug = <T>(
  tid: string,
  mid: string,
  signal: AbortSignal,
) =>
  api<T>(`hub/conversations/${seg(tid)}/messages/${seg(mid)}/debug`, {
    signal,
  });

export type DispatchInfo = { sections: { title: string; items: string[] }[] };
/** 「子任务和主对话怎么通信」弹窗的内容，后端按现行设置给 */
export const loadDispatchInfo = () =>
  api<DispatchInfo>("hub/tasks/info", { timeoutMs: 15000 });
export const taskProgress = <T>(id: string) =>
  api<T>(`hub/tasks/${seg(id)}/progress`);
export const decideTask = (
  id: string,
  interruptId: string,
  decision: "approve" | "reject",
  scope: string,
) =>
  api(`hub/tasks/${seg(id)}/approval`, {
    method: "POST",
    body: { interrupt_id: interruptId, decision, scope },
  });

/** 任务登记表、排着的消息、哪几条对话在跑的实时流，断线自动重连。返回关闭函数。 */
export function watchTasks(on: {
  snapshot: (snapshot: HubSnapshot) => void;
  live: (live: boolean) => void;
}): () => void {
  let es: EventSource | null = null;
  let closed = false;
  let timer: ReturnType<typeof setTimeout> | undefined;
  const open = () => {
    es = new EventSource("/api/hub/tasks/stream");
    es.onopen = () => on.live(true);
    es.addEventListener("tasks", (ev) => {
      try {
        const j = JSON.parse((ev as MessageEvent).data);
        on.snapshot({
          tasks: j.tasks ?? [],
          revs: j.revs ?? {},
          queues: j.queues ?? {},
          running: j.running ?? [],
        });
      } catch {
        // 半截或坏掉的一帧：跳过，下一帧是完整快照
      }
    });
    es.onerror = () => {
      on.live(false);
      es?.close();
      if (!closed) timer = setTimeout(open, 2000);
    };
  };
  open();
  return () => {
    closed = true;
    if (timer) clearTimeout(timer);
    es?.close();
  };
}
