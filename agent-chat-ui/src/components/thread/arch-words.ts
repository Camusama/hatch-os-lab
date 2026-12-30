/** 架构状态面板里各层的状态：数据长什么样、每种状态显示什么字。 */
import type { Compute, RecentActions } from "./compute-switch";

type VmState = "running" | "sleeping" | "waking" | "going_to_sleep" | "stopped" | "unknown";
type MachineState = "awake" | "asleep" | "waking" | "going_to_sleep" | "unknown";
type Machine = {
  state: MachineState;
  idle_sleep_minutes: number;
  error?: string | null;
  last_wake?: { ready_s?: number } | null;
};
export type Arch = {
  /** 这份数据是替哪条对话读的 */
  forThread?: string | null;
  /** 装着沙箱、安全盒这些的整台虚拟机；不归平台层管的部署没有这一行 */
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
  absent: { label: "还没建", dot: "bg-ink-tertiary/50", hint: "跑第一条命令时会建" },
  unknown: { ...VM_STATE.unknown, hint: "后台暂时查不到它的状态" },
};

/** Sandbox 的文件不在机器里，睡着、没建都不影响 */
export const MICROVM_HINT: Partial<Record<CloudState | "checking", string>> = {
  running: "闲置 2 分钟自动休眠",
  absent: "跑第一条命令时会开一台，文件不受影响",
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
      return `里面都睡了、再闲满 ${m.idle_sleep_minutes} 分钟就整台休眠`;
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
      return "没有走休眠流程就停了，不会自动唤醒";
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
  return fs.pending_writes ? `${fs.pending_writes} 个写入正在排队` : `单独常开，不随 VM 休眠 · ${fs.latency_ms} ms`;
};
