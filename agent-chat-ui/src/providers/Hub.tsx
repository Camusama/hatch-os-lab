"use client";

/**
 * 对话与任务的前端状态（对照 MausBot）：
 *  - conversations：一条主对话 + 若干侧聊（用 + 从主对话分出来）；
 *  - tasks：派出去的任务登记表，经 SSE 实时更新，右侧面板读它。
 */
import {
  createContext,
  useCallback,
  useContext,
  useEffect,
  useRef,
  useState,
  ReactNode,
} from "react";
import { useQueryState } from "nuqs";

export type Conversation = {
  thread_id: string;
  kind: "main" | "side";
  parent_thread_id: string | null;
  title: string;
  created_at: string;
};

export type TaskStatus = "queued" | "working" | "waiting_user" | "done" | "failed";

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

type HubCtx = {
  main: Conversation | null;
  sides: Conversation[];
  tasks: HubTask[];
  live: boolean;
  createSide: () => Promise<Conversation | null>;
  deleteSide: (tid: string) => Promise<boolean>;
  refreshConversations: () => Promise<void>;
};

const Ctx = createContext<HubCtx | undefined>(undefined);

export function HubProvider({ children }: { children: ReactNode }) {
  const [threadId, setThreadId] = useQueryState("threadId");
  const [main, setMain] = useState<Conversation | null>(null);
  const [sides, setSides] = useState<Conversation[]>([]);
  const [tasks, setTasks] = useState<HubTask[]>([]);
  const [live, setLive] = useState(false);
  const bootRef = useRef(false);

  const refreshConversations = useCallback(async () => {
    try {
      const r = await fetch("/api/hub/conversations", { cache: "no-store" });
      if (!r.ok) return;
      const j = await r.json();
      setMain(j.main);
      setSides(j.sides ?? []);
      // 没有指定对话时进入主对话
      if (!bootRef.current) {
        bootRef.current = true;
        const cur = new URLSearchParams(window.location.search).get("threadId");
        if (!cur) setThreadId(j.main.thread_id);
      }
    } catch {
      /* 后端暂时不可达：保留旧数据 */
    }
  }, [setThreadId]);

  useEffect(() => {
    refreshConversations();
  }, [refreshConversations]);

  // 任务登记表：SSE 实时推送，断线自动重连
  useEffect(() => {
    let es: EventSource | null = null;
    let closed = false;
    let timer: ReturnType<typeof setTimeout> | undefined;
    const open = () => {
      es = new EventSource("/api/hub/tasks/stream");
      es.onopen = () => setLive(true);
      es.addEventListener("tasks", (ev) => {
        try {
          setTasks(JSON.parse((ev as MessageEvent).data).tasks ?? []);
        } catch {}
      });
      es.onerror = () => {
        setLive(false);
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
  }, []);

  const createSide = useCallback(async () => {
    const r = await fetch("/api/hub/conversations/side", {
      method: "POST",
      headers: { "content-type": "application/json" },
      body: JSON.stringify({}),
    });
    if (!r.ok) return null;
    const conv = (await r.json()) as Conversation;
    await refreshConversations();
    setThreadId(conv.thread_id);
    return conv;
  }, [refreshConversations, setThreadId]);

  // 删除侧聊：成功后立刻更新列表；删的正是当前打开的那条 → 回到主对话
  const deleteSide = useCallback(
    async (tid: string) => {
      const r = await fetch(`/api/hub/conversations/${encodeURIComponent(tid)}`, {
        method: "DELETE",
      });
      if (!r.ok) return false;
      setSides((prev) => prev.filter((s) => s.thread_id !== tid));
      setTasks((prev) => prev.filter((t) => t.conversation_id !== tid));
      const cur = new URLSearchParams(window.location.search).get("threadId");
      if (cur === tid && main) setThreadId(main.thread_id);
      await refreshConversations();
      return true;
    },
    [main, refreshConversations, setThreadId],
  );

  void threadId;
  return (
    <Ctx.Provider
      value={{ main, sides, tasks, live, createSide, deleteSide, refreshConversations }}
    >
      {children}
    </Ctx.Provider>
  );
}

export function useHub() {
  const c = useContext(Ctx);
  if (!c) throw new Error("useHub must be used within HubProvider");
  return c;
}
