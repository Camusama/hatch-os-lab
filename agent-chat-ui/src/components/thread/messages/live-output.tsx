import { useLayoutEffect, useRef, useSyncExternalStore } from "react";
import { onOutput, outputOf } from "@/lib/live-output";
import { useStreamContext } from "@/providers/stream";
import { codeBox } from "@/components/thread/markdown/code-box";

/** 命令还在跑时，它到目前为止说的话；结果出来就收起，由结果卡接着显示。 */
export function LiveOutput({ callId }: { callId: string }) {
  const { messages } = useStreamContext();
  const text = useSyncExternalStore(
    onOutput,
    () => outputOf(callId),
    () => "",
  );
  const box = useRef<HTMLDivElement>(null);
  useLayoutEffect(() => {
    if (box.current) box.current.scrollTop = box.current.scrollHeight;
  }, [text]);

  const finished = messages.some(
    (m) => m.type === "tool" && m.tool_call_id === callId,
  );
  if (!text || finished) return null;
  return (
    <div
      data-testid="live-output"
      className="px-3 pb-3"
    >
      <div className="text-ink-tertiary mb-0.5 text-[11px]">
        正在运行，目前的输出
      </div>
      <div
        ref={box}
        className={codeBox("max-h-40")}
      >
        {text}
      </div>
    </div>
  );
}
