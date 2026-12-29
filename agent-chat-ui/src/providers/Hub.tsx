"use client";

/**
 * 对话与任务的前端状态（对照 MausBot）：
 *  - conversations：一条主对话 + 若干侧聊（用 + 从主对话分出来）+ 定时任务写的对话（只读）；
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
import { toast } from "sonner";

export type Conversation = {
  thread_id: string;
  kind: "main" | "side" | "routine";
  parent_thread_id: string | null;
  title: string;
  created_at: string | null;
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
  /** 定时任务写的对话（每日简报）：只能看，不能发消息、不能删 */
  routines: Conversation[];
  sides: Conversation[];
  tasks: HubTask[];
  /** 每条对话的版本号：后台写入结果卡 / 合成答复时 +1 */
  revs: Record<string, number>;
  live: boolean;
  /** + 点下后、后端返回真实 id 前，列表里占位那条的临时 id（无则 null） */
  pendingSideId: string | null;
  createSide: () => Promise<Conversation | null>;
  deleteSide: (tid: string) => Promise<boolean>;
  refreshConversations: () => Promise<void>;
};

const Ctx = createContext<HubCtx | undefined>(undefined);

export function HubProvider({ children }: { children: ReactNode }) {
  const [threadId, setThreadId] = useQueryState("threadId");
  const [main, setMain] = useState<Conversation | null>(null);
  const [routines, setRoutines] = useState<Conversation[]>([]);
  const [sides, setSides] = useState<Conversation[]>([]);
  const [tasks, setTasks] = useState<HubTask[]>([]);
  const [revs, setRevs] = useState<Record<string, number>>({});
  const [live, setLive] = useState(false);
  const bootRef = useRef(false);
  const [pendingSideId, setPendingSideId] = useState<string | null>(null);
  const pendingRef = useRef<Conversation | null>(null);

  const refreshConversations = useCallback(async () => {
    try {
      const r = await fetch("/api/hub/conversations", { cache: "no-store" });
      if (!r.ok) return;
      const j = await r.json();
      setMain(j.main);
      setRoutines(j.routines ?? []);
      // 占位条还没对上真实 id 时保留它，避免被一次刷新冲掉（对齐后由 createSide 换成真条目）
      const real: Conversation[] = j.sides ?? [];
      setSides(pendingRef.current ? [...real, pendingRef.current] : real);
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
          const j = JSON.parse((ev as MessageEvent).data);
          setTasks(j.tasks ?? []);
          setRevs(j.revs ?? {});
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

  // 新建侧聊：点 + 立刻在列表里出现一条空白占位并选中（不等后端、不等第一条消息），
  // 后端返回真实 id 后把占位换成真条目（按 thread_id 去重，不会重复、不留幽灵条目）；
  // 后端失败则撤掉占位并提示。
  const createSide = useCallback(async () => {
    if (pendingRef.current) return null; // 上一次还没对上，忽略连点
    const nums = sides
      .map((x) => /^侧聊 (\d+)$/.exec(x.title)?.[1])
      .filter(Boolean)
      .map(Number);
    const pending: Conversation = {
      thread_id: `pending-${Date.now()}`,
      kind: "side",
      parent_thread_id: main?.thread_id ?? null,
      title: `侧聊 ${Math.max(0, ...nums) + 1}`,
      created_at: new Date().toISOString(),
    };
    pendingRef.current = pending;
    setPendingSideId(pending.thread_id);
    setSides((prev) => [...prev, pending]);
    setThreadId(null); // 立刻切到空白对话区
    try {
      const r = await fetch("/api/hub/conversations/side", {
        method: "POST",
        headers: { "content-type": "application/json" },
        body: JSON.stringify({}),
      });
      if (!r.ok) throw new Error(`HTTP ${r.status}`);
      const conv = (await r.json()) as Conversation;
      pendingRef.current = null;
      setSides((prev) => [
        ...prev.filter((x) => x.thread_id !== pending.thread_id && x.thread_id !== conv.thread_id),
        conv,
      ]);
      setPendingSideId(null);
      await setThreadId(conv.thread_id);
      void refreshConversations();
      return conv;
    } catch (e) {
      pendingRef.current = null;
      setSides((prev) => prev.filter((x) => x.thread_id !== pending.thread_id));
      setPendingSideId(null);
      if (main) void setThreadId(main.thread_id);
      toast.error("新建侧聊失败", { description: String(e), richColors: true });
      return null;
    }
  }, [main, sides, refreshConversations, setThreadId]);

  // 删除侧聊：成功后立刻更新列表；删的正是当前打开的那条 → 回到主对话。
  // 后端说「已不存在」（404，比如别处已删）也按删除成功处理，列表里不留死条目。
  const deleteSide = useCallback(
    async (tid: string) => {
      const r = await fetch(`/api/hub/conversations/${encodeURIComponent(tid)}`, {
        method: "DELETE",
      });
      if (!r.ok && r.status !== 404) return false;
      setSides((prev) => prev.filter((s) => s.thread_id !== tid));
      setTasks((prev) => prev.filter((t) => t.conversation_id !== tid));
      const cur = new URLSearchParams(window.location.search).get("threadId");
      if (cur === tid && main) setThreadId(main.thread_id);
      await refreshConversations();
      return true;
    },
    [main, refreshConversations, setThreadId],
  );

  // 当前打开的对话已不在列表里（别处删了/清库）→ 回到主对话，不停在 404 的空白页
  useEffect(() => {
    if (!threadId || !main || pendingSideId) return;
    if ([main, ...routines, ...sides].some((c) => c.thread_id === threadId)) return;
    if (!bootRef.current) return;
    const t = setTimeout(() => void setThreadId(main.thread_id), 300);
    return () => clearTimeout(t);
  }, [threadId, main, routines, sides, pendingSideId, setThreadId]);

  void threadId;
  return (
    <Ctx.Provider
      value={{ main, routines, sides, tasks, revs, live, pendingSideId, createSide, deleteSide, refreshConversations }}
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
