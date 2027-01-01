"use client";

import { type CloudEnd, loadArch, renewCloud, sleepCloud, sleepVm, switchMachine } from "@/lib/api/system";
import { useCallback, useEffect, useRef, useState } from "react";
import { PlaceBox, RecentList, Row, RowButton } from "./arch-row";
import { CutNote, keepsOwnFiles, StorageBox, WorkRow } from "./arch-storage";
import { type Arch, CLOUD_STATE, type CloudState, MACHINE_STATE, MICROVM_HINT, machineHint, VM_STATE, vmHint } from "./arch-words";
import { ComputeSwitch, type RecentActions } from "./compute-switch";

const POLL_MS = 1000;
const pause = (ms: number) => new Promise((resolve) => setTimeout(resolve, ms));
const NOTICE_MS = 8000;

/** 只看这条对话（含它派出去的任务）在当前选中那一端的最近命令；没得选的对话都在 HatchOS VM。 */
function recentOf(arch: Arch | null): { id: string; title: string; items?: RecentActions } {
  switch (arch?.compute?.current) {
    case "microvm":
      return { id: "microvm", title: "这条对话在 E2B 里最近的命令", items: arch.compute.recent.microvm };
    case "cloud":
      return { id: "cloud", title: "这条对话在 Sprites 上最近的命令", items: arch.compute.recent.cloud };
    case "hatch_cloud":
      return { id: "hatch_cloud", title: "这条对话在 HatchOS（Sprites）里最近的命令", items: arch.compute.recent.hatch_cloud };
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

type Act = (request: () => Promise<unknown>) => void;

/** HatchOS 这一端的计算 VM，和里面的沙箱 */
function HatchMachine({ arch, busy, act, follow }: {
  arch: Arch;
  busy: boolean;
  act: Act;
  follow: (request: () => Promise<unknown>) => Promise<void>;
}) {
  const { machine, vm } = arch;
  return (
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
            <>
              <RowButton id="machine-renew" disabled={busy || machine.state !== "awake"} onClick={() => act(() => switchMachine("renew"))} title="关掉这台，换一台全新的，约 45 秒；文件、记忆和装过的软件都在">
                换一台
              </RowButton>
              <RowButton id="machine-sleep" disabled={busy || machine.state !== "awake"} onClick={() => act(() => switchMachine("sleep"))}>
                休眠
              </RowButton>
            </>
          )}
        </Row>
      )}
      <Row id="vm" info="vm" name="HatchOS VM" state={vm.state} dot={VM_STATE[vm.state].dot} label={VM_STATE[vm.state].label} hint={vmHint(vm)}>
        <RowButton id="vm-sleep" disabled={busy || vm.state !== "running"} onClick={() => act(() => follow(sleepVm))}>
          休眠
        </RowButton>
      </Row>
    </>
  );
}

/** 外部服务上的一端：那台机器的睡醒 */
function CloudRow({ end, machine, busy, onSleep, onRenew }: {
  end: CloudEnd;
  machine: CloudState | "checking";
  busy: boolean;
  onSleep: () => void;
  onRenew: () => void;
}) {
  const { dot, label, hint } = CLOUD_STATE[machine];
  const name = { microvm: "E2B", cloud: "Sprites", hatch_cloud: "整台机器" }[end];
  const own = end === "microvm" ? MICROVM_HINT[machine] : undefined;
  return (
    <Row id={end} name={name} state={machine} dot={dot} label={label} hint={own ?? hint}>
      {end === "microvm" && (
        <RowButton id="microvm-renew" disabled={busy || (machine !== "running" && machine !== "sleeping")} onClick={onRenew} title="删掉这台，开一台全新的，接上同一个 ~，约 10 秒；文件和装在 ~ 里的工具都在，开着的程序会停">
          换一台
        </RowButton>
      )}
      <RowButton id={`${end}-sleep`} disabled={busy || machine !== "running"} onClick={onSleep}>
        休眠
      </RowButton>
    </Row>
  );
}

const BOX: Record<string, { title: string; note: string }> = {
  sandbox: { title: "计算 · HatchOS VM", note: "探索用，没活干就休眠" },
  microvm: { title: "计算 · E2B", note: "跑命令的，随用随换" },
  cloud: { title: "计算 · Sprites", note: "跑命令的，闲了就停" },
  hatch_cloud: { title: "计算 · HatchOS（Sprites）", note: "复现 Muse 的那台" },
};
const isOutside = (end: string): end is CloudEnd => end !== "sandbox";
/** 断开的记录写的是命令跑在哪；主机器和复制出来的都算 HatchOS VM 这一端 */
const endOf = (env: string) => (env in BOX ? env : "sandbox");

/** 选中那一端的两个框：上面是跑命令的机器，下面是一直开着的固定存储 */
function EndBoxes({ threadId, arch, busy, act, follow }: {
  threadId: string | null;
  arch: Arch;
  busy: boolean;
  act: Act;
  follow: (request: () => Promise<unknown>) => Promise<void>;
}) {
  const { compute } = arch;
  const end = endOf(compute?.current ?? "sandbox");
  const recent = recentOf(arch);
  const cut = arch.cut && endOf(arch.cut.env) === end ? arch.cut : null;
  return (
    <>
      <PlaceBox id="compute" {...BOX[end]}>
        {isOutside(end) && (
          <CloudRow
            end={end}
            machine={compute?.machine ?? "checking"}
            busy={busy}
            onSleep={() => act(() => follow(() => sleepCloud(end, threadId)))}
            onRenew={() => act(() => follow(() => renewCloud(end, threadId)))}
          />
        )}
        {keepsOwnFiles(end) && <WorkRow arch={arch} end={end} />}
        {end === "sandbox" && <HatchMachine arch={arch} busy={busy} act={act} follow={follow} />}
        {cut && !cut.apart && <CutNote cut={cut} />}
        <RecentList id={recent.id} title={recent.title} items={recent.items} empty="还没有记录" />
      </PlaceBox>
      <StorageBox arch={{ ...arch, cut }} end={end} />
    </>
  );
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
  return (
    <section data-testid="arch-status" className="border-edge max-h-[70%] shrink-0 space-y-2.5 overflow-y-auto overscroll-contain border-b-[0.5px] px-4 pt-4 pb-3.5">
      <h2 className="text-[15px] font-medium">架构状态</h2>
      <ComputeSwitch threadId={threadId} compute={compute} stale={stale} onSwitched={chosen} />
      {!arch || stale ? (
        <div data-testid="arch-pending" className="text-ink-tertiary text-[11px] leading-4">
          {loading || stale ? "读取中…" : "后台暂时查不到状态"}
        </div>
      ) : (
        <EndBoxes threadId={threadId} arch={arch} busy={busy} act={act} follow={follow} />
      )}
      {notice && <div role="alert" className="text-danger text-xs">{notice}</div>}
    </section>
  );
}
