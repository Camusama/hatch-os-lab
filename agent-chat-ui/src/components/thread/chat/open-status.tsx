import { useEffect, useState } from "react";
import { Button } from "@/components/ui/button";
import { useStreamContext } from "@/providers/stream";

/** 快的时候不显示「正在打开」，免得每次切换都闪一下 */
const SHOW_AFTER_MS = 800;

/** 读对话失败、手上又没有任何内容可看：这时要说明并给重试，而不是留一片空白。 */
export function useOpenFailed(threadId: string | null) {
  const { error, messages, isLoading, loadedThreadId } = useStreamContext();
  return (
    !!threadId &&
    loadedThreadId === threadId &&
    !!error &&
    !isLoading &&
    messages.length === 0
  );
}

/** 对话打开得慢、或没读出来时，盖在聊天区中间的一句话。 */
export function OpenStatus({
  threadId,
  onRetry,
}: {
  threadId: string | null;
  onRetry: () => void;
}) {
  const { loadedThreadId } = useStreamContext();
  const failed = useOpenFailed(threadId);
  const opening = !!threadId && loadedThreadId !== threadId;
  const [slow, setSlow] = useState(false);
  useEffect(() => {
    setSlow(false);
    if (!opening) return;
    const timer = setTimeout(() => setSlow(true), SHOW_AFTER_MS);
    return () => clearTimeout(timer);
  }, [opening, threadId]);

  if (!failed && !(opening && slow)) return null;
  return (
    <div
      role="status"
      data-testid="open-status"
      className="text-ink-tertiary absolute inset-x-0 top-[30%] z-10 flex flex-col items-center gap-3 px-4 text-center text-[15px]"
    >
      {failed ? (
        <>
          <p>这条对话暂时没读出来，内容还在，没有丢。</p>
          <Button
            variant="outline"
            onClick={onRetry}
          >
            重试
          </Button>
        </>
      ) : (
        <p>正在打开对话…</p>
      )}
    </div>
  );
}
