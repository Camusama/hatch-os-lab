"use client";

import { useCallback, useEffect, useRef, useState } from "react";
import { cn } from "@/lib/utils";
import { ArchInfo } from "./arch-info";

type VmState = "running" | "sleeping" | "waking" | "going_to_sleep" | "stopped" | "unknown";
type Recent = { id: number; at: string; op: string; detail: string }[] | null;
type Arch = {
  vm: { state: VmState; last_activity_at?: string | null; idle_sleep_minutes?: number; recent?: Recent };
  fs: {
    state: "connected" | "disconnected";
    latency_ms?: number;
    pending_writes?: number;
    reason?: string;
    recent?: Recent;
  };
};

const VM: Record<VmState, { label: string; dot: string }> = {
  running: { label: "运行中", dot: "bg-success" },
  sleeping: { label: "休眠", dot: "bg-ink-tertiary/50" },
  waking: { label: "唤醒中…", dot: "bg-warning animate-pulse" },
  going_to_sleep: { label: "正在休眠…", dot: "bg-warning animate-pulse" },
  stopped: { label: "异常停止", dot: "bg-danger" },
  unknown: { label: "状态不明", dot: "bg-ink-tertiary/50" },
};

const since = (iso: string) => {
  const m = Math.floor((Date.now() - new Date(iso).getTime()) / 60000);
  return m < 1 ? "刚刚" : m < 60 ? `${m} 分钟前` : m < 1440 ? `${Math.floor(m / 60)} 小时前` : `${Math.floor(m / 1440)} 天前`;
};
const ago = (iso?: string | null) => (iso ? `${since(iso)}用过` : "");

const vmHint = (vm: Arch["vm"]) => {
  switch (vm.state) {
    case "running":
      return [ago(vm.last_activity_at), vm.idle_sleep_minutes && `闲置 ${vm.idle_sleep_minutes} 分钟自动休眠`]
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

const fsHint = (fs: Arch["fs"]) =>
  fs.state === "disconnected"
    ? (fs.reason ?? "")
    : fs.pending_writes
      ? `${fs.pending_writes} 个写入正在排队`
      : `不经过 VM · ${fs.latency_ms} ms`;

function Row({ id, name, state, dot, label, hint, children }: {
  id: "vm" | "fs";
  name: string;
  state: string;
  dot: string;
  label: string;
  hint: string;
  children?: React.ReactNode;
}) {
  return (
    <div data-testid={`arch-${id}`} data-state={state} className="relative flex items-center gap-2">
      <div className="min-w-0 flex-1">
        <div className="flex items-center gap-1.5 text-[13px] leading-5">
          <span className="font-medium">{name}</span>
          <ArchInfo id={id} name={name} />
          <span className={cn("size-2 shrink-0 rounded-full", dot)} />
          <span aria-live="polite">{label}</span>
        </div>
        {hint && <div className="text-ink-tertiary text-[11px] leading-4">{hint}</div>}
      </div>
      {children}
    </div>
  );
}

const OP: Record<string, string> = { exec: "运行", skill: "技能", read: "读了", list: "看了目录", write: "写了" };

/** 最近 3 条真实动作，新的在上；后端执行成功才记，随状态一起刷新。太长的截断，完整命令在任务卡里。 */
function RecentList({ id, items, empty }: { id: string; items?: Recent; empty: string }) {
  if (!items?.length)
    return (
      <div data-testid={`arch-${id}-recent`} className="text-ink-tertiary -mt-1.5 text-[11px] leading-4">
        {items ? empty : "最近的动作暂时读不到"}
      </div>
    );
  return (
    <ul data-testid={`arch-${id}-recent`} className="border-edge -mt-1 space-y-0.5 border-l-[0.5px] pl-2.5 text-[11px] leading-4">
      {items.map((e) => (
        <li key={e.id} className="flex items-baseline gap-1.5">
          <span className="text-ink-tertiary shrink-0">{OP[e.op] ?? e.op}</span>
          <span className="text-ink-secondary min-w-0 flex-1 truncate font-mono">{e.detail}</span>
          <span className="text-ink-tertiary shrink-0">{since(e.at)}</span>
        </li>
      ))}
    </ul>
  );
}

/** 架构状态：VM 睡醒与文件层连接，全部来自后端 /hub/arch 的实况；读不到就明说，不沿用旧值。 */
export function ArchStatus() {
  const [arch, setArch] = useState<Arch | null>(null);
  const [failed, setFailed] = useState(false);
  const [busy, setBusy] = useState(false);
  const [err, setErr] = useState("");
  const seq = useRef(0);

  const load = useCallback(async () => {
    const n = ++seq.current;
    try {
      const r = await fetch("/api/hub/arch", { cache: "no-store", signal: AbortSignal.timeout(15000) });
      if (!r.ok) throw new Error(String(r.status));
      const j = (await r.json()) as Arch;
      if (n !== seq.current) return;
      setArch(j);
      setFailed(false);
    } catch {
      if (n === seq.current) setFailed(true);
    }
  }, []);

  // 唤醒通常只有一两秒，所以 1 秒看一次；页面不可见时不问
  useEffect(() => {
    let off = false;
    let timer: ReturnType<typeof setTimeout>;
    const loop = async () => {
      if (!document.hidden) await load();
      if (!off) timer = setTimeout(loop, 1000);
    };
    void loop();
    return () => {
      off = true;
      clearTimeout(timer);
    };
  }, [load]);

  // 「有任务在进行」这类说明很快会过期，不一直挂着
  useEffect(() => {
    if (!err) return;
    const t = setTimeout(() => setErr(""), 8000);
    return () => clearTimeout(t);
  }, [err]);

  const sleep = async () => {
    setBusy(true);
    setErr("");
    try {
      const r = await fetch("/api/hub/arch/vm/sleep", { method: "POST" });
      if (!r.ok) throw new Error((await r.json().catch(() => null))?.error ?? `HTTP ${r.status}`);
    } catch (e) {
      setErr((e as Error).message);
    }
    await load();
    setBusy(false);
  };

  const vm: Arch["vm"] = !failed && arch ? arch.vm : { state: "unknown" };
  const fs = !failed && arch ? arch.fs : null;
  const loading = !arch && !failed;
  return (
    <section data-testid="arch-status" className="border-edge shrink-0 space-y-2.5 border-b-[0.5px] px-4 pt-4 pb-3.5">
      <h2 className="text-[15px] font-medium">架构状态</h2>
      <Row
        id="vm"
        name="VM"
        state={loading ? "loading" : vm.state}
        dot={VM[vm.state].dot}
        label={loading ? "读取中…" : VM[vm.state].label}
        hint={loading ? "" : vmHint(vm)}
      >
        <button
          type="button"
          data-testid="vm-sleep"
          disabled={busy || vm.state !== "running"}
          onClick={() => void sleep()}
          className="ring-ink/20 hover:bg-ink/[0.05] shrink-0 rounded-md px-2.5 py-1 text-xs ring-[0.5px] disabled:opacity-40"
        >
          休眠
        </button>
      </Row>
      {(vm.state === "running" || vm.state === "waking") && (
        <RecentList id="vm" items={vm.recent} empty="还没有运行命令的记录" />
      )}
      {err && <div role="alert" className="text-danger text-xs">{err}</div>}
      <Row
        id="fs"
        name="文件（FS）"
        state={loading ? "loading" : (fs?.state ?? "unknown")}
        dot={fs ? (fs.state === "connected" ? "bg-success" : "bg-danger") : "bg-ink-tertiary/50"}
        label={loading ? "读取中…" : fs ? (fs.state === "connected" ? "已连接" : "未连接") : "状态不明"}
        hint={fs ? fsHint(fs) : ""}
      />
      {fs && <RecentList id="fs" items={fs.recent} empty="还没有读写文件的记录" />}
    </section>
  );
}
