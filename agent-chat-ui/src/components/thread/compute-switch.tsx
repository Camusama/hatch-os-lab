"use client";

import { useEffect, useState } from "react";
import { switchCompute } from "@/lib/api/system";
import { cn } from "@/lib/utils";

export type RecentActions = { id: number; at: string; op: string; detail: string }[] | null;
export type Compute = {
  /** 当前对话选的端；不是能切的对话时为 null */
  current: string | null;
  options: { id: string; label: string; ready: boolean; reason: string }[];
  recent: { host: RecentActions; cloud: RecentActions; microvm: RecentActions };
  /** E2B 或 Sprites 那台机器的实况，只有这条对话在用它时才有 */
  machine?: "running" | "sleeping" | "waking" | "going_to_sleep" | "absent" | "unknown" | null;
};

const HINT: Record<string, string> = {
  microvm: "命令在一台用完就停的微型虚拟机里跑，碰不到你的 Mac；文件存在 R2，机器不开也能看和改",
  sandbox: "命令在 HatchOS VM 里跑，一台完整的 Linux，碰不到你的 Mac",
  host: "命令在你的 Mac 上跑、不在沙箱里，用单独的低权限账号，每条新命令都要你先批准",
  cloud: "命令在 Sprites 的云端机器上跑，碰不到你的 Mac；文件一直留在那台机器上",
};
/** 选不了的原因压成按钮上的几个字，全文在悬停提示里 */
const unready = (o: { id: string; reason: string }) =>
  o.id === "host" ? "（未连接）" : o.reason.startsWith("未配置") ? "（未配置）" : "（连不上）";
const NOTICE_MS = 8000;

/** 这条对话的命令在哪一端跑：看得见，点着切。没配好的那一端如实标出来，点不了。 */
export function ComputeSwitch({ threadId, compute, stale, onSwitched }: {
  threadId: string | null;
  compute?: Compute;
  /** 刚换了对话、新的还没读回来：不拿上一条对话的选择冒充 */
  stale: boolean;
  /** 后台确认换到了哪一端 */
  onSwitched: (compute: string) => void;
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
      onSwitched((await switchCompute(threadId, id)).compute);
    } catch (e) {
      setNotice((e as Error).message);
    }
    setBusy(false);
  };

  if (!compute) return null;
  return (
    <div data-testid="compute-switch" data-current={current ?? ""} className="space-y-1">
      <div className="text-[13px] leading-5 font-medium">这条对话的命令在哪跑</div>
      <div role="radiogroup" aria-label="命令在哪跑" className="border-ink/20 grid grid-cols-2 overflow-hidden rounded-md border">
        {compute.options.map((o, i) => (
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
              // 分隔线：左列画右边，第二行起画上边
              "border-ink/20 min-h-8 px-1.5 py-1 text-xs -outline-offset-2",
              i % 2 === 0 && "border-r",
              i > 1 && "border-t",
              o.id === current ? "bg-ink text-app" : "enabled:hover:bg-ink/[0.05] disabled:opacity-50",
            )}
          >
            {o.label}
            {!o.ready && unready(o)}
          </button>
        ))}
      </div>
      <div className="text-ink-tertiary text-[11px] leading-4">
        {current ? `${HINT[current]}。各端的文件互相看不见，也不同步。` : stale ? "读取中…" : "这条对话不能切换。"}
      </div>
      {notice && <div role="alert" className="text-danger text-xs">{notice}</div>}
    </div>
  );
}
