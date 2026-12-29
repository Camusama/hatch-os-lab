import { useEffect, useRef } from "react";
import { toast } from "sonner";
import { useStreamContext } from "@/providers/stream";

/** 这一轮出错时弹一次提示；同一句错误在恢复之前不重复弹。 */
export function useStreamErrorToast() {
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
    toast.error("这一轮出错了，请再试一次", {
      description: (
        <p>
          <strong>原因：</strong>
          <code>{message}</code>
        </p>
      ),
      richColors: true,
      closeButton: true,
    });
  }, [error]);
}
