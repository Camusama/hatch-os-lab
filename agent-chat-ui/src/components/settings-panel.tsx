"use client";

import React, { useCallback, useEffect, useRef, useState } from "react";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { Label } from "@/components/ui/label";
import { PasswordInput } from "@/components/ui/password-input";
import {
  Sheet,
  SheetContent,
  SheetTitle,
  SheetTrigger,
} from "@/components/ui/sheet";
import {
  PACE_TIER,
  actionLabel,
  auditVerdict,
  levelLabel,
  paceReason,
  serviceLabel,
  toolLabel,
  wakeReason,
  whoLabel,
} from "@/lib/plain-words";
import { toast } from "sonner";
import {
  Settings,
  Globe,
  Plug,
  Monitor,
  Folder,
  Mic,
  Wallet,
  Shield,
  Key,
  MessageSquare,
  Cpu,
  Database,
  Volume2,
  HelpCircle,
  LogOut,
  RefreshCw,
  Trash2,
  Download,
} from "lucide-react";

/**
 * 左下角「设置」：对照 Muse 本体的设置页（通用/浏览器/连接器/电脑使用/
 * 文件系统访问权限/语音输入/钱包/安全存储/权限/消息渠道/设备/数据控制/
 * 声音和虚拟形象/帮助与支持/退出）逐项复刻，能接真实数据的都接复刻栈
 * 的真实状态（经 /api/system 聚合），不是摆样子的空壳。
 */

type Sys = any;
/** 后台说明里的状态词 */
const LEDGER_STATUS: Record<string, string> = { done: "已完成", running: "进行中", failed: "失败" };
const CONTAINER_STATE: Record<string, string> = { running: "运行中", exited: "已停止", paused: "已暂停", restarting: "重启中", created: "未启动" };
const ENGINE: Record<string, [string, string]> = {
  langgraph: ["标准", "聊天太长时会自动整理，步数有上限，每一步都有记录"],
  toolcall: ["精简", "对照用的简化版，聊天太长时不会自动整理"],
};
const CAPABILITY: Record<string, string> = {
  streaming: "边想边显示",
  tool_calling: "会动手做事",
  interrupt_resume: "批准后接着做",
  shared_exec_gate: "动手前过权限检查",
  deny_fallback: "被拦下后换办法",
  native_subagents: "自带帮手",
  context_compaction: "自动整理长对话",
  step_cap_wrapup: "到步数上限会收尾",
  parallel_tool_calls: "同时做几件事",
  loop_events: "逐步记录",
};
type VaultEntry = {
  id: string;
  kind: string;
  label: string;
  username_hint: string;
  bound_origin: string;
};

const SECTIONS = [
  { id: "general", label: "通用", icon: Settings },
  { id: "browser", label: "浏览器", icon: Globe },
  { id: "connectors", label: "连接器", icon: Plug },
  { id: "computer", label: "电脑使用", icon: Monitor },
  { id: "filesystem", label: "文件系统访问权限", icon: Folder },
  { id: "voice-input", label: "语音输入", icon: Mic },
  { id: "wallet", label: "钱包", icon: Wallet },
  { id: "vault", label: "安全存储", icon: Shield },
  { id: "permissions", label: "权限", icon: Key },
  { id: "channels", label: "消息渠道", icon: MessageSquare },
  { id: "devices", label: "设备", icon: Cpu },
  { id: "data", label: "数据控制", icon: Database },
  { id: "voice-avatar", label: "声音和虚拟形象", icon: Volume2 },
  { id: "help", label: "帮助与支持", icon: HelpCircle },
  { id: "signout", label: "退出", icon: LogOut },
] as const;

type SectionId = (typeof SECTIONS)[number]["id"];

function Row({ k, v }: { k: string; v: React.ReactNode }) {
  return (
    <div className="flex items-start justify-between gap-4 py-1.5 text-sm">
      <span className="text-muted-foreground shrink-0">{k}</span>
      <span className="text-right break-all">{v}</span>
    </div>
  );
}

function Card({
  title,
  children,
}: {
  title?: string;
  children: React.ReactNode;
}) {
  return (
    <div className="bg-muted/40 mb-4 rounded-xl p-4">
      {title && <div className="mb-2 font-medium">{title}</div>}
      {children}
    </div>
  );
}

function Badge({ ok, text }: { ok: boolean; text: string }) {
  return (
    <span
      className={`inline-block rounded-full px-2 py-0.5 text-xs ${ok ? "bg-success/15 text-success" : "bg-danger/15 text-danger"}`}
    >
      {text}
    </span>
  );
}

function usePref(key: string, initial: string) {
  const [v, setV] = useState(initial);
  useEffect(() => {
    const s = localStorage.getItem(key);
    if (s) setV(s);
  }, [key]);
  const set = (x: string) => {
    setV(x);
    localStorage.setItem(key, x);
  };
  return [v, set] as const;
}

export function SettingsPanel() {
  const [open, setOpen] = useState(false);
  useEffect(() => {
    // 全站默认深色（对照 Muse 本体的样子）；用户在设置里选过则以其为准
    // 默认浅色，不跟随系统；只有用户在设置里明确点了「深色」才是深色
    const dark = localStorage.getItem("replica-appearance") === "dark";
    document.documentElement.classList.toggle("dark", dark);
  }, []);
  const [assistantName, setAssistantName] = useState("主助手");
  useEffect(() => {
    const read = () =>
      setAssistantName(
        localStorage.getItem("replica-assistant-name") ?? "主助手",
      );
    read();
    window.addEventListener("replica-name-changed", read);
    return () => window.removeEventListener("replica-name-changed", read);
  }, []);
  const [section, setSection] = useState<SectionId>("general");
  const [sys, setSys] = useState<Sys>(null);
  const [loading, setLoading] = useState(false);

  const refresh = useCallback(async () => {
    setLoading(true);
    try {
      const r = await fetch("/api/system");
      setSys(await r.json());
    } catch {
      toast.error("系统状态拉取失败");
    } finally {
      setLoading(false);
    }
  }, []);

  useEffect(() => {
    if (open) refresh();
  }, [open, refresh]);

  return (
    <Sheet open={open} onOpenChange={setOpen}>
      <SheetTrigger asChild>
        <button
          className="text-ink-secondary hover:text-ink hover:bg-menu-hover fixed bottom-3 left-2 z-40 flex h-9 w-[224px] items-center gap-2.5 rounded-lg px-2.5 text-[14px] transition-colors max-lg:w-auto max-lg:bg-menu max-lg:shadow-float"
          aria-label="打开设置"
        >
          <Settings className="h-4 w-4" />
          设置
        </button>
      </SheetTrigger>
      <SheetContent
        side="left"
        className="flex w-[96vw] max-w-[920px] flex-row gap-0 p-0 sm:max-w-[920px]"
      >
        <div className="flex w-52 shrink-0 flex-col border-r">
          <div className="p-4 pb-2">
            <SheetTitle className="text-lg">设置</SheetTitle>
            <p className="text-muted-foreground mt-1 text-xs">
              Muse 复刻版 · 在你自己的电脑上运行
              <br />
              当前助手：{assistantName}
            </p>
          </div>
          <nav className="flex-1 overflow-y-auto px-2 pb-4">
            {SECTIONS.map((s) => (
              <button
                key={s.id}
                onClick={() => setSection(s.id)}
                className={`flex w-full items-center gap-2.5 rounded-lg px-3 py-2 text-left text-sm transition ${section === s.id ? "bg-muted font-medium" : "text-muted-foreground hover:bg-muted/60 hover:text-foreground"}`}
              >
                <s.icon className="h-4 w-4 shrink-0" />
                {s.label}
              </button>
            ))}
          </nav>
        </div>
        <div className="min-w-0 flex-1 overflow-y-auto p-5">
          <div className="mb-4 flex items-center justify-between">
            <h2 className="text-xl font-semibold">
              {SECTIONS.find((s) => s.id === section)?.label}
            </h2>
            <Button
              variant="ghost"
              size="sm"
              onClick={refresh}
              disabled={loading}
            >
              <RefreshCw
                className={`mr-1 h-3.5 w-3.5 ${loading ? "animate-spin" : ""}`}
              />
              刷新状态
            </Button>
          </div>
          {section === "general" && <GeneralSection sys={sys} />}
          {section === "browser" && <BrowserSection sys={sys} />}
          {section === "connectors" && (
            <ConnectorsSection sys={sys} refresh={refresh} />
          )}
          {section === "computer" && <ComputerSection sys={sys} />}
          {section === "filesystem" && <FilesystemSection sys={sys} />}
          {section === "voice-input" && <VoiceInputSection />}
          {section === "wallet" && <WalletSection />}
          {section === "vault" && <VaultSection active={open} />}
          {section === "permissions" && <PermissionsSection sys={sys} />}
          {section === "channels" && <ChannelsSection sys={sys} />}
          {section === "devices" && <DevicesSection sys={sys} />}
          {section === "data" && <DataSection sys={sys} refresh={refresh} />}
          {section === "voice-avatar" && <VoiceAvatarSection />}
          {section === "help" && <HelpSection />}
          {section === "signout" && (
            <SignoutSection close={() => setOpen(false)} />
          )}
        </div>
      </SheetContent>
    </Sheet>
  );
}

/** 引擎与协调器节奏：直接读编排服务的 /hub/engine 与 /hub/pace，不黑盒 */
function EnginePaceCard() {
  const [eng, setEng] = useState<any>(null);
  const [pace, setPace] = useState<any>(null);
  useEffect(() => {
    let alive = true;
    const load = async () => {
      try {
        const [a, b] = await Promise.all([
          fetch("/api/hub/engine").then((r) => (r.ok ? r.json() : null)),
          fetch("/api/hub/pace").then((r) => (r.ok ? r.json() : null)),
        ]);
        if (alive) {
          setEng(a);
          setPace(b);
        }
      } catch {}
    };
    load();
    const t = setInterval(load, 2000);
    return () => {
      alive = false;
      clearInterval(t);
    };
  }, []);
  const ago = (ts?: number | null) =>
    ts && pace?.now ? `${Math.max(0, Math.round(pace.now - ts))} 秒前` : "—";
  const iv = pace?.intervals_ms;
  const fmt = (ms?: number) =>
    ms == null ? "—" : ms >= 60000 ? `${ms / 60000} 分钟` : ms >= 1000 ? `${ms / 1000} 秒` : `${ms} 毫秒`;
  return (
    <Card title="助手的运行方式">
      <div data-testid="engine-card">
        <Row k="当前方式" v={<span data-testid="engine-name" data-engine={eng?.engine}>{eng ? (ENGINE[eng.engine]?.[0] ?? eng.engine) : "…"}</span>} />
        <Row k="说明" v={eng ? (ENGINE[eng.engine]?.[1] ?? eng.label) : "…"} />
        <Row
          k="可选方式"
          v={eng ? eng.available.map((x: any) => ENGINE[x.name]?.[0] ?? x.name).join(" / ") : "…"}
        />
        <Row k="切换方式" v="需要在后台改配置并重启，这里不能切换" />
        <Row
          k="能力"
          v={
            eng
              ? Object.entries(eng.capabilities)
                  .map(([k, v]) => `${CAPABILITY[k] ?? k}${v ? "" : "（没有）"}`)
                  .join("、")
              : "…"
          }
        />
      </div>
      <div data-testid="pace-card" className="mt-2 border-t pt-2">
        <Row k="后台检查节奏" v={<b data-testid="pace-tier" data-tier={pace?.tier}>{pace ? (PACE_TIER[pace.tier] ?? pace.tier) : "…"}</b>} />
        <Row k="从何时开始" v={ago(pace?.since)} />
        <Row k="上次切换原因" v={paceReason(pace?.history?.length ? pace.history[pace.history.length - 1].reason : pace?.reason)} />
        <Row k="现在的依据" v={paceReason(pace?.reason)} />
        <Row
          k="多久检查一次"
          v={`忙时 ${fmt(iv?.busy)} / 等你批准时 ${fmt(iv?.parked)} / 空闲时 ${fmt(iv?.idle)}`}
        />
        <Row
          k="眼下情况"
          v={
            pace?.conditions
              ? `进行中的任务 ${pace.conditions.running_subconversations} 个（在干活 ${pace.conditions.running_active}），等你批准的对话 ${pace.conditions.waiting_on_owner} 条，距上次活动 ${Math.round(pace.conditions.since_activity_s)} 秒`
              : "—"
          }
        />
        <Row
          k="最近唤醒"
          v={pace ? `${wakeReason(pace.last_wake_reason)}（${ago(pace.last_wake_at)}，共 ${pace.wakes} 次）` : "—"}
        />
        <Row k="切换次数 / 检查次数" v={pace ? `${pace.switches} / ${pace.ticks}` : "—"} />
        <Row k="规则" v="有任务在做或刚有活动算忙时；只剩等你批准的算等你批准时；都没有算空闲时" />
      </div>
    </Card>
  );
}

function GeneralSection({ sys }: { sys: Sys }) {
  const [lang, setLang] = usePref("replica-lang", "简体中文");
  const [appearance, setAppearanceRaw] = usePref("replica-appearance", "light");
  // 只在用户点击时切换（以前 effect 用初始值 "dark" 在挂载时先强制变深色，再被存储值改回，存在竞态）
  const setAppearance = (v: string) => {
    setAppearanceRaw(v);
    const dark =
      v === "dark";
    document.documentElement.classList.toggle("dark", dark);
  };
  return (
    <div>
      <Card title="本地账户">
        <Row k="账户" v="Tianbo Yang" />
        <Row
          k="方案"
          v="在自己的电脑上运行，不按订阅计费"
        />
      </Card>
      <EnginePaceCard />
      <Card title="使用情况（真实计数）">
        <Row k="对话" v={sys ? `${sys.threads.length} 条` : "…"} />
        <Row
          k="自动保存的对话进度"
          v={
            sys?.checkpointCount != null
              ? `${sys.checkpointCount} 份，重启不丢`
              : "暂时读不到"
          }
        />
        <Row k="安全盒条目" v={sys?.vaultEntries != null ? `${sys.vaultEntries} 条` : "暂时读不到"} />
        <Row
          k="收件箱消息"
          v={sys ? `${sys.inbox.total} 条` : "…"}
        />
        <Row
          k="连接"
          v={sys?.connections ? `${sys.connections.length} 条` : "…"}
        />
      </Card>
      <Card title="语言">
        <div className="flex gap-2">
          {["简体中文", "English"].map((l) => (
            <Button
              key={l}
              size="sm"
              variant={lang === l ? "default" : "outline"}
              onClick={() => setLang(l)}
            >
              {l}
            </Button>
          ))}
        </div>
        <p className="text-muted-foreground mt-2 text-xs">
          这个偏好真实生效于：语音输入的识别语言、声音页的朗读语言。
          界面文字目前只有中文，不会跟着切换。
          助手说什么语言，跟着你的消息走。
        </p>
      </Card>
      <Card title="外观">
        <div className="flex gap-2">
          {[
            ["light", "浅色"],
            ["dark", "深色"],
          ].map(([v, l]) => (
            <Button
              key={v}
              size="sm"
              variant={appearance === v ? "default" : "outline"}
              onClick={() => setAppearance(v)}
            >
              {l}
            </Button>
          ))}
        </div>
      </Card>
    </div>
  );
}

function BrowserSection({ sys }: { sys: Sys }) {
  return (
    <div>
      <Card title="代你登录网站">
        <Row
          k="代登录服务"
          v={
            <Badge
              ok={!!sys?.health?.loginagent}
              text={sys?.health?.loginagent ? "在线" : "离线"}
            />
          }
        />
        <Row k="原理" v="密码只在安全盒与登录页之间流动，助手永远看不到密码" />
        <Row
          k="验证方式"
          v="每次代登录都会留下一个核对码，可以和安全盒的记录对上"
        />
      </Card>
      <p className="text-muted-foreground text-sm">
        网站的账号密码由你自己在「安全存储」里填写，助手只能请代登录服务去填，
        自己看不到。
      </p>
    </div>
  );
}

const connLabel = (id: string) => (/^\w+-link$/.test(id) ? `和 ${id.replace(/-link$/, "")} 的连接` : id);

function ConnectorsSection({
  sys,
  refresh,
}: {
  sys: Sys;
  refresh: () => void;
}) {
  const act = async (connection: string, action: string) => {
    const r = await fetch("/api/system", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ action, connection }),
    });
    if (r.ok) {
      toast.success(`${connLabel(connection)}已${action === "quarantine" ? "断开" : "恢复"}`);
      refresh();
    } else toast.error("操作失败");
  };
  return (
    <div>
      <Card title="各项服务是否正常">
        <Row
          k="助手后台"
          v={
            <Badge
              ok={!!sys?.health?.backend}
              text={sys?.health?.backend ? "在线" : "离线"}
            />
          }
        />
        <Row
          k="消息进出口"
          v={
            <Badge
              ok={!!sys?.health?.edge}
              text={sys?.health?.edge ? "在线" : "离线"}
            />
          }
        />
        <Row
          k="连接管理"
          v={
            <Badge
              ok={!!sys?.health?.controlPlane}
              text={sys?.health?.controlPlane ? "在线" : "离线"}
            />
          }
        />
        <Row
          k="VM"
          v={
            <Badge
              ok={!!sys?.health?.sandbox}
              text={sys?.health?.sandbox ? "在线" : "离线"}
            />
          }
        />
      </Card>
      <div className="mb-2 font-medium">和同伴助手的连接</div>
      {(sys?.connections ?? []).map((c: any) => (
        <Card key={c.id}>
          <div className="flex items-center justify-between">
            <span className="font-medium">{connLabel(c.id)}</span>
            <Badge
              ok={c.status === "active"}
              text={c.status === "active" ? "生效中" : "已断开"}
            />
          </div>
          <Row k="两头" v={c.peers.map(whoLabel).join(" ↔ ")} />
          <Row k="已发通行证" v={`${c.tickets_issued} 张`} />
          <div className="mt-2">
            {c.status === "active" ? (
              <Button
                size="sm"
                variant="outline"
                onClick={() => act(c.id, "quarantine")}
              >
                断开这条连接
              </Button>
            ) : (
              <Button size="sm" onClick={() => act(c.id, "restore")}>
                恢复连接
              </Button>
            )}
          </div>
        </Card>
      ))}
      <p className="text-muted-foreground text-sm">
        断开后，这位同伴助手的钥匙立刻作废，不能再收发消息；点「恢复连接」可以重新启用。
      </p>
    </div>
  );
}

function LogViewer({
  source,
  label = "查看日志",
}: {
  source: string;
  label?: string;
}) {
  const [open, setOpen] = useState(false);
  const [lines, setLines] = useState<string[] | null>(null);
  const [err, setErr] = useState<string | null>(null);
  const load = async () => {
    setErr(null);
    try {
      const r = await fetch(`/api/system?logs=${encodeURIComponent(source)}`);
      const d = await r.json();
      if (d.error) setErr(d.error);
      else setLines(d.lines ?? []);
    } catch (e) {
      setErr(String(e));
    }
  };
  return (
    <div className="mt-2">
      <button
        className="text-primary text-xs underline"
        onClick={() => {
          const n = !open;
          setOpen(n);
          if (n && lines === null) load();
        }}
      >
        {open ? "收起日志" : label}
      </button>
      {open && (
        <div className="mt-1">
          <button
            className="text-primary mb-1 text-xs underline"
            onClick={load}
          >
            刷新
          </button>
          {err && <p className="text-destructive text-xs">{err}</p>}
          {lines === null && !err && (
            <p className="text-muted-foreground text-xs">读取中…</p>
          )}
          {lines && (
            <pre className="bg-muted/50 max-h-64 overflow-auto rounded p-2 text-[11px] leading-relaxed whitespace-pre-wrap">
              {lines.join("\n")}
            </pre>
          )}
        </div>
      )}
    </div>
  );
}

function ComputerSection({ sys }: { sys: Sys }) {
  const orch = sys?.orchestrator;
  return (
    <div>
      <Card title="助手能替你做的事">
        <Row k={toolLabel("check_order")} v="用安全盒里的密码代你登录；账号打码显示，并给出核对码" />
        <Row k={toolLabel("ask_peer")} v="通过加密通道问 bob / alice" />
        <Row k={toolLabel("message_peer")} v="发送前先检查内容；敏感的会先问你批不批准" />
      </Card>
      <Card title="VM（助手干活用的电脑）">
        <Row
          k="状态"
          v={
            <Badge
              ok={!!sys?.health?.sandbox}
              text={sys?.health?.sandbox ? "在线" : "离线"}
            />
          }
        />
        <Row k="能做什么" v="运行命令、保存技能、使用技能、查看有哪些技能" />
        <Row
          k="已有技能"
          v={
            sys?.sandboxSkills
              ? sys.sandboxSkills
                  .map((x: any) => x.name.replace(/\.\w+$/, ""))
                  .join("、") || "空"
              : "暂时读不到"
          }
        />
        <Row k="安全" v="和别的服务隔开；里面的程序冒用身份发请求会被拦下" />
        <Row
          k="正在运行的程序"
          v={
            sys?.sandboxDetail?.processes
              ? sys.sandboxDetail.processes
                  .map((x: any) => `${x.pid}: ${x.cmd.slice(0, 48)}`)
                  .join(" · ") || "无"
              : "暂时读不到"
          }
        />
      </Card>
      <Card title="VM 里的命令窗口（实时）">
        {sys?.sandboxDetail?.sessions?.length ? (
          sys.sandboxDetail.sessions.map((ss: any) => (
            <div key={ss.sid} className="mb-3">
              <div className="flex items-center justify-between">
                <span className="font-mono text-sm">
                  窗口「{ss.sid === "main" ? "主" : ss.sid}」 · 所在文件夹 {ss.cwd}
                </span>
                <Badge ok={!!ss.alive} text={ss.alive ? "开着" : "已关闭"} />
              </div>
              {ss.terminal ? (
                <pre className="bg-muted/50 mt-1 max-h-56 overflow-auto rounded p-2 text-[11px] leading-relaxed whitespace-pre-wrap">
                  {ss.terminal}
                </pre>
              ) : (
                <p className="text-muted-foreground text-xs">暂无输出</p>
              )}
            </div>
          ))
        ) : (
          <p className="text-muted-foreground text-sm">
            现在没有命令窗口。让助手跑一条命令，这里就会出现。
          </p>
        )}
      </Card>
      <Card title="VM 最近的运行记录">
        {sys?.sandboxDetail?.journal?.length ? (
          sys.sandboxDetail.journal.slice(0, 15).map((e: any, i: number) => (
            <div key={i} className="border-border border-b py-1.5 last:border-0">
              <div className="flex items-center justify-between gap-2">
                <span className="font-mono text-xs break-all">{e.label}</span>
                <span className="shrink-0 text-xs">
                  <Badge ok={e.exit === 0} text={e.exit === 0 ? "成功" : `出错（代码 ${e.exit}）`} /> {e.ms} 毫秒
                </span>
              </div>
              <p className="text-muted-foreground text-[11px]">
                {new Date(e.ts * 1000).toLocaleTimeString("zh-CN", {
                  hour12: false,
                })}
                {e.session ? ` · 窗口「${e.session === "main" ? "主" : e.session}」` : " · 单次运行"}
              </p>
              {e.preview ? (
                <pre className="bg-muted/50 mt-1 max-h-24 overflow-auto rounded p-1.5 text-[11px] whitespace-pre-wrap">
                  {e.preview}
                </pre>
              ) : null}
            </div>
          ))
        ) : (
          <p className="text-muted-foreground text-sm">还没有运行记录</p>
        )}
      </Card>
      <Card title="长任务记录">
        {orch ? (
          <>
            <Row k="最近任务" v={orch.task} />
            <Row
              k="状态"
              v={`${LEDGER_STATUS[orch.status] ?? orch.status}，${orch.done_steps.length}/${orch.steps.length} 步`}
            />
            <Row
              k="说明"
              v="记录不放在 VM 里，VM 重建后也能接着做"
            />
          </>
        ) : (
          <p className="text-muted-foreground text-sm">记录暂时读不到</p>
        )}
      </Card>
    </div>
  );
}

const VOLUME_INFO: Record<string, [string, string]> = {
  home_data: ["你的文件", "收件箱、聊天记录；归收件箱服务用"],
  home_staged: ["等待写入的文件", "先放在这里，再写进你的文件"],
  home_checkpoints: ["你的文件的留底", "用来退回到之前的样子"],
  authd_secrets: ["钥匙", "只有钥匙保管服务能打开"],
  state_data: ["批准与检查记录", "归权限检查服务用"],
  bob_share: ["分享给 bob 的文件", "bob 只能看，不能改"],
  alice_share: ["分享给 alice 的文件", "alice 只能看，不能改"],
  bob_mail: ["bob 的信箱", "只有 bob 自己用"],
  alice_mail: ["alice 的信箱", "只有 alice 自己用"],
  sandbox_ws: ["VM 的工作文件夹", "干活时的文件和成果"],
  sandbox_skills: ["VM 的技能", "助手保存下来的技能"],
  checkpoints_data: ["VM 的留底", "用来把 VM 退回到之前的样子"],
  pg_data: ["本机数据库", "备用的一份"],
};

function FilesystemSection({ sys }: { sys: Sys }) {
  const vols: string[] = sys?.volumes ?? [];
  return (
    <div>
      <p className="text-muted-foreground mb-3 text-sm">
        文件分开存放，谁能打开哪一块是固定好的：同伴助手碰不到你的文件，
        更碰不到钥匙。下面是现在真实存在的每一块存储。
      </p>
      {vols.map((full) => {
        const short = full.replace(/^hatch-os-lab_/, "");
        const info = VOLUME_INFO[short];
        return (
          <Card key={full}>
            <Row
              k={info?.[0] ?? (full.startsWith("fork-") ? "复制出来的电脑的文件" : "其他存储")}
              v={<span title={full}>{info?.[1] ?? `编号 ${short.slice(0, 16)}`}</span>}
            />
          </Card>
        );
      })}
      {vols.length === 0 && (
        <p className="text-muted-foreground text-sm">暂时读不到存储列表</p>
      )}
    </div>
  );
}

function VoiceInputSection() {
  const [text, setText] = useState("");
  const [listening, setListening] = useState(false);
  const recRef = useRef<any>(null);
  const toggle = () => {
    const SR =
      (window as any).SpeechRecognition ||
      (window as any).webkitSpeechRecognition;
    if (!SR) {
      toast.error("当前浏览器不支持语音识别");
      return;
    }
    if (listening) {
      recRef.current?.stop();
      setListening(false);
      return;
    }
    const rec = new SR();
    rec.lang =
      localStorage.getItem("replica-lang") === "English" ? "en-US" : "zh-CN";
    rec.interimResults = true;
    rec.onresult = (e: any) => {
      const s = Array.from(e.results)
        .map((r: any) => r[0].transcript)
        .join("");
      setText(s);
    };
    rec.onend = () => setListening(false);
    recRef.current = rec;
    rec.start();
    setListening(true);
  };
  return (
    <div>
      <Card title="语音输入">
        <Row k="识别语言" v="中文（zh-CN）" />
        <Row k="识别方式" v="浏览器自带的语音识别" />
        <div className="mt-3 flex gap-2">
          <Button size="sm" onClick={toggle}>
            {listening ? "停止聆听" : "开始说话"}
          </Button>
        </div>
        <textarea
          className="bg-background mt-3 h-24 w-full rounded-md border p-2 text-sm"
          value={text}
          onChange={(e) => setText(e.target.value)}
          placeholder="识别结果会出现在这里"
        />
      </Card>
    </div>
  );
}

function WalletSection() {
  return (
    <div>
      <Card title="代付规矩（你 2026-12-09 定的）">
        <p className="text-sm">
          付款前先让我选卡。不设默认卡，先列可选卡、你选定后再付；
          所给卡与你的选择不符时停下说明，不得悄悄替换。Shop Pay 已断开。
        </p>
      </Card>
      <Card title="三卡分工（无卡号，只记分工）">
        <Row k="Amex BCE" v="网购 / 超市 / 加油 3%" />
        <Row k="Freedom Unlimited" v="餐厅 / 药店 3%，兜底 1.5%，Costco 只能刷它" />
        <Row k="Choice Rewards" v="出国卡，无境外交易费" />
      </Card>
      <p className="text-muted-foreground text-sm">
        这里不会真的付款，只记着你定的规矩。
      </p>
    </div>
  );
}

const VAULT_ERRORS: [string, string][] = [
  ["bound_origin must be", "绑定站点要写成 https://域名，不带路径，例如 https://www.bestbuy.com"],
  ["required", "有必填项没填"],
  ["not_found", "这一条已经不在了"],
  ["builtin", "系统内置条目不能改动"],
  ["vault_admin_unreachable", "安全盒暂时连不上"],
];

async function vaultCall(method: string, body?: unknown) {
  const r = await fetch("/api/vault", {
    method,
    cache: "no-store",
    ...(body
      ? {
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify(body),
        }
      : {}),
  });
  const d = await r.json().catch(() => ({}));
  if (!r.ok) {
    const code = String(d.error ?? r.status);
    throw new Error(
      VAULT_ERRORS.find(([k]) => code.includes(k))?.[1] ?? `操作失败（${code}）`,
    );
  }
  return d;
}

/** 新增和编辑共用。编辑时账号、密码留空 = 不变；旧值读不出来，所以不预填。 */
function VaultForm({
  entry,
  onDone,
  onCancel,
}: {
  entry?: VaultEntry;
  onDone: () => void;
  onCancel: () => void;
}) {
  const [label, setLabel] = useState(entry?.label ?? "");
  const [origin, setOrigin] = useState(entry?.bound_origin ?? "");
  const [username, setUsername] = useState("");
  const [password, setPassword] = useState("");
  const [busy, setBusy] = useState(false);
  const uid = React.useId();

  const submit = async (ev: React.FormEvent) => {
    ev.preventDefault();
    setBusy(true);
    try {
      if (entry) {
        await vaultCall("PATCH", {
          entry_id: entry.id,
          label: label.trim(),
          ...(origin.trim() !== entry.bound_origin && {
            bound_origin: origin.trim(),
          }),
          ...(username.trim() && { username: username.trim() }),
          ...(password && { password }),
        });
      } else {
        await vaultCall("POST", {
          label: label.trim(),
          bound_origin: origin.trim(),
          username: username.trim(),
          password,
        });
      }
      toast.success(entry ? "已保存" : "已新增");
      onDone();
    } catch (e) {
      toast.error((e as Error).message);
      setBusy(false);
    }
  };

  const ready =
    label.trim() && origin.trim() && (entry || (username.trim() && password));

  return (
    <form
      onSubmit={submit}
      className="grid gap-3"
      autoComplete="off"
      data-testid="vault-form"
    >
      <div className="grid gap-1.5">
        <Label htmlFor={`${uid}-label`}>标签</Label>
        <Input
          id={`${uid}-label`}
          name="vault-label"
          value={label}
          onChange={(e) => setLabel(e.target.value)}
          placeholder="bestbuy.com"
        />
      </div>
      <div className="grid gap-1.5">
        <Label htmlFor={`${uid}-origin`}>绑定站点</Label>
        <Input
          id={`${uid}-origin`}
          name="vault-origin"
          value={origin}
          onChange={(e) => setOrigin(e.target.value)}
          placeholder="https://www.bestbuy.com"
        />
      </div>
      <div className="grid gap-1.5">
        <Label htmlFor={`${uid}-username`}>账号</Label>
        <Input
          id={`${uid}-username`}
          name="vault-username"
          autoComplete="off"
          value={username}
          onChange={(e) => setUsername(e.target.value)}
          placeholder={entry ? `${entry.username_hint}（留空不变）` : ""}
        />
      </div>
      <div className="grid gap-1.5">
        <Label htmlFor={`${uid}-password`}>密码</Label>
        <PasswordInput
          id={`${uid}-password`}
          name="vault-password"
          autoComplete="new-password"
          value={password}
          onChange={(e) => setPassword(e.target.value)}
          placeholder={entry ? "重新输入以覆盖（留空不变）" : ""}
        />
      </div>
      <div className="flex gap-2">
        <Button type="submit" size="sm" disabled={busy || !ready}>
          {busy ? "保存中…" : "保存"}
        </Button>
        <Button type="button" size="sm" variant="ghost" onClick={onCancel}>
          取消
        </Button>
      </div>
    </form>
  );
}

function VaultSection({ active }: { active: boolean }) {
  const [entries, setEntries] = useState<VaultEntry[] | null>(null);
  const [error, setError] = useState<string | null>(null);
  // 正在编辑的条目 id；"new" = 新增
  const [editing, setEditing] = useState<string | null>(null);

  const load = useCallback(async () => {
    try {
      const d = await vaultCall("GET");
      setEntries(d.entries ?? []);
      setError(null);
    } catch (e) {
      setError((e as Error).message);
    }
  }, []);

  useEffect(() => {
    if (active) load();
  }, [active, load]);

  const done = () => {
    setEditing(null);
    load();
  };

  const remove = async (id: string) => {
    try {
      await vaultCall("DELETE", { entry_id: id });
      toast.success("已删除");
    } catch (e) {
      toast.error((e as Error).message);
    }
    load();
  };

  return (
    <div>
      <div className="mb-3 flex items-start justify-between gap-4">
        <p className="text-muted-foreground text-sm">
          密码由你在这里直接存入安全盒，不经过助手，存入后不再显示。
        </p>
        <Button
          size="sm"
          className="shrink-0"
          onClick={() => setEditing("new")}
          disabled={editing === "new"}
        >
          新增
        </Button>
      </div>
      {editing === "new" && (
        <Card title="新增条目">
          <VaultForm onDone={done} onCancel={() => setEditing(null)} />
        </Card>
      )}
      {error && <p className="text-danger mb-3 text-sm">{error}</p>}
      {entries?.length === 0 && (
        <p className="text-muted-foreground text-sm">还没有条目。</p>
      )}
      {entries?.map((e) => (
        <div key={e.id} data-testid={`vault-entry-${e.id}`}>
          <Card>
            {editing === e.id ? (
              <VaultForm
                entry={e}
                onDone={done}
                onCancel={() => setEditing(null)}
              />
            ) : e.kind !== "password" ? (
              <>
                <div className="font-medium">{e.label}</div>
                <p className="text-muted-foreground mt-1 text-sm">
                  系统自带的钥匙，用于助手之间通信，没有账号和绑定站点，不能编辑或删除。
                </p>
              </>
            ) : (
              <>
                <div className="flex items-center justify-between gap-2">
                  <span className="font-medium break-all">{e.label}</span>
                  <span className="flex shrink-0 gap-1">
                    <Button
                      size="sm"
                      variant="ghost"
                      onClick={() => setEditing(e.id)}
                    >
                      编辑
                    </Button>
                    <Button
                      size="sm"
                      variant="ghost"
                      className="text-danger hover:text-danger"
                      onClick={() => remove(e.id)}
                    >
                      删除
                    </Button>
                  </span>
                </div>
                <Row k="账号" v={e.username_hint} />
                <Row k="绑定站点" v={e.bound_origin} />
              </>
            )}
          </Card>
        </div>
      ))}
    </div>
  );
}

function ApprovalLevelsCard({ sys }: { sys: Sys }) {
  const [d, setD] = useState<any>(null);
  const [err, setErr] = useState(false);
  const load = useCallback(async () => {
    try {
      const r = await fetch("/api/approval-levels", { cache: "no-store" });
      if (!r.ok) throw new Error();
      setD(await r.json());
      setErr(false);
    } catch {
      setErr(true);
    }
  }, []);
  useEffect(() => {
    load();
  }, [load, sys]);
  const save = async (subject: string, level: string | null) => {
    const r = await fetch("/api/approval-levels", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(
        level === null ? { subject, action: "clear" } : { subject, level },
      ),
    });
    if (r.ok) {
      setD(await r.json());
      toast.success("审批等级已保存，即时生效");
    } else toast.error("保存失败");
  };
  const sel = (value: string, onChange: (v: string) => void, label: string, inherit?: string) => (
    <select
      aria-label={label}
      className="bg-background text-foreground rounded border px-2 py-1 text-sm"
      value={value}
      onChange={(e) => onChange(e.target.value)}
    >
      {inherit && <option value="">{inherit}</option>}
      {(d?.levels ?? []).map((l: string) => (
        <option key={l} value={l}>
          {levelLabel(l)}
        </option>
      ))}
    </select>
  );
  const live: string[] = d?.threadIds ?? [];
  const orphans = Object.keys(d?.overrides ?? {}).filter((t) => !live.includes(t));
  const row = (id: string, orphan = false) => {
    const own = d.overrides[id];
    return (
      <div key={id} className="flex items-center justify-between gap-2 py-1.5 text-sm" data-testid={`level-row-${id}`}>
        <span className="break-all">
          {id.slice(0, 8)}…
          {orphan && <span className="text-muted-foreground"> （对话已删除）</span>}
          {!own && <span className="text-muted-foreground"> 跟随默认：{levelLabel(d.default)}</span>}
        </span>
        <span className="flex items-center gap-1">
          {sel(own ?? "", (v) => save(`thread:${id}`, v || null), `对话 ${id.slice(0, 8)} 的审批等级`, `跟随默认（${levelLabel(d.default)}）`)}
          {orphan && (
            <Button size="sm" variant="ghost" onClick={() => save(`thread:${id}`, null)} aria-label="清理该行">
              <Trash2 className="h-4 w-4" />
            </Button>
          )}
        </span>
      </div>
    );
  };
  return (
    <Card title="审批等级">
      {err && <div className="text-sm">暂时读不到</div>}
      {d && (
        <>
          <Row k="默认等级" v={sel(d.default, (v) => save("default", v), "默认审批等级")} />
          <p className="text-muted-foreground my-2 text-xs">
            先看对话自己设的，没设就用默认的；另开的任务跟随派出它的那条对话。改完马上生效。
          </p>
          <div className="mb-1 text-sm font-medium">
            对话（{live.length}），其中单独设过的 {live.filter((t) => d.overrides[t]).length} 条
          </div>
          {live.map((t) => row(t))}
          {orphans.length > 0 && (
            <>
              <div className="mt-2 mb-1 text-sm font-medium">已删除对话留下的设置（{orphans.length}）</div>
              {orphans.map((t) => row(t, true))}
            </>
          )}
        </>
      )}
    </Card>
  );
}

function PermissionsSection({ sys }: { sys: Sys }) {
  const policy = sys?.policy ?? {};
  return (
    <div>
      <ApprovalLevelsCard sys={sys} />
      <p className="text-muted-foreground mb-3 text-sm">
        每个角色能做什么是固定好的，超出范围的当场拦下并记录。下面是现在的规定。
      </p>
      {Object.entries(policy).map(([caller, scope]: [string, any]) => (
        <Card key={caller} title={whoLabel(caller)}>
          <Row k="可用动作" v={(scope.allowed_actions ?? []).map(actionLabel).join("、") || "无"} />
          {scope.may_message && (
            <Row k="可发消息给" v={scope.may_message.map(whoLabel).join("、") || "无"} />
          )}
        </Card>
      ))}
      <div className="mb-2 font-medium">最近的检查记录</div>
      {(sys?.auditTail ?? []).map((a: any, i: number) => (
        <div key={i} className="py-1 text-sm">
          <span className="text-muted-foreground">
            {new Date(a.ts * 1000).toLocaleTimeString()}
          </span>{" "}
          {whoLabel(a.caller)} · {actionLabel(a.action)} · {auditVerdict(a.verdict)}
        </div>
      ))}
    </div>
  );
}

function ChannelsSection({ sys }: { sys: Sys }) {
  return (
    <div>
      <Card title="你的收件箱">
        <Row k="总消息" v={sys ? `${sys.inbox.total} 条` : "…"} />
        {Object.entries(sys?.inbox?.byFrom ?? {}).map(([f, n]: any) => (
          <Row key={f} k={`来自 ${whoLabel(f)}`} v={`${n} 条`} />
        ))}
      </Card>
      {(["bob", "alice"] as const).map((p) => (
        <Card key={p} title={`${p} 的信箱（同伴助手之间的消息）`}>
          <Row k="收到" v={`${sys?.received?.[p]?.length ?? 0} 条`} />
          {(sys?.received?.[p] ?? [])
            .slice(-3)
            .map((m: any, i: number) => (
              <Row
                key={i}
                k={`来自 ${whoLabel(m.from)}`}
                v={`${m.payload}（${m.proof_ok ? "已确认是本人发的" : "没有确认是谁发的"}）`}
              />
            ))}
        </Card>
      ))}
      <p className="text-muted-foreground text-sm">
        同伴助手之间不直接联系：每条消息都经过统一的进出口，盖章后由收的一方核对。
      </p>
    </div>
  );
}

/** docker 的 "Up 18 hours (healthy)" → 「已运行 18 小时」；认不出的原样显示 */
const containerStatus = (s: string) => {
  const m = /^(Up|Exited \(\d+\)) (?:about |About )?(an?|\d+|Less than a) (second|minute|hour|day|week|month)s?( ago)?/.exec(s ?? "");
  if (!m) return s;
  const unit = { second: "秒", minute: "分钟", hour: "小时", day: "天", week: "周", month: "个月" }[m[3]];
  const n = /^\d+$/.test(m[2]) ? m[2] : m[2].startsWith("Less") ? "不到 1" : "1";
  return m[1] === "Up" ? `已运行 ${n} ${unit}` : `${n} ${unit}前停止`;
};

function DevicesSection({ sys }: { sys: Sys }) {
  return (
    <div>
      <p className="text-muted-foreground mb-3 text-sm">
        下面这些服务都跑在你自己的电脑上，助手后台和网页界面也是。
      </p>
      <Card title="主要程序的日志">
        <Row k="助手后台" v={<LogViewer source="backend" />} />
        <Row k="网页界面" v={<LogViewer source="frontend" />} />
        <Row k="外网访问通道" v={<LogViewer source="tunnel" />} />
      </Card>
      {(sys?.containers ?? []).map((c: any) => (
        <Card key={c.name}>
          <div className="flex items-center justify-between">
            <span className="font-medium" title={c.name}>{serviceLabel(c.service)}</span>
            <Badge ok={c.state === "running"} text={CONTAINER_STATE[c.state] ?? c.state} />
          </div>
          <Row k="状态" v={containerStatus(c.status)} />
          <LogViewer source={c.name} />
        </Card>
      ))}
    </div>
  );
}

function DataSection({ sys, refresh }: { sys: Sys; refresh: () => void }) {
  const del = async (id: string) => {
    const r = await fetch("/api/system", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ action: "delete-thread", threadId: id }),
    });
    const d = await r.json();
    if (d.deleted) {
      toast.success("对话已删除");
      refresh();
    } else toast.error("删除失败");
  };
  const exp = () => {
    const blob = new Blob([JSON.stringify(sys?.threads ?? [], null, 2)], {
      type: "application/json",
    });
    const a = document.createElement("a");
    a.href = URL.createObjectURL(blob);
    a.download = "threads-export.json";
    a.click();
    URL.revokeObjectURL(a.href);
  };
  return (
    <div>
      <Card title="对话数据">
        <Row
          k="自动保存的对话进度"
          v={
            sys?.checkpointCount != null
              ? `${sys.checkpointCount} 份，重启不丢`
              : "暂时读不到"
          }
        />
        <Button size="sm" variant="outline" onClick={exp}>
          <Download className="mr-1 h-3.5 w-3.5" />
          导出对话清单
        </Button>
      </Card>
      <div className="mb-2 font-medium">对话（{sys?.threads?.length ?? 0}）</div>
      {(sys?.threads ?? []).map((t: any) => (
        <div
          key={t.id}
          className="flex items-center justify-between py-1.5 text-sm"
        >
          <span className="break-all">
            {t.id.slice(0, 8)}…{" "}
            <span className="text-muted-foreground">
              {t.updatedAt ? new Date(t.updatedAt).toLocaleString() : ""}
            </span>
          </span>
          <Button
            size="sm"
            variant="ghost"
            onClick={() => del(t.id)}
            aria-label="删除对话"
          >
            <Trash2 className="h-4 w-4" />
          </Button>
        </div>
      ))}
    </div>
  );
}

function VoiceAvatarSection() {
  const [name, setNameRaw] = usePref(
    "replica-assistant-name",
    "主助手",
  );
  const setName = (v: string) => {
    setNameRaw(v);
    window.dispatchEvent(new Event("replica-name-changed"));
  };
  const [voices, setVoices] = useState<SpeechSynthesisVoice[]>([]);
  const [voiceName, setVoiceName] = useState("");
  useEffect(() => {
    const load = () => setVoices(window.speechSynthesis?.getVoices() ?? []);
    load();
    window.speechSynthesis?.addEventListener("voiceschanged", load);
    return () =>
      window.speechSynthesis?.removeEventListener("voiceschanged", load);
  }, []);
  const speak = () => {
    const u = new SpeechSynthesisUtterance(
      "你好，我是你的助手，这是一段试听。",
    );
    const v = voices.find((x) => x.name === voiceName);
    if (v) u.voice = v;
    u.lang =
      v?.lang ??
      (localStorage.getItem("replica-lang") === "English"
        ? "en-US"
        : "zh-CN");
    window.speechSynthesis?.speak(u);
  };
  return (
    <div>
      <Card title="虚拟形象">
        <Label>助手显示名</Label>
        <Input
          value={name}
          onChange={(e) => setName(e.target.value)}
          className="mt-1"
        />
        <p className="text-muted-foreground mt-2 text-xs">
          只保存在这个浏览器里。
        </p>
      </Card>
      <Card title="声音（浏览器自带）">
        <div className="flex flex-wrap gap-2">
          {voices.slice(0, 12).map((v) => (
            <Button
              key={v.name}
              size="sm"
              variant={voiceName === v.name ? "default" : "outline"}
              onClick={() => setVoiceName(v.name)}
            >
              {v.name}（{v.lang}）
            </Button>
          ))}
        </div>
        <Button size="sm" className="mt-3" onClick={speak}>
          试听
        </Button>
      </Card>
    </div>
  );
}

function HelpSection() {
  const links: [string, string][] = [
    ["Camusama/hatch-os-lab", "https://github.com/Camusama/hatch-os-lab"],
    ["Camusama/agent-backend", "https://github.com/Camusama/agent-backend"],
    ["Camusama/agent-chat-ui", "https://github.com/Camusama/agent-chat-ui"],
  ];
  return (
    <div>
      <Card title="关于这个项目">
        {links.map(([label, url]) => (
          <Row
            key={url}
            k={label}
            v={
              <a
                className="text-brand underline"
                href={url}
                target="_blank"
                rel="noreferrer"
              >
                打开仓库
              </a>
            }
          />
        ))}
        <Row k="路线图" v="代码仓库 docs/replication-roadmap.md" />
        <Row k="架构说明" v="agent-backend/docs/ARCHITECTURE.md" />
        <Row k="蓝本" v="Meta《How We Built Muse Network》" />
      </Card>
    </div>
  );
}

function SignoutSection({ close }: { close: () => void }) {
  const out = () => {
    for (const k of [
      "replica-lang",
      "replica-appearance",
      "replica-assistant-name",
    ])
      localStorage.removeItem(k);
    toast.success("这个浏览器里的偏好已清除");
    close();
  };
  return (
    <div>
      <p className="text-muted-foreground mb-3 text-sm">
        这里的“退出”只清掉这个浏览器里存的偏好，不会退出登录。
      </p>
      <Button variant="outline" onClick={out}>
        <LogOut className="mr-1 h-4 w-4" />
        清除这个浏览器里的偏好
      </Button>
    </div>
  );
}
