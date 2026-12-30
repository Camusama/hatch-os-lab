"use client";

import { useEffect, useState } from "react";
import { sleepCloud, switchCompute } from "@/lib/api/system";
import { cn } from "@/lib/utils";

export type RecentActions = { id: number; at: string; op: string; detail: string }[] | null;
export type Compute = {
  /** 当前对话选的端；不是能切的对话时为 null */
  current: string | null;
  options: { id: string; label: string; ready: boolean; reason: string }[];
  recent: { host: RecentActions; cloud: RecentActions };
  /** 云端机器的实况，只有这条对话在用云端时才有 */
  machine?: "running" | "sleeping" | "waking" | "going_to_sleep" | "absent" | "unknown" | null;
};

const HINT: Record<string, string> = {
  sandbox: "命令在沙箱里跑，碰不到你的 Mac",
  host: "命令在你的 Mac 上跑、不在沙箱里，用单独的低权限账号，每条新命令都要你先批准",
  cloud: "命令在云端机器上跑，碰不到你的 Mac；文件一直留在那台机器上",
};
const MACHINE = {
  running: "运行中，闲置 30 秒自动休眠",
  sleeping: "休眠，需要跑东西时会自动唤醒",
  waking: "唤醒中…",
  going_to_sleep: "正在休眠…",
  absent: "还没建，跑第一条命令时会建",
  unknown: "状态不明，后台暂时查不到",
};
/** 选不了的原因压成按钮上的几个字，全文在悬停提示里 */
const unready = (o: { id: string; reason: string }) =>
  o.id === "host" ? "（未连接）" : o.reason.startsWith("未配置") ? "（未配置）" : "（连不上）";
const NOTICE_MS = 8000;

/** 这条对话的命令在哪一端跑：看得见，点着切。没配好的那一端如实标出来，点不了。 */
export function ComputeSwitch({ threadId, compute, stale, follow, onSwitched }: {
  threadId: string | null;
  compute?: Compute;
  /** 刚换了对话、新的还没读回来：不拿上一条对话的选择冒充 */
  stale: boolean;
  /** 发请求，没回来之前面板连着刷新 */
  follow: (request: () => Promise<unknown>) => Promise<void>;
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
  const act = async (request: () => Promise<unknown>) => {
    setBusy(true);
    setNotice("");
    try {
      await follow(request);
    } catch (e) {
      setNotice((e as Error).message);
    }
    await onSwitched();
    setBusy(false);
  };
  const choose = (id: string) => {
    if (threadId && id !== current) void act(() => switchCompute(threadId, id));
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
            onClick={() => choose(o.id)}
            className={cn(
              "min-h-7 flex-1 rounded-[5px] px-1.5 py-1 text-xs",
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
      {current === "cloud" && compute.machine && (
        <div data-testid="cloud-machine" data-state={compute.machine} className="flex items-center gap-2 text-[11px] leading-4">
          <span className="text-ink-tertiary min-w-0 flex-1">云端机器：{MACHINE[compute.machine]}</span>
          <button
            type="button"
            data-testid="cloud-sleep"
            disabled={busy || compute.machine !== "running"}
            onClick={() => void act(() => sleepCloud(threadId))}
            className="ring-ink/20 hover:bg-ink/[0.05] shrink-0 rounded-md px-2 py-0.5 ring-[0.5px] disabled:opacity-40"
          >
            休眠
          </button>
        </div>
      )}
      {notice && <div role="alert" className="text-danger text-xs">{notice}</div>}
    </div>
  );
}
