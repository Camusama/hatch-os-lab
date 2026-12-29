import { useEffect, useRef } from "react";
import { toast } from "sonner";
import { refusalOf } from "@/lib/refusal";
import { useStreamContext } from "@/providers/stream";

/**
 * 这一轮出错时弹一次提示；同一句错误在恢复之前不重复弹。
 * 审批卡已经决定过的不算出错：照实说一声，再重读对话（页面上那张是旧卡）。
 */
export function useStreamErrorToast(reread: () => void) {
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
    const refusal = refusalOf(message);
    if (refusal?.code === "already_decided") {
      toast.info(refusal.message, { closeButton: true });
      reread();
      return;
    }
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
