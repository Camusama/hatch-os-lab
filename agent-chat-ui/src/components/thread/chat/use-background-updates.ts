import { useEffect, useRef } from "react";
import { useHub } from "@/providers/hub";

const REREAD_AFTER_MS = 300;
/** 先离开再回来，中间要隔开一次渲染，SDK 才会重新拉这条线程 */
const REOPEN_AFTER_MS = 80;

/** 重读当前对话。 */
export function reopenThread(
  threadId: string | null,
  openThread: (id: string | null) => void,
) {
  openThread(null);
  setTimeout(() => openThread(threadId), REOPEN_AFTER_MS);
}

/**
 * 子对话的结果卡、全部结束后主对话的合成答复，都是后端直接写进对话的，前端没有在流式接收。
 * 对话的版本号变了就重读一次；正在回复或有消息排队（busy）时先等它结束，不打断。
 */
export function useBackgroundUpdates({
  threadId,
  busy,
  openThread,
}: {
  threadId: string | null;
  busy: boolean;
  openThread: (id: string | null) => void;
}) {
  const hub = useHub();
  const rev = threadId ? (hub.revs[threadId] ?? 0) : 0;
  const seen = useRef<{ threadId: string | null; rev: number; live: boolean }>({
    threadId: null,
    rev: 0,
    live: false,
  });
  useEffect(() => {
    // 切换对话、或任务流刚连上：只记基线，不重读
    if (seen.current.threadId !== threadId || !seen.current.live) {
      if (threadId) seen.current = { threadId, rev, live: hub.live };
      return;
    }
    if (!threadId || seen.current.rev === rev || busy) return;
    const timer = setTimeout(() => {
      seen.current = { threadId, rev, live: true };
      reopenThread(threadId, openThread);
    }, REREAD_AFTER_MS);
    return () => clearTimeout(timer);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [rev, threadId, busy, hub.live]);
}
