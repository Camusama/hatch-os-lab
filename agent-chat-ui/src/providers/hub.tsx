"use client";

/**
 * 对话与任务的前端状态（对照 MausBot）：
 *  - conversations：一条主对话 + 若干侧聊（用 + 新建，开局空白）+ 定时任务写的对话（只读）；
 *  - tasks：派出去的任务登记表，经 SSE 实时更新，右侧面板读它。
 */
import {
  createContext,
  useCallback,
  useContext,
  useEffect,
  ReactNode,
} from "react";
import { useQueryState } from "nuqs";
import { toast } from "sonner";
import {
  createSideConversation,
  deleteConversation,
  type Conversation,
  type HubTask,
  type QueuedMessage,
  renameConversation,
} from "@/lib/api/hub";
import { useConversationList } from "./use-conversation-list";
import { useTaskRegistry } from "./use-task-registry";

type HubState = {
  main: Conversation | null;
  /** 定时任务写的对话（每日简报）：只能看，不能发消息、不能删 */
  routines: Conversation[];
  sides: Conversation[];
  tasks: HubTask[];
  /** 每条对话的版本号：后台写入结果卡 / 合成答复时 +1 */
  revs: Record<string, number>;
  /** 每条对话忙的时候排着的消息 */
  queues: Record<string, QueuedMessage[]>;
  /** 此刻正在回复的对话 */
  running: string[];
  live: boolean;
  /** + 点下后、后端返回真实 id 前，列表里占位那条的临时 id（无则 null） */
  pendingSideId: string | null;
  createSide: () => Promise<Conversation | null>;
  deleteSide: (tid: string) => Promise<boolean>;
  renameSide: (tid: string, title: string) => Promise<void>;
  refreshConversations: () => Promise<void>;
};

const HubContext = createContext<HubState | undefined>(undefined);

/** 地址栏里此刻的对话。异步回调里用它，闭包里的 threadId 可能已经过时。 */
const threadIdInUrl = () =>
  new URLSearchParams(window.location.search).get("threadId");

/** 没改成只提示一声；改没改成都由调用方重读列表 */
async function rename(id: string, title: string) {
  try {
    await renameConversation(id, title);
  } catch (e) {
    toast.error("没有改成名字", {
      description: (e as Error).message,
      richColors: true,
    });
  }
}

export function HubProvider({ children }: { children: ReactNode }) {
  const [threadId, setThreadId] = useQueryState("threadId");
  const openMainByDefault = useCallback(
    (main: Conversation) => {
      if (!threadIdInUrl()) setThreadId(main.thread_id);
    },
    [setThreadId],
  );
  const list = useConversationList(openMainByDefault);
  const { main, routines, sides, placeholderId: pendingSideId } = list;
  const { tasks, revs, queues, running, live, forgetTasksOf } =
    useTaskRegistry();

  const createSide = async () => {
    if (!list.addPlaceholder()) return null;
    setThreadId(null); // 立刻切到空白对话区
    try {
      const side = await createSideConversation();
      list.settlePlaceholder(side);
      await setThreadId(side.thread_id);
      void list.refresh();
      return side;
    } catch (e) {
      list.settlePlaceholder(null);
      if (main) void setThreadId(main.thread_id);
      toast.error("新建侧聊失败", { description: String(e), richColors: true });
      return null;
    }
  };

  // 后端说「已不存在」（404，比如别处已删）也按删除成功处理，列表里不留死条目
  const deleteSide = async (id: string) => {
    try {
      await deleteConversation(id);
    } catch {
      return false; // 没删掉，条目留着
    }
    list.forgetSide(id);
    forgetTasksOf(id);
    if (threadIdInUrl() === id && main) setThreadId(main.thread_id);
    await list.refresh();
    return true;
  };

  // 当前打开的对话已不在列表里（别处删了/清库）→ 回到主对话，不停在 404 的空白页
  useEffect(() => {
    if (!threadId || !main || pendingSideId) return;
    if ([main, ...routines, ...sides].some((c) => c.thread_id === threadId))
      return;
    const timer = setTimeout(() => void setThreadId(main.thread_id), 300);
    return () => clearTimeout(timer);
  }, [threadId, main, routines, sides, pendingSideId, setThreadId]);

  return (
    <HubContext.Provider
      value={{
        main,
        routines,
        sides,
        tasks,
        revs,
        queues,
        running,
        live,
        pendingSideId,
        createSide,
        deleteSide,
        renameSide: (id, title) => rename(id, title).then(list.refresh),
        refreshConversations: list.refresh,
      }}
    >
      {children}
    </HubContext.Provider>
  );
}

export function useHub() {
  const hub = useContext(HubContext);
  if (!hub) throw new Error("useHub must be used within HubProvider");
  return hub;
}
