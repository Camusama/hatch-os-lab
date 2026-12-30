import { useEffect, useRef } from "react";
import { toast } from "sonner";
import { refusalOf } from "@/lib/refusal";
import { runIsGone, wasStopped } from "@/lib/running-run";
import { useStreamContext } from "@/providers/stream";

/** 点了审批卡但没有执行：已经决定过、卡已经不在了、过期了、暂时查不到卡。 */
const REREAD = new Set(["already_decided", "card_gone", "card_not_checked", "card_expired", "scope_not_offered"]);

/**
 * 这一轮出错时弹一次提示；同一句错误在恢复之前不重复弹。
 * 这次点击没有执行的不算出错：照实说一声，再重读对话（页面上那张可能是旧卡）。
 * 这一轮被点了停止、或刷新后想接的那一轮后台已经没有了，也不算出错：重读就行。
 */
export function useStreamErrorToast(
  reread: () => void,
  /** 对话没读出来：聊天区中间已经写着，不再弹 */
  openFailed: boolean,
) {
  const { error } = useStreamContext();
  const shownMessage = useRef<string | undefined>(undefined);
  useEffect(() => {
    if (!error) {
      shownMessage.current = undefined;
      return;
    }
    const message = (error as { message?: string }).message;
    if (!message || shownMessage.current === message) return;
    shownMessage.current = message;
    if (wasStopped(error) || runIsGone(message)) {
      reread();
      return;
    }
    const refusal = refusalOf(message);
    if (refusal?.code === "must_queue") {
      reread(); // 消息由 use-message-sender 改成排队，页面上的可能已经旧了
      return;
    }
    if (refusal && REREAD.has(refusal.code)) {
      toast.info(refusal.message, { closeButton: true });
      reread();
      return;
    }
    if (openFailed) return;
    toast.error("这一轮出错了，请再试一次", {
      description: (
        <p>
          <strong>原因：</strong>
          {refusal ? refusal.message : <code>{message}</code>}
        </p>
      ),
      richColors: true,
      closeButton: true,
    });
    // reread 每次渲染都是新的，只在错误变化时看
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [error]);
}
