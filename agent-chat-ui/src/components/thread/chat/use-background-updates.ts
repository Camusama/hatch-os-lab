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
 * 有些内容不是这个页面收着流得来的：子对话的结果卡、主对话的合成答复、别的页面上发起的那一轮。
 * 对话的版本号变了就重读一次；正在回复或有消息排队（busy）时先等它结束，不打断。
 * 自己这一轮结束也会让版本号变，页面上已经是最新的（isUpToDate）就不重读，免得闪一下。
 */
export function useBackgroundUpdates({
  threadId,
  busy,
  isUpToDate,
  openThread,
}: {
  threadId: string | null;
  busy: boolean;
  isUpToDate: () => Promise<boolean>;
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
    let off = false;
    const timer = setTimeout(async () => {
      const upToDate = await isUpToDate().catch(() => false); // 查不到就照旧重读
      if (off) return;
      seen.current = { threadId, rev, live: true };
      if (!upToDate) reopenThread(threadId, openThread);
    }, REREAD_AFTER_MS);
    return () => {
      off = true;
      clearTimeout(timer);
    };
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [rev, threadId, busy, hub.live]);
}
