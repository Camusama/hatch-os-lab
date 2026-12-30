"use client";

import { type CloudEnd, loadArch, sleepCloud, sleepVm, switchMachine } from "@/lib/api/system";
import { useCallback, useEffect, useRef, useState } from "react";
import { cn } from "@/lib/utils";
import { ArchInfo } from "./arch-info";
import { type Arch, CLOUD_STATE, type CloudState, FS_STATE, fsHint, MACHINE_STATE, MICROVM_HINT, machineHint, timeAgo, VM_STATE, vmHint } from "./arch-words";
import { type Compute, ComputeSwitch, type RecentActions } from "./compute-switch";

const POLL_MS = 1000;
const pause = (ms: number) => new Promise((resolve) => setTimeout(resolve, ms));
const NOTICE_MS = 8000;

/** 一层一行：名字、说明图标、状态灯、状态；右边可以放按钮 */
function Row({ id, name, state, dot, label, hint, children }: {
  id: "machine" | "vm" | "fs" | "host" | "r2" | CloudEnd;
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
          {(id === "vm" || id === "fs") && <ArchInfo id={id} name={name} />}
          <span className={cn("size-2 shrink-0 rounded-full", dot)} />
          <span aria-live="polite">{label}</span>
        </div>
        {hint && <div className="text-ink-tertiary text-[11px] leading-4">{hint}</div>}
      </div>
      {children}
    </div>
  );
}

const ACTION_LABEL: Record<string, string> = { exec: "运行", skill: "技能", read: "读了", list: "看了目录", write: "写了", delete: "删了" };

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

/** 只看这条对话（含它派出去的任务）在当前选中那一端的最近命令；没得选的对话按默认端（HatchOS VM）。 */
function recentOf(arch: Arch | null): { id: string; title: string; items?: RecentActions } {
  switch (arch?.compute?.current) {
    case "host":
      return { id: "host", title: "这条对话在本地电脑上最近的命令", items: arch.compute.recent.host };
    case "microvm":
      return { id: "microvm", title: "这条对话在 E2B 里最近的命令", items: arch.compute.recent.microvm };
    case "cloud":
      return { id: "cloud", title: "这条对话在 Sprites 上最近的命令", items: arch.compute.recent.cloud };
    default:
      return { id: "vm", title: "这条对话在 HatchOS VM 里最近的命令", items: arch?.vm?.recent };
  }
}

/** 每秒看一次实况，读不到就明说，不沿用旧值。 */
function useArch(threadId: string | null) {
  const [arch, setArch] = useState<Arch | null>(null);
  const [failed, setFailed] = useState(false);
  const issued = useRef(0);
  const shown = useRef(0);
  const hurry = useRef(false);

  const refresh = useCallback(async () => {
    // 慢的旧请求回来得晚，不许盖掉新的；但只要比画面上的新就用，不等后面那次
    const request = ++issued.current;
    try {
      const next = await loadArch<Arch>(threadId);
      if (request < shown.current) return;
      shown.current = request;
      setArch({ ...next, forThread: threadId });
      setFailed(false);
    } catch {
      if (request === issued.current) setFailed(true);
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

  /** 后台已经答应换好了：马上照它说的显示，不等下一次实况。换之前发出的查询一律作废 */
  const chosen = useCallback(
    (compute: string) => {
      shown.current = ++issued.current;
      setArch((a) => a?.forThread === threadId && a.compute ? { ...a, compute: { ...a.compute, current: compute, machine: null } } : a);
    },
    [threadId],
  );

  return { arch: failed ? null : arch, loading: !arch && !failed, refresh, follow, chosen };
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

type Act = (request: () => Promise<unknown>) => void;

/** 一台虚拟机一个框，框里是跑在它里面的东西 */
function VmBox({ id, title, note, children }: { id: string; title: string; note: string; children: React.ReactNode }) {
  return (
    <div data-testid={`arch-box-${id}`} role="group" aria-label={title} className="border-ink/20 space-y-2.5 rounded-md border px-2.5 pt-2 pb-2.5">
      <div className="text-ink-tertiary text-[11px] leading-4">
        <span className="text-ink-secondary font-medium">{title}</span> · {note}
      </div>
      {children}
    </div>
  );
}

/** HatchOS 这一端：计算 VM 和里面的沙箱，还有另一台单独常开、给它挂载的存储 VM */
function HatchEnd({ arch, busy, act, follow, children }: {
  arch: Arch;
  busy: boolean;
  act: Act;
  follow: (request: () => Promise<unknown>) => Promise<void>;
  /** 最近的命令，排在沙箱和文件之间 */
  children: React.ReactNode;
}) {
  const { machine, vm, fs } = arch;
  const compute = (
    <>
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
            <RowButton id="machine-wake" disabled={busy || machine.state !== "asleep"} onClick={() => act(() => switchMachine("wake"))}>
              唤醒
            </RowButton>
          ) : (
            <RowButton id="machine-sleep" disabled={busy || machine.state !== "awake"} onClick={() => act(() => switchMachine("sleep"))}>
              休眠
            </RowButton>
          )}
        </Row>
      )}
      <Row id="vm" name="HatchOS VM" state={vm.state} dot={VM_STATE[vm.state].dot} label={VM_STATE[vm.state].label} hint={vmHint(vm)}>
        <RowButton id="vm-sleep" disabled={busy || vm.state !== "running"} onClick={() => act(() => follow(sleepVm))}>
          休眠
        </RowButton>
      </Row>
      {children}
    </>
  );
  const files = (
    <>
      <Row id="fs" name="文件（FS）" state={fs.state} dot={FS_STATE[fs.state].dot} label={FS_STATE[fs.state].label} hint={fsHint(fs)} />
      <RecentList id="fs" items={fs.recent} empty="还没有读写文件的记录" />
    </>
  );
  // 没有平台层的部署只有一台机器，不分框
  if (!machine) return <>{compute}{files}</>;
  return (
    <>
      <VmBox id="compute" title="计算 VM" note="没活干就整台休眠">{compute}</VmBox>
      <VmBox id="storage" title="存储 VM" note="另一台，一直开着">{files}</VmBox>
    </>
  );
}

/** 本地电脑这一端：连接器在不在线 */
function HostEnd({ compute }: { compute: Compute }) {
  const host = compute.options.find((o) => o.id === "host");
  const state = host?.ready ? FS_STATE.connected : FS_STATE.disconnected;
  return <Row id="host" name="本地电脑" state={host?.ready ? "connected" : "disconnected"} dot={state.dot} label={state.label} hint={host?.reason ?? ""} />;
}

/** 外部服务上的一端：那台机器的睡醒 */
function CloudRow({ end, machine, busy, onSleep }: { end: CloudEnd; machine: CloudState | "checking"; busy: boolean; onSleep: () => void }) {
  const { dot, label, hint } = CLOUD_STATE[machine];
  const own = end === "microvm" ? MICROVM_HINT[machine] : undefined;
  return (
    <Row id={end} name={end === "microvm" ? "E2B" : "Sprites"} state={machine} dot={dot} label={label} hint={own ?? hint}>
      <RowButton id={`${end}-sleep`} disabled={busy || machine !== "running"} onClick={onSleep}>
        休眠
      </RowButton>
    </Row>
  );
}

/** E2B 的文件：存在 R2，经常开的文件服务看和改，和机器开没开无关 */
function R2Row({ option }: { option?: Compute["options"][number] }) {
  const state = option?.ready ? "connected" : "disconnected";
  const { dot, label } = FS_STATE[state];
  return <Row id="r2" name="文件（R2）" state={state} dot={dot} label={label} hint={option?.ready ? "不随机器休眠，在设置的「文件和技能」里能直接看和改" : (option?.reason ?? "")} />;
}

/** 架构状态：上面选这条对话的命令在哪跑，下面只列选中那一端的实况，全部来自后端 /hub/arch。 */
export function ArchStatus({ threadId }: { threadId: string | null }) {
  const { arch, loading, refresh, follow, chosen } = useArch(threadId);
  const [busy, setBusy] = useState(false);
  const [notice, setNotice] = useState("");

  // 「有任务在进行」这类说明很快会过期，不一直挂着
  useEffect(() => {
    if (!notice) return;
    const timer = setTimeout(() => setNotice(""), NOTICE_MS);
    return () => clearTimeout(timer);
  }, [notice]);

  const run = async (request: () => Promise<unknown>) => {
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
  const act: Act = (request) => void run(request);

  // 刚换了对话、新的还没读回来：不拿上一条对话的那一端冒充
  const stale = !!arch && arch.forThread !== threadId;
  const compute = arch?.compute;
  const end = recentOf(arch);
  const recent = <RecentList id={end.id} title={end.title} items={end.items} empty="还没有记录" />;
  return (
    <section data-testid="arch-status" className="border-edge shrink-0 space-y-2.5 border-b-[0.5px] px-4 pt-4 pb-3.5">
      <h2 className="text-[15px] font-medium">架构状态</h2>
      <ComputeSwitch threadId={threadId} compute={compute} stale={stale} onSwitched={chosen} />
      {!arch || stale ? (
        <div data-testid="arch-pending" className="text-ink-tertiary text-[11px] leading-4">
          {loading || stale ? "读取中…" : "后台暂时查不到状态"}
        </div>
      ) : compute?.current === "host" ? (
        <>
          <HostEnd compute={compute} />
          {recent}
        </>
      ) : compute?.current === "cloud" || compute?.current === "microvm" ? (
        <>
          <CloudRow
            end={compute.current}
            machine={compute.machine ?? "checking"}
            busy={busy}
            onSleep={() => act(() => follow(() => sleepCloud(compute.current as CloudEnd, threadId)))}
          />
          {recent}
          {compute.current === "microvm" && <R2Row option={compute.options.find((o) => o.id === "microvm")} />}
        </>
      ) : (
        <HatchEnd arch={arch} busy={busy} act={act} follow={follow}>
          {recent}
        </HatchEnd>
      )}
      {notice && <div role="alert" className="text-danger text-xs">{notice}</div>}
    </section>
  );
}
