import { useEffect, useRef, useState } from "react";
import { toast } from "sonner";
import { stopReply } from "@/lib/api/hub";
import { forgetRun, runningRun } from "@/lib/running-run";

/** 刚发出去就点停止时，这一轮的编号可能还没回来，最多等这么久 */
const RUN_ID_WAIT_MS = 5000;

async function waitForRunId(threadId: string) {
  const until = Date.now() + RUN_ID_WAIT_MS;
  while (!runningRun(threadId) && Date.now() < until)
    await new Promise((done) => setTimeout(done, 100));
  return runningRun(threadId);
}

/**
 * 停止键：让后台取消这一轮，后台确认停下才显示「已停止」；没停成就照实说，回复照样接着显示。
 * SDK 自带的 stop 只断开页面，后台会接着跑，所以这里只拿它收尾。
 */
export function useStopReply(
  threadId: string | null,
  detach: () => Promise<void>,
) {
  const [stopping, setStopping] = useState(false);
  const latest = useRef({ threadId, detach });
  useEffect(() => {
    latest.current = { threadId, detach };
  });

  const stop = async () => {
    if (!threadId || stopping) return;
    setStopping(true);
    try {
      const runId = await waitForRunId(threadId);
      if (!runId) throw new Error("没有查到正在跑的是哪一轮");
      const end = await stopReply(threadId, runId);
      // 还停在这条对话、流也还是这一轮：断开并重读。已经换了对话或流先结束了，就别动现在这条
      if (
        latest.current.threadId === threadId &&
        runningRun(threadId) === runId
      ) {
        forgetRun(threadId, runId); // 先删，否则 SDK 会自己再取消一次
        await latest.current.detach();
      }
      if (end.stopped)
        toast.success("已停止", {
          description: `后面的步骤不会再做，${
            end.command_unsure
              ? "但机器里正在跑的命令没能确认停下，可能照样做完"
              : "机器里正在跑的命令也停了"
          }；已经派出去的任务不受影响。`,
          closeButton: true,
        });
      else toast.info("这一轮刚好已经结束，没有要停的", { closeButton: true });
    } catch (e) {
      toast.error("没有停下来，后台可能还在继续", {
        description: `请再点一次停止。原因：${(e as Error).message}`,
        richColors: true,
        closeButton: true,
      });
    } finally {
      setStopping(false);
    }
  };
  return { stopping, stop };
}
