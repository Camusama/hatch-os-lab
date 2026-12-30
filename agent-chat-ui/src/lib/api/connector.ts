import { api } from "./client";

export type ConnectorInvoke = {
  id: string;
  command: string;
  detail: string | null;
  status: "sent" | "started" | "done" | "unknown";
  ok: boolean | null;
  error: string | null;
  at: string;
};
export type ConnectorView = {
  node: { name: string; paired_at: string; last_seen: string | null } | null;
  /** 现在用不了的原因，空 = 在线可用 */
  reason: string;
  invokes: ConnectorInvoke[];
  audit: { at: string; event: string; detail: string | null }[];
};
export type Health = {
  account: string;
  os_version: string;
  uptime_s: number | null;
  disk_gb: { total: number; free: number };
};

export const loadConnector = () =>
  api<ConnectorView>("hub/connector", { timeoutMs: 15000 });
export const newPairingCode = () =>
  api<{ code: string; minutes: number }>("hub/connector/code", {
    method: "POST",
  });
export const revokeConnector = () =>
  api("hub/connector/revoke", { method: "POST" });
export const checkHealth = () =>
  api<Health>("hub/connector/health", { method: "POST" });
