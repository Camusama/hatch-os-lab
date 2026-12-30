"use client";

import { useEffect, useState } from "react";
import { switchCompute } from "@/lib/api/system";
import { cn } from "@/lib/utils";

export type RecentActions = { id: number; at: string; op: string; detail: string }[] | null;
export type Compute = {
  /** 当前对话选的端；不是能切的对话时为 null */
  current: string | null;
  options: { id: string; label: string; ready: boolean; reason: string }[];
  recent: { host: RecentActions; cloud: RecentActions };
};

const HINT: Record<string, string> = {
  sandbox: "命令在沙箱里跑，碰不到你的 Mac",
  host: "命令在你的 Mac 上跑、不在沙箱里，用单独的低权限账号，每条新命令都要你先批准",
  cloud: "命令在云端机器上跑",
};
const NOTICE_MS = 8000;

/** 这条对话的命令在哪一端跑：看得见，点着切。没配好的那一端如实标出来，点不了。 */
export function ComputeSwitch({ threadId, compute, stale, onSwitched }: {
  threadId: string | null;
  compute?: Compute;
  /** 刚换了对话、新的还没读回来：不拿上一条对话的选择冒充 */
  stale: boolean;
  onSwitched: () => Promise<void>;
}) {
  const [busy, setBusy] = useState(false);
  const [notice, setNotice] = useState("");
  useEffect(() => {
    if (!notice) return;
    const timer = setTimeout(() => setNotice(""), NOTICE_MS);
    return () => clearTimeout(timer);
  }, [notice]);

  const current = stale ? null : (compute?.current ?? null);
  const choose = async (id: string) => {
    if (!threadId || id === current) return;
    setBusy(true);
    setNotice("");
    try {
      await switchCompute(threadId, id);
    } catch (e) {
      setNotice((e as Error).message);
    }
    await onSwitched();
    setBusy(false);
  };

  if (!compute) return null;
  return (
    <div data-testid="compute-switch" data-current={current ?? ""} className="space-y-1">
      <div className="text-[13px] leading-5 font-medium">这条对话的命令在哪跑</div>
      <div role="radiogroup" aria-label="命令在哪跑" className="ring-ink/20 flex rounded-md p-0.5 ring-[0.5px]">
        {compute.options.map((o) => (
          <button
            key={o.id}
            type="button"
            role="radio"
            aria-checked={o.id === current}
            data-testid={`compute-${o.id}`}
            disabled={busy || !current || !o.ready}
            title={o.reason || HINT[o.id]}
            onClick={() => void choose(o.id)}
            className={cn(
              "min-h-7 flex-1 rounded-[5px] px-1.5 py-1 text-xs",
              o.id === current ? "bg-ink text-app" : "enabled:hover:bg-ink/[0.05] disabled:opacity-50",
            )}
          >
            {o.label}
            {!o.ready && (o.id === "host" ? "（未连接）" : "（未配置）")}
          </button>
        ))}
      </div>
      <div className="text-ink-tertiary text-[11px] leading-4">
        {current ? `${HINT[current]}。两端的文件互相看不见，也不同步。` : stale ? "读取中…" : "这条对话不能切换。"}
      </div>
      {notice && <div role="alert" className="text-danger text-xs">{notice}</div>}
    </div>
  );
}
