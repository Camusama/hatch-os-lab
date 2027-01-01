import { api, seg } from "./client";
import { listVaultEntries } from "./vault";

/** 设置页各分区读的整套系统现状；字段见后端 agent/api/system_view.py，读不到的是 null。 */
export type Sys = any;

export async function loadSystem(): Promise<Sys> {
  // 安全盒不归编排服务管，条数单独取；取不到不影响别的
  const [sys, vault] = await Promise.all([
    api<Sys>("system"),
    listVaultEntries({ look: true }).catch(() => null),
  ]);
  return { ...sys, vaultEntries: vault?.length ?? null };
}

type Letter = { from: string; payload: string; proof_ok: boolean };
/** 同伴助手之间、发给你的消息 */
export type Mail = {
  inbox: { total: number; byFrom: Record<string, number>; latest: Letter[] };
  received: { bob: Letter[]; alice: Letter[] };
};
/** 装在 Sprites 里那套的信箱，会叫醒那台机器 */
export const loadOutsideMail = () =>
  api<Mail>("hub/mail/hatch_cloud", { timeoutMs: 90_000 });

export const loadLogs = (source: string) =>
  api<{ lines?: string[]; error?: string }>(`hub/logs?source=${seg(source)}`);
/** 和一位同伴助手的连接。generation 是第几次连接，version 在每次变化时 +1 */
export type Connection = {
  id: string;
  peers: string[];
  status: "none" | "invited" | "pending" | "active" | "quarantined" | "ended";
  generation: number;
  version: number;
  tickets_issued: number;
  /** 等待确认时，我这边的核对码 */
  code?: string;
  confirmed?: ("inviter" | "invitee")[];
  /** 邀请到期时刻，秒 */
  expires_at?: number;
  end_reason?: string;
};
export type ConnectionAction =
  "invite" | "confirm" | "end" | "quarantine" | "restore";
/** 带上页面看到的代次和版本：对不上说明页面旧了，后台会拒绝 */
export const changeConnection = (
  c: Connection,
  action: ConnectionAction,
  code?: string,
) =>
  api<Connection & { invite?: string }>(
    `hub/connections/${seg(c.id)}/${action}`,
    {
      method: "POST",
      body: { generation: c.generation, version: c.version, code },
    },
  );

export type Levels = {
  levels: string[];
  default: string;
  overrides: Record<string, string>;
  threadIds: string[];
};
export const loadLevels = () => api<Levels>("approval-levels");
/** level 为 null = 清掉单独设置、跟随默认 */
export const saveLevel = (subject: string, level: string | null) =>
  api<Levels>("approval-levels", { method: "POST", body: { subject, level } });

export type StandingApproval = {
  id: number;
  scope: "thread" | "always";
  action: string;
  place: string | null;
  content: string;
  created_at: string;
  conversation: string | null;
};
/** 批过、现在还有效、不会再问的那些 */
export const loadApprovals = async () =>
  (await api<{ approvals: StandingApproval[] }>("hub/approvals")).approvals;
export const revokeApproval = (id: number) =>
  api(`hub/approvals/${id}/revoke`, { method: "POST" });

export type RoutineRun = {
  at: string;
  outcome: "succeeded" | "failed";
  trigger: "schedule" | "manual" | "retry" | null;
  wrote: boolean | null;
  summary: string | null;
  error: string | null;
};
export type Routine = {
  name: string;
  title: string;
  interval_hours: number;
  enabled: boolean;
  next_due: string | null;
  running: boolean;
  runs: RoutineRun[];
};
export type RoutineAction = "run" | "pause" | "resume";
export const loadRoutines = async () =>
  (await api<{ routines: Routine[] }>("hub/routines")).routines;
export const manageRoutine = (name: string, action: RoutineAction) =>
  api(`hub/routines/${seg(name)}/${action}`, { method: "POST" });

export const loadEngine = () => api<any>("hub/engine");
export const loadPace = () => api<any>("hub/pace");
/** tid 是当前打开的对话：命令在哪一端跑是按对话选的 */
export const loadArch = <T>(tid: string | null) =>
  api<T>(`hub/arch${tid ? `?thread=${seg(tid)}` : ""}`, { timeoutMs: 15000 });
export const switchCompute = (tid: string, compute: string) =>
  api<{ compute: string }>(`hub/conversations/${seg(tid)}/compute`, {
    method: "POST",
    body: { compute },
  });
export const loadArchInfo = <T>() =>
  api<T>("hub/arch/info", { timeoutMs: 20000 });
/** 每一端的工作文件夹存在哪、从哪挂载 */
export const loadStorageInfo = <T>() =>
  api<T>("hub/arch/storage", { timeoutMs: 20000 });
/** 只读存储、不唤醒机器的技能；后台保证那一轮没有能动机器的工具 */
export const loadQuietSkills = async () =>
  (await api<{ skills: { name: string; desc: string }[] }>("hub/skills/quiet"))
    .skills;
/** 整台 VM 的睡与醒，办完才返回，要几十秒 */
export const switchMachine = (to: "wake" | "sleep" | "renew") =>
  api(`hub/arch/machine/${to}`, { method: "POST", timeoutMs: 600000 });
export const sleepVm = () => api("hub/arch/vm/sleep", { method: "POST" });
/** 外部服务上的几端：Sprites、E2B、装在 Sprites 里的整套 HatchOS */
export type CloudEnd = "cloud" | "microvm" | "hatch_cloud";
/** 让那一端的机器现在就睡，要几秒 */
/** 换一台新机器，接上同一个 ~。只有 E2B 能换 */
export const renewCloud = (end: CloudEnd, tid: string | null) =>
  api(`hub/arch/ends/${end}/renew${tid ? `?thread=${seg(tid)}` : ""}`, { method: "POST", timeoutMs: 150000 });
export const sleepCloud = (end: CloudEnd, tid: string | null) =>
  api(`hub/arch/ends/${end}/sleep${tid ? `?thread=${seg(tid)}` : ""}`, { method: "POST", timeoutMs: 150000 });
