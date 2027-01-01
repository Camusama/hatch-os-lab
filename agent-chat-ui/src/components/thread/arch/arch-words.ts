/** 架构状态面板里各层的状态：数据长什么样、每种状态显示什么字。 */
import type { Compute, RecentActions } from "./compute-switch";

type VmState = "running" | "sleeping" | "waking" | "going_to_sleep" | "stopped" | "unknown";
type MachineState = "awake" | "asleep" | "waking" | "going_to_sleep" | "unknown";
type Machine = {
  state: MachineState;
  idle_sleep_minutes: number;
  error?: string | null;
  last_wake?: { ready_s?: number } | null;
  /** 换过新机器才有：现在是第几台、什么时候换上的（秒） */
  machine?: { number: number; since: number } | null;
};
/** 这条对话最近一次机器断开又接上；字段见后端 agent/compute/recovery.py */
export type Cut = {
  at: string;
  env: string;
  /** 命令跑到一半断的；false 是两条命令之间断的 */
  during: boolean;
  /** 文件在不在固定存储里 */
  apart: boolean;
  /** 断的时候这一轮已经存好几个文件；没对出来是 null */
  saved: number | null;
  files: string[] | null;
  seconds: number;
  error: string | null;
};
export type Arch = {
  /** 这份数据是替哪条对话读的 */
  forThread?: string | null;
  /** 装着沙箱、安全盒这些的整台虚拟机；不归平台层管的部署没有这一行 */
  machine?: Machine | null;
  vm: { state: VmState; last_activity_at?: string | null; idle_sleep_minutes?: number; recent?: RecentActions };
  compute?: Compute;
  cut?: Cut | null;
  fs: {
    state: "connected" | "disconnected" | "asleep" | "waking" | "going_to_sleep";
    latency_ms?: number;
    reason?: string;
    recent?: RecentActions;
  };
};

export const VM_STATE: Record<VmState, { label: string; dot: string }> = {
  running: { label: "运行中", dot: "bg-success" },
  sleeping: { label: "休眠", dot: "bg-ink-tertiary/50" },
  waking: { label: "唤醒中…", dot: "bg-warning animate-pulse" },
  going_to_sleep: { label: "正在休眠…", dot: "bg-warning animate-pulse" },
  stopped: { label: "异常停止", dot: "bg-danger" },
  unknown: { label: "状态不明", dot: "bg-ink-tertiary/50" },
};

export const MACHINE_STATE: Record<MachineState, { label: string; dot: string }> = {
  awake: VM_STATE.running,
  asleep: VM_STATE.sleeping,
  waking: VM_STATE.waking,
  going_to_sleep: VM_STATE.going_to_sleep,
  unknown: VM_STATE.unknown,
};

export const FS_STATE = {
  asleep: { label: "随整台休眠", dot: "bg-ink-tertiary/50" },
  waking: VM_STATE.waking,
  going_to_sleep: VM_STATE.going_to_sleep,
  connected: { label: "已连接", dot: "bg-success" },
  disconnected: { label: "未连接", dot: "bg-danger" },
  unknown: { label: "状态不明", dot: "bg-ink-tertiary/50" },
};

export type CloudState = NonNullable<Compute["machine"]>;
/** checking：刚换到这一端，实况还没回来 */
export const CLOUD_STATE: Record<CloudState | "checking", { label: string; dot: string; hint: string }> = {
  running: { ...VM_STATE.running, hint: "闲置 30 秒自动休眠" },
  sleeping: { ...VM_STATE.sleeping, hint: "需要跑东西时会自动唤醒" },
  waking: { ...VM_STATE.waking, hint: "" },
  going_to_sleep: { ...VM_STATE.going_to_sleep, hint: "" },
  checking: { label: "查看中…", dot: "bg-ink-tertiary/50", hint: "" },
  absent: { label: "还没建", dot: "bg-ink-tertiary/50", hint: "跑第一条命令时会开一台" },
  unknown: { ...VM_STATE.unknown, hint: "后台暂时查不到它的状态" },
};

/** 文件这一行：在哪，接没接上 */
export const workFolder = (arch: Arch, end: string): { name: string; state: string; dot: string; label: string; hint: string } => {
  if (end !== "sandbox") {
    const name = end === "microvm" ? "家目录 ~" : "工作文件夹";
    const ready = arch.compute?.options.find((o) => o.id === end);
    if (!ready?.ready) return { name, state: "disconnected", ...FS_STATE.disconnected, hint: ready?.reason ?? "" };
    if (end === "cloud") return { name, state: "connected", ...FS_STATE.connected, hint: "在这台机器自己的盘上，睡了醒了都在" };
    return { name, state: "connected", ...FS_STATE.connected, hint: arch.compute?.machine === "running" ? "存在 R2，挂成 E2B 里的 ~；换了机器接着用" : "存在 R2，下次开机器时接上；要看文件会先叫醒它" };
  }
  const name = "工作文件夹";
  if (arch.fs.state !== "connected") return { name, state: arch.fs.state, ...FS_STATE[arch.fs.state], hint: "" };
  return { name, state: "connected", ...FS_STATE.connected, hint: arch.vm.state === "running" ? "存在 R2，挂到 HatchOS VM 的 /workspace" : "存在 R2；机器没开着，照样能看、能改" };
};

export const MICROVM_HINT: Partial<Record<CloudState | "checking", string>> = {
  running: "闲置 2 分钟自动休眠",
};

export const timeAgo = (iso: string) => {
  const minutes = Math.floor((Date.now() - new Date(iso).getTime()) / 60000);
  if (minutes < 1) return "刚刚";
  if (minutes < 60) return `${minutes} 分钟前`;
  if (minutes < 24 * 60) return `${Math.floor(minutes / 60)} 小时前`;
  return `${Math.floor(minutes / (24 * 60))} 天前`;
};

export const machineHint = (m: Machine) => {
  switch (m.state) {
    case "awake":
      return [m.machine && `第 ${m.machine.number} 台，${timeAgo(new Date(m.machine.since * 1000).toISOString())}换上`, `里面都睡了、再闲满 ${m.idle_sleep_minutes} 分钟就整台休眠`]
        .filter(Boolean)
        .join(" · ");
    case "asleep":
      return m.error ? `上次没有叫醒：${m.error}` : "沙箱跟着睡了，要跑命令时会自动唤醒；文件不受影响";
    case "waking":
      return m.last_wake?.ready_s ? `上次用了约 ${Math.round(m.last_wake.ready_s)} 秒` : "整台冷启动，要几十秒";
    case "going_to_sleep":
      return "正在停机，文件不受影响";
    default:
      return "管开关的平台层没有应答";
  }
};

export const vmHint = (vm: Arch["vm"]) => {
  switch (vm.state) {
    case "running":
      return [vm.last_activity_at && `${timeAgo(vm.last_activity_at)}用过`, vm.idle_sleep_minutes && `闲置 ${vm.idle_sleep_minutes} 分钟自动休眠`]
        .filter(Boolean)
        .join(" · ");
    case "sleeping":
      return "需要跑东西时会自动唤醒";
    case "stopped":
      return "中途断了；下次要跑命令时会自动重新起来，文件不受影响";
    case "unknown":
      return "后台暂时查不到它的状态";
    default:
      return "";
  }
};

export const fsHint = (fs: Arch["fs"]) => {
  if (fs.state === "asleep") return "要读写时会先叫醒整台 VM，沙箱不用醒";
  if (fs.state === "disconnected") return fs.reason ?? "";
  if (fs.state !== "connected") return "";
  return `直接读写 R2，不用开机器 · ${fs.latency_ms} ms`;
};
