"use client";

import { useEffect, useState } from "react";
import * as DialogPrimitive from "@radix-ui/react-dialog";
import { Bug, LoaderCircle, XIcon } from "lucide-react";
import { useQueryState } from "nuqs";
import { messageDebug } from "@/lib/api/hub";
import { TooltipIconButton } from "../tooltip-icon-button";
import type { DebugData } from "./debug-data";
import { DebugReport } from "./debug-report";

/** 只在弹窗开着时存在：打开才取，关掉就中断。 */
function DebugLoader({
  threadId,
  messageId,
}: {
  threadId: string;
  messageId: string;
}) {
  const [data, setData] = useState<DebugData | null>(null);
  const [error, setError] = useState<string | null>(null);
  useEffect(() => {
    const abort = new AbortController();
    messageDebug<DebugData>(threadId, messageId, abort.signal)
      .then(setData)
      .catch((e) => {
        if (!abort.signal.aborted)
          setError(e instanceof Error ? e.message : String(e));
      });
    return () => abort.abort();
  }, [threadId, messageId]);

  if (error)
    return (
      <p
        role="alert"
        className="text-danger text-sm"
      >
        读取失败：{error}
      </p>
    );
  if (!data)
    return (
      <p className="text-ink-secondary flex items-center gap-2 text-sm">
        <LoaderCircle className="size-4 animate-spin" />
        正在读取运行记录…
      </p>
    );
  return <DebugReport data={data} />;
}

/** 单条消息的「运行记录」按钮和弹窗：展示这条消息所属那一轮的真实记录。 */
export function DebugButton({ messageId }: { messageId?: string }) {
  const [threadId] = useQueryState("threadId");
  const [open, setOpen] = useState(false);
  if (!threadId || !messageId) return null;
  return (
    <DialogPrimitive.Root
      open={open}
      onOpenChange={setOpen}
    >
      <TooltipIconButton
        tooltip="运行记录"
        variant="ghost"
        data-testid="debug-button"
        onClick={() => setOpen(true)}
      >
        <Bug />
      </TooltipIconButton>
      <DialogPrimitive.Portal>
        <DialogPrimitive.Overlay className="data-[state=open]:animate-in data-[state=open]:fade-in-0 fixed inset-0 z-50 bg-black/50" />
        <DialogPrimitive.Content
          data-testid="debug-dialog"
          aria-describedby={undefined}
          className="bg-app text-ink ring-ink/10 shadow-float fixed top-1/2 left-1/2 z-50 flex h-[88vh] w-[min(60rem,94vw)] -translate-x-1/2 -translate-y-1/2 flex-col overflow-hidden rounded-2xl ring-[0.5px] outline-none"
        >
          <div className="border-edge flex shrink-0 items-center justify-between border-b-[0.5px] px-5 py-3">
            <DialogPrimitive.Title className="text-sm font-semibold">
              运行记录 · 这条消息所属的一轮（原始数据）
            </DialogPrimitive.Title>
            <DialogPrimitive.Close className="text-ink-secondary hover:text-ink rounded-md p-1">
              <XIcon className="size-4" />
              <span className="sr-only">关闭</span>
            </DialogPrimitive.Close>
          </div>
          <div className="flex min-h-0 flex-1 flex-col gap-6 overflow-y-auto px-5 py-4">
            <DebugLoader
              threadId={threadId}
              messageId={messageId}
            />
          </div>
        </DialogPrimitive.Content>
      </DialogPrimitive.Portal>
    </DialogPrimitive.Root>
  );
}
