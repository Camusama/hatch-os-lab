"use client";

import { useEffect, useState } from "react";
import { switchCompute } from "@/lib/api/system";
import { cn } from "@/lib/utils";

export type RecentActions = { id: number; at: string; op: string; detail: string }[] | null;
export type Compute = {
  /** 当前对话选的端；不是能切的对话时为 null */
  current: string | null;
  options: { id: string; label: string; ready: boolean; reason: string }[];
  recent: { cloud: RecentActions; microvm: RecentActions; hatch_cloud: RecentActions };
  /** 外面那台机器的实况，只有这条对话在用它时才有 */
  machine?: "running" | "sleeping" | "waking" | "going_to_sleep" | "absent" | "unknown" | null;
};

const HINT: Record<string, string> = {
  microvm: "机器随用随换；整个家目录 ~ 存在 R2，装在 ~ 里的工具和登录，换了机器也在",
  cloud: "Sprites 的一台云端机器；文件和装好的软件都在它自己的盘上",
  hatch_cloud: "整套 HatchOS 装在一台 Sprites 里，用来复现 Muse；命令先过里面的审批再进沙箱，记忆索引也在里面",
  sandbox: "这台 Mac 上的一整台虚拟机，用来探索怎么复现 Muse，平时不用选",
};
/** 选不了的原因压成按钮上的几个字，全文在悬停提示里 */
const unready = (o: { reason: string }) =>
  o.reason.startsWith("未配置") ? "（未配置）" : "（连不上）";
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
      <div role="radiogroup" aria-label="命令在哪跑" className="border-ink/20 bg-ink/20 grid grid-cols-2 gap-px overflow-hidden rounded-md border">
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
              "min-h-8 px-1.5 py-1 text-xs -outline-offset-2",
              o.id === current ? "bg-ink text-app" : "bg-panel enabled:hover:text-ink-secondary disabled:text-ink-tertiary",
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
