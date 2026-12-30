"use client";

import { loadArch, sleepVm, switchMachine } from "@/lib/api/system";
import { useCallback, useEffect, useRef, useState } from "react";
import { cn } from "@/lib/utils";
import { ArchInfo } from "./arch-info";
import { type Compute, ComputeSwitch, type RecentActions } from "./compute-switch";

type VmState = "running" | "sleeping" | "waking" | "going_to_sleep" | "stopped" | "unknown";
type MachineState = "awake" | "asleep" | "waking" | "going_to_sleep" | "unknown";
type Machine = {
  state: MachineState;
  idle_sleep_minutes: number;
  error?: string | null;
  last_wake?: { ready_s?: number } | null;
};
type Arch = {
  /** 这份数据是替哪条对话读的 */
  forThread?: string | null;
  /** 装着沙箱、文件服务这些的整台虚拟机；不归平台层管的部署没有这一行 */
  machine?: Machine | null;
  vm: { state: VmState; last_activity_at?: string | null; idle_sleep_minutes?: number; recent?: RecentActions };
  compute?: Compute;
  fs: {
    state: "connected" | "disconnected" | "asleep" | "waking" | "going_to_sleep";
    latency_ms?: number;
    pending_writes?: number;
    reason?: string;
    recent?: RecentActions;
  };
};

const VM_STATE: Record<VmState, { label: string; dot: string }> = {
  running: { label: "运行中", dot: "bg-success" },
  sleeping: { label: "休眠", dot: "bg-ink-tertiary/50" },
  waking: { label: "唤醒中…", dot: "bg-warning animate-pulse" },
  going_to_sleep: { label: "正在休眠…", dot: "bg-warning animate-pulse" },
  stopped: { label: "异常停止", dot: "bg-danger" },
  unknown: { label: "状态不明", dot: "bg-ink-tertiary/50" },
};

const MACHINE_STATE: Record<MachineState, { label: string; dot: string }> = {
  awake: VM_STATE.running,
  asleep: VM_STATE.sleeping,
  waking: VM_STATE.waking,
  going_to_sleep: VM_STATE.going_to_sleep,
  unknown: VM_STATE.unknown,
};

const FS_STATE = {
  asleep: { label: "随整台休眠", dot: "bg-ink-tertiary/50" },
  waking: VM_STATE.waking,
  going_to_sleep: VM_STATE.going_to_sleep,
  connected: { label: "已连接", dot: "bg-success" },
  disconnected: { label: "未连接", dot: "bg-danger" },
  unknown: { label: "状态不明", dot: "bg-ink-tertiary/50" },
};

const POLL_MS = 1000;
const pause = (ms: number) => new Promise((resolve) => setTimeout(resolve, ms));
const NOTICE_MS = 8000;

const timeAgo = (iso: string) => {
  const minutes = Math.floor((Date.now() - new Date(iso).getTime()) / 60000);
  if (minutes < 1) return "刚刚";
  if (minutes < 60) return `${minutes} 分钟前`;
  if (minutes < 24 * 60) return `${Math.floor(minutes / 60)} 小时前`;
  return `${Math.floor(minutes / (24 * 60))} 天前`;
};

const machineHint = (m: Machine) => {
  switch (m.state) {
    case "awake":
      return `里面都睡了、再闲满 ${m.idle_sleep_minutes} 分钟就整台休眠`;
    case "asleep":
      return m.error ? `上次没有叫醒：${m.error}` : "沙箱和文件都跟着睡了，用到时会自动唤醒";
    case "waking":
      return m.last_wake?.ready_s ? `上次用了约 ${Math.round(m.last_wake.ready_s)} 秒` : "整台冷启动，要几十秒";
    case "going_to_sleep":
      return "先把文件写完、交还，再停机";
    default:
      return "管开关的平台层没有应答";
  }
};

const vmHint = (vm: Arch["vm"]) => {
  switch (vm.state) {
    case "running":
      return [vm.last_activity_at && `${timeAgo(vm.last_activity_at)}用过`, vm.idle_sleep_minutes && `闲置 ${vm.idle_sleep_minutes} 分钟自动休眠`]
        .filter(Boolean)
        .join(" · ");
    case "sleeping":
      return "需要跑东西时会自动唤醒";
    case "stopped":
      return "没有走休眠流程就停了，不会自动唤醒";
    case "unknown":
      return "后台暂时查不到它的状态";
    default:
      return "";
  }
};

const fsHint = (fs: Arch["fs"]) => {
  if (fs.state === "asleep") return "要读写时会先叫醒整台 VM，沙箱不用醒";
  if (fs.state === "disconnected") return fs.reason ?? "";
  if (fs.state !== "connected") return "";
  return fs.pending_writes ? `${fs.pending_writes} 个写入正在排队` : `不经过沙箱 · ${fs.latency_ms} ms`;
};

/** 一层一行：名字、说明图标、状态灯、状态；右边可以放按钮 */
function Row({ id, name, state, dot, label, hint, children }: {
  id: "machine" | "vm" | "fs";
  name: string;
  state: string;
  dot: string;
  label: string;
  hint: string;
  children?: React.ReactNode;
}) {
  return (
    <div data-testid={`arch-${id}`} data-state={state} className="flex items-center gap-2">
      <div className="min-w-0 flex-1">
        <div className="flex items-center gap-1.5 text-[13px] leading-5">
          <span className="font-medium">{name}</span>
          {id !== "machine" && <ArchInfo id={id} name={name} />}
          <span className={cn("size-2 shrink-0 rounded-full", dot)} />
          <span aria-live="polite">{label}</span>
        </div>
        {hint && <div className="text-ink-tertiary text-[11px] leading-4">{hint}</div>}
      </div>
      {children}
    </div>
  );
}

const ACTION_LABEL: Record<string, string> = { exec: "运行", skill: "技能", read: "读了", list: "看了目录", write: "写了" };

/** 最近 3 条真实动作，新的在上；后端执行成功才记，随状态一起刷新。太长的截断，完整命令在任务卡里。 */
function RecentList({ id, title, items, empty }: { id: string; title?: string; items?: RecentActions; empty: string }) {
  const heading = title && <div className="text-ink-tertiary text-[11px] leading-4">{title}</div>;
  if (!items?.length)
    return (
      <div data-testid={`arch-${id}-recent`} className="text-ink-tertiary -mt-1.5 text-[11px] leading-4">
        {title && `${title}：`}
        {items ? empty : "最近的动作暂时读不到"}
      </div>
    );
  return (
    <div data-testid={`arch-${id}-recent`} className="-mt-1 space-y-0.5">
      {heading}
      <ul className="border-edge space-y-0.5 border-l-[0.5px] pl-2.5 text-[11px] leading-4">
        {items.map((e) => (
          <li key={e.id} className="flex items-baseline gap-1.5">
            <span className="text-ink-tertiary shrink-0">{ACTION_LABEL[e.op] ?? e.op}</span>
            <span className="text-ink-secondary min-w-0 flex-1 truncate font-mono">{e.detail}</span>
            <span className="text-ink-tertiary shrink-0">{timeAgo(e.at)}</span>
          </li>
        ))}
      </ul>
    </div>
  );
}

/** 只看这条对话（含它派出去的任务）在当前选中那一端的最近命令；没得选的对话按默认端（沙箱）。 */
function recentOf(arch: Arch | null): { id: string; title: string; items?: RecentActions } {
  switch (arch?.compute?.current) {
    case "host":
      return { id: "host", title: "这条对话在本地电脑上最近的命令", items: arch.compute.recent.host };
    case "cloud":
      return { id: "cloud", title: "这条对话在云端最近的命令", items: arch.compute.recent.cloud };
    default:
      return { id: "vm", title: "这条对话在沙箱里最近的命令", items: arch?.vm?.recent };
  }
}

/** 每秒看一次实况，读不到就明说，不沿用旧值。 */
function useArch(threadId: string | null) {
  const [arch, setArch] = useState<Arch | null>(null);
  const [failed, setFailed] = useState(false);
  const latestRequest = useRef(0);
  const hurry = useRef(false);

  const refresh = useCallback(async () => {
    const request = ++latestRequest.current; // 慢的旧请求回来得晚，不许盖掉新的
    try {
      const next = await loadArch<Arch>(threadId);
      if (request !== latestRequest.current) return;
      setArch({ ...next, forThread: threadId });
      setFailed(false);
    } catch {
      if (request === latestRequest.current) setFailed(true);
    }
  }, [threadId]);

  // 切换状态通常只有一两秒，所以每秒准点看一次（答得慢就答完马上再看，不另外歇一秒）；
  // 用户刚点了休眠时连着看，本地容器常常不到一秒就停好了。页面不可见时不问
  useEffect(() => {
    let off = false;
    const loop = async () => {
      while (!off) {
        const asked = Date.now();
        if (!document.hidden) await refresh();
        do await pause(50);
        while (!off && !hurry.current && Date.now() - asked < POLL_MS);
      }
    };
    void loop();
    return () => {
      off = true;
    };
  }, [refresh]);

  /** 发一个会改变状态的请求；没回来之前连着看，过程才看得到 */
  const follow = useCallback(async (request: () => Promise<unknown>) => {
    hurry.current = true;
    try {
      await request();
    } finally {
      hurry.current = false;
    }
  }, []);

  return { arch: failed ? null : arch, loading: !arch && !failed, refresh, follow };
}

/** 行尾的小按钮 */
function RowButton({ id, disabled, onClick, children }: {
  id: string;
  disabled: boolean;
  onClick: () => void;
  children: React.ReactNode;
}) {
  return (
    <button
      type="button"
      data-testid={id}
      disabled={disabled}
      onClick={onClick}
      className="ring-ink/20 hover:bg-ink/[0.05] shrink-0 rounded-md px-2.5 py-1 text-xs ring-[0.5px] disabled:opacity-40"
    >
      {children}
    </button>
  );
}

/** 架构状态：整台 VM 与沙箱的睡醒、文件层连接，全部来自后端 /hub/arch 的实况。 */
export function ArchStatus({ threadId }: { threadId: string | null }) {
  const { arch, loading, refresh, follow } = useArch(threadId);
  const [busy, setBusy] = useState(false);
  const [notice, setNotice] = useState("");

  // 「有任务在进行」这类说明很快会过期，不一直挂着
  useEffect(() => {
    if (!notice) return;
    const timer = setTimeout(() => setNotice(""), NOTICE_MS);
    return () => clearTimeout(timer);
  }, [notice]);

  const act = async (request: () => Promise<unknown>) => {
    setBusy(true);
    setNotice("");
    try {
      await request();
    } catch (e) {
      setNotice((e as Error).message);
    }
    await refresh();
    setBusy(false);
  };

  const vm: Arch["vm"] = arch?.vm ?? { state: "unknown" };
  const machine = arch?.machine;
  const fs = arch?.fs;
  const fsState = fs?.state ?? "unknown";
  const stale = !!arch && arch.forThread !== threadId;
  const end = recentOf(arch);
  return (
    <section data-testid="arch-status" className="border-edge shrink-0 space-y-2.5 border-b-[0.5px] px-4 pt-4 pb-3.5">
      <h2 className="text-[15px] font-medium">架构状态</h2>
      {machine && (
        <Row
          id="machine"
          name="整台 VM"
          state={machine.state}
          dot={MACHINE_STATE[machine.state].dot}
          label={MACHINE_STATE[machine.state].label}
          hint={machineHint(machine)}
        >
          {machine.state === "asleep" || machine.state === "waking" ? (
            <RowButton id="machine-wake" disabled={busy || machine.state !== "asleep"} onClick={() => void act(() => switchMachine("wake"))}>
              唤醒
            </RowButton>
          ) : (
            <RowButton id="machine-sleep" disabled={busy || machine.state !== "awake"} onClick={() => void act(() => switchMachine("sleep"))}>
              休眠
            </RowButton>
          )}
        </Row>
      )}
      <Row
        id="vm"
        name="沙箱"
        state={loading ? "loading" : vm.state}
        dot={VM_STATE[vm.state].dot}
        label={loading ? "读取中…" : VM_STATE[vm.state].label}
        hint={loading ? "" : vmHint(vm)}
      >
        <RowButton id="vm-sleep" disabled={busy || vm.state !== "running"} onClick={() => void act(() => follow(sleepVm))}>
          休眠
        </RowButton>
      </Row>
      {notice && <div role="alert" className="text-danger text-xs">{notice}</div>}
      <ComputeSwitch threadId={threadId} compute={arch?.compute} stale={stale} follow={follow} onSwitched={refresh} />
      {!loading && !stale && <RecentList id={end.id} title={arch ? end.title : undefined} items={end.items} empty="还没有记录" />}
      <Row
        id="fs"
        name="文件（FS）"
        state={loading ? "loading" : fsState}
        dot={FS_STATE[fsState].dot}
        label={loading ? "读取中…" : FS_STATE[fsState].label}
        hint={fs ? fsHint(fs) : ""}
      />
      {fs && <RecentList id="fs" items={fs.recent} empty="还没有读写文件的记录" />}
    </section>
  );
}
