import { useEffect, useRef } from "react";
import { useHub } from "@/providers/hub";

const REREAD_AFTER_MS = 300;

/**
 * 有些内容不是这个页面收着流得来的：子对话的结果卡、主对话的合成答复、别的页面上发起的那一轮。
 * 对话的版本号变了就重读一次；正在回复（busy）时先等它结束，不打断。
 * 自己这一轮结束也会让版本号变，页面上已经是最新的（isUpToDate）就不重读。
 */
export function useBackgroundUpdates({
  threadId,
  busy,
  isUpToDate,
  reread,
}: {
  threadId: string | null;
  busy: boolean;
  isUpToDate: () => Promise<boolean>;
  reread: () => void;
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
      if (!upToDate) reread();
    }, REREAD_AFTER_MS);
    return () => {
      off = true;
      clearTimeout(timer);
    };
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [rev, threadId, busy, hub.live]);
}
