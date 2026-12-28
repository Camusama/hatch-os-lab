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
  const [assistantName, setAssistantName] = useState("复刻版主 agent");
  useEffect(() => {
    const read = () =>
      setAssistantName(
        localStorage.getItem("replica-assistant-name") ?? "复刻版主 agent",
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
              Muse Network 复刻栈 · 本地版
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
    <Card title="引擎与协调器节奏">
      <div data-testid="engine-card">
        <Row k="当前引擎" v={<span data-testid="engine-name">{eng?.engine ?? "…"}</span>} />
        <Row k="引擎说明" v={eng?.label ?? "…"} />
        <Row
          k="可选引擎"
          v={eng ? eng.available.map((x: any) => x.name).join(" / ") : "…"}
        />
        <Row k="切换方式" v={eng?.switch ?? "…"} />
        <Row
          k="能力声明"
          v={
            eng
              ? Object.entries(eng.capabilities)
                  .map(([k, v]) => `${k}=${String(v)}`)
                  .join("，")
              : "…"
          }
        />
      </div>
      <div data-testid="pace-card" className="mt-2 border-t pt-2">
        <Row k="当前档位" v={<b data-testid="pace-tier">{pace?.tier ?? "…"}</b>} />
        <Row k="本档起于" v={ago(pace?.since)} />
        <Row k="上次切换原因" v={pace?.history?.length ? pace.history[pace.history.length - 1].reason : pace?.reason ?? "—"} />
        <Row k="当前判定依据" v={pace?.reason ?? "—"} />
        <Row
          k="各档间隔"
          v={`busy ${fmt(iv?.busy)} / parked ${fmt(iv?.parked)} / idle ${fmt(iv?.idle)}`}
        />
        <Row
          k="条件快照"
          v={
            pace?.conditions
              ? `运行中子对话 ${pace.conditions.running_subconversations}（在干活 ${pace.conditions.running_active}，等审批 ${pace.conditions.waiting_on_owner}），距上次活动 ${Math.round(pace.conditions.since_activity_s)} 秒`
              : "—"
          }
        />
        <Row
          k="最近唤醒"
          v={pace ? `${pace.last_wake_reason ?? "—"}（${ago(pace.last_wake_at)}，共 ${pace.wakes} 次）` : "—"}
        />
        <Row k="切档次数 / tick 数" v={pace ? `${pace.switches} / ${pace.ticks}` : "—"} />
        <Row k="规则" v={pace?.rules ? `busy：${pace.rules.busy}；parked：${pace.rules.parked}；idle：${pace.rules.idle}` : "—"} />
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
        <Row k="账户" v="Tianbo Yang（本地复刻环境）" />
        <Row
          k="方案"
          v="自托管复刻栈：LangGraph 后端 + hatch-os-lab，无订阅计量"
        />
      </Card>
      <EnginePaceCard />
      <Card title="使用情况（真实计数）">
        <Row k="会话线程" v={sys ? `${sys.threads.length} 条` : "…"} />
        <Row
          k="检查点库"
          v={
            sys?.checkpointCount != null
              ? `${sys.checkpointCount} 个检查点（Supabase，唯一事实源）`
              : "不可达"
          }
        />
        <Row k="安全盒条目" v={sys?.vaultEntries != null ? `${sys.vaultEntries} 条` : "不可达"} />
        <Row
          k="收件箱消息"
          v={sys ? `${sys.inbox.total} 条（runtime mailbox）` : "…"}
        />
        <Row
          k="连接"
          v={sys?.connections ? `${sys.connections.length} 条（控制面）` : "…"}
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
          全站界面文字是上游模板的原文，没有做国际化，这里不冒充。
          主 agent 的对话语言跟随你的消息。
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
      <Card title="登录填充通道">
        <Row
          k="登录代理（loginagent 本人）"
          v={
            <Badge
              ok={!!sys?.health?.loginagent}
              text={sys?.health?.loginagent ? "在线" : "离线"}
            />
          }
        />
        <Row k="原理" v="密码只在安全盒与登录页之间流动，agent 永远拿不到明文" />
        <Row
          k="验证方式"
          v="每次填充返回审计回执哈希，可在安全盒审计链里对上"
        />
      </Card>
      <p className="text-muted-foreground text-sm">
        对照本体「浏览器」页：这里管的是复刻栈的浏览器登录通道。站点凭证在
        「安全存储」里由你本人直写，agent 只能请登录代理去填，
        和本体安全盒的规矩一致。
      </p>
    </div>
  );
}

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
      toast.success(`${connection} 已${action === "quarantine" ? "隔离" : "恢复"}`);
      refresh();
    } else toast.error("操作失败");
  };
  return (
    <div>
      <Card title="服务健康">
        <Row
          k="LangGraph 后端"
          v={
            <Badge
              ok={!!sys?.health?.backend}
              text={sys?.health?.backend ? "在线" : "离线"}
            />
          }
        />
        <Row
          k="Edge（海关）"
          v={
            <Badge
              ok={!!sys?.health?.edge}
              text={sys?.health?.edge ? "在线" : "离线"}
            />
          }
        />
        <Row
          k="控制面"
          v={
            <Badge
              ok={!!sys?.health?.controlPlane}
              text={sys?.health?.controlPlane ? "在线" : "离线"}
            />
          }
        />
        <Row
          k="Sandbox（执行面）"
          v={
            <Badge
              ok={!!sys?.health?.sandbox}
              text={sys?.health?.sandbox ? "在线" : "离线"}
            />
          }
        />
      </Card>
      <div className="mb-2 font-medium">连接（控制面注册表）</div>
      {(sys?.connections ?? []).map((c: any) => (
        <Card key={c.id}>
          <div className="flex items-center justify-between">
            <span className="font-medium">{c.id}</span>
            <Badge
              ok={c.status === "active"}
              text={c.status === "active" ? "生效中" : "已隔离"}
            />
          </div>
          <Row k="对端" v={c.peers.join(" ↔ ")} />
          <Row k="已发准入票" v={`${c.tickets_issued} 张`} />
          <div className="mt-2">
            {c.status === "active" ? (
              <Button
                size="sm"
                variant="outline"
                onClick={() => act(c.id, "quarantine")}
              >
                隔离这条连接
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
        隔离 = 控制面请 authd 撤销该连接的钥匙，整条链即刻失效（M5 已实测）。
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
      <Card title="主 agent 的工具（手）">
        <Row k="check_order" v="经安全盒填充登录、查订单（只回打码账号+回执哈希）" />
        <Row k="ask_peer" v="经 Peer Transport 加密通道问 bob / alice" />
        <Row k="message_peer" v="propose → 审查 → 凭哈希发送；扣下时弹审批卡" />
      </Card>
      <Card title="Sandbox（隔离执行面）">
        <Row
          k="状态"
          v={
            <Badge
              ok={!!sys?.health?.sandbox}
              text={sys?.health?.sandbox ? "在线" : "离线"}
            />
          }
        />
        <Row k="工具" v="sandbox_exec（持久会话）/ save_skill / run_skill / list_skills" />
        <Row
          k="技能库"
          v={
            sys?.sandboxSkills
              ? sys.sandboxSkills
                  .map((x: any) => `${x.name}（${x.bytes}B）`)
                  .join("、") || "空"
              : "不可达"
          }
        />
        <Row k="隔离" v="独立网络，只对 sentinel 开门；跑的代码伪造身份调 sentinel 会被拒" />
        <Row
          k="内部进程"
          v={
            sys?.sandboxDetail?.processes
              ? sys.sandboxDetail.processes
                  .map((x: any) => `${x.pid}: ${x.cmd.slice(0, 48)}`)
                  .join(" · ") || "无"
              : "不可达"
          }
        />
      </Card>
      <Card title="Sandbox 终端会话（实时）">
        {sys?.sandboxDetail?.sessions?.length ? (
          sys.sandboxDetail.sessions.map((ss: any) => (
            <div key={ss.sid} className="mb-3">
              <div className="flex items-center justify-between">
                <span className="font-mono text-sm">
                  session “{ss.sid}” · cwd {ss.cwd}
                </span>
                <Badge ok={!!ss.alive} text={ss.alive ? "存活" : "已死"} />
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
            暂无会话（在对话里让主 agent 用 sandbox_exec 带 session 跑一条命令，这里就会出现一个活终端）
          </p>
        )}
      </Card>
      <Card title="Sandbox 执行日志（最近）">
        {sys?.sandboxDetail?.journal?.length ? (
          sys.sandboxDetail.journal.slice(0, 15).map((e: any, i: number) => (
            <div key={i} className="border-border border-b py-1.5 last:border-0">
              <div className="flex items-center justify-between gap-2">
                <span className="font-mono text-xs break-all">{e.label}</span>
                <span className="shrink-0 text-xs">
                  <Badge ok={e.exit === 0} text={`exit=${e.exit}`} /> {e.ms}ms
                </span>
              </div>
              <p className="text-muted-foreground text-[11px]">
                {new Date(e.ts * 1000).toLocaleTimeString("zh-CN", {
                  hour12: false,
                })}
                {e.session ? ` · session=${e.session}` : " · 一次性"}
              </p>
              {e.preview ? (
                <pre className="bg-muted/50 mt-1 max-h-24 overflow-auto rounded p-1.5 text-[11px] whitespace-pre-wrap">
                  {e.preview}
                </pre>
              ) : null}
            </div>
          ))
        ) : (
          <p className="text-muted-foreground text-sm">暂无执行记录</p>
        )}
      </Card>
      <Card title="编排层账本（orchestrator）">
        {orch ? (
          <>
            <Row k="最近任务" v={orch.task} />
            <Row
              k="状态"
              v={`${orch.status}，${orch.done_steps.length}/${orch.steps.length} 步`}
            />
            <Row
              k="说明"
              v="账本在宿主机上，VM 拆了重建也能续跑（M2 已实测）"
            />
          </>
        ) : (
          <p className="text-muted-foreground text-sm">账本不可达</p>
        )}
      </Card>
    </div>
  );
}

const VOLUME_INFO: Record<string, [string, string]> = {
  home_data: ["runtime-cell", "/home（家目录：收件箱、聊天记录）"],
  authd_secrets: ["authd", "/secrets（只有它能挂）"],
  state_data: ["sentinel", "/state（审批登记+审计）"],
  bob_share: ["peer-bob", "/share（只读）"],
  alice_share: ["peer-alice", "/share（只读）"],
  bob_mail: ["peer-bob", "/mail（自己的信箱）"],
  alice_mail: ["peer-alice", "/mail（自己的信箱）"],
  sandbox_ws: ["sandbox", "/workspace（任务工作区与产物）"],
  sandbox_skills: ["sandbox", "/skills（技能库）"],
};

function FilesystemSection({ sys }: { sys: Sys }) {
  const vols: string[] = sys?.volumes ?? [];
  return (
    <div>
      <p className="text-muted-foreground mb-3 text-sm">
        隔离不靠自觉，靠卷分区：谁挂哪块卷是写死在 compose 里的，
        peer 碰不到家目录，更碰不到密钥卷。下面每一行都是 docker 里
        此刻真实存在的卷，对照表只负责解释它归谁、用在哪。
      </p>
      {vols.map((full) => {
        const short = full.replace(/^hatch-os-lab_/, "");
        const info = VOLUME_INFO[short];
        return (
          <Card key={full}>
            <Row k={short} v={info ? `${info[0]} · ${info[1]}` : "未登记用途"} />
            <Row k="docker 卷名" v={full} />
          </Card>
        );
      })}
      {vols.length === 0 && (
        <p className="text-muted-foreground text-sm">卷列表不可达</p>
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
        <Row k="引擎" v="浏览器自带 Web Speech API（本地设置页演示）" />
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
        复刻栈本身不处理真实支付；这一页复刻的是本体「钱包」的位置与你的规矩本身。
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
          密码由你在这里直接存入安全盒，不经过 agent，存入后不再显示。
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
                  系统内置的连接密钥，用于 agent 之间的通信，没有账号和绑定站点，不能编辑或删除。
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

const LEVEL_LABEL: Record<string, string> = {
  full: "full · 全放行",
  "approve-for-me": "approve-for-me · 敏感的扣卡（默认）",
  ask: "ask · 一切执行都要批准",
  sealed: "sealed · 一律拒绝",
};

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
          {LEVEL_LABEL[l] ?? l}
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
          {orphan && <span className="text-muted-foreground"> （线程已不存在）</span>}
          {!own && <span className="text-muted-foreground"> 继承默认：{d.default}</span>}
        </span>
        <span className="flex items-center gap-1">
          {sel(own ?? "", (v) => save(`thread:${id}`, v || null), `对话 ${id.slice(0, 8)} 的审批等级`, `继承默认（${d.default}）`)}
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
    <Card title="审批等级（Supabase · approval_levels）">
      {err && <div className="text-sm">不可达</div>}
      {d && (
        <>
          <Row k="默认等级" v={sel(d.default, (v) => save("default", v), "默认审批等级")} />
          <p className="text-muted-foreground my-2 text-xs">
            解析顺序：派发登记 → 对话自己的等级 → 派出它的父对话 → 默认。改完下一次工具调用即生效，无需重启。
          </p>
          <div className="mb-1 text-sm font-medium">
            对话（{live.length}），其中单独设过的 {live.filter((t) => d.overrides[t]).length} 条
          </div>
          {live.map((t) => row(t))}
          {orphans.length > 0 && (
            <>
              <div className="mt-2 mb-1 text-sm font-medium">残留的等级行（{orphans.length}）</div>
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
        每个 conversation 一份 scope，写死在 sentinel 的 policy 里，
        越权当场拒绝并记审计。下面是实时读到的原文。
      </p>
      {Object.entries(policy).map(([caller, scope]: [string, any]) => (
        <Card key={caller} title={caller}>
          <Row k="可用动作" v={(scope.allowed_actions ?? []).join("、") || "无"} />
          {scope.may_message && (
            <Row k="可发消息给" v={scope.may_message.join("、")} />
          )}
        </Card>
      ))}
      <div className="mb-2 font-medium">最近审计（sentinel）</div>
      {(sys?.auditTail ?? []).map((a: any, i: number) => (
        <div key={i} className="py-1 text-sm">
          <span className="text-muted-foreground">
            {new Date(a.ts * 1000).toLocaleTimeString()}
          </span>{" "}
          {a.caller} · {a.action} · {a.verdict}
        </div>
      ))}
    </div>
  );
}

function ChannelsSection({ sys }: { sys: Sys }) {
  return (
    <div>
      <Card title="runtime 信箱（user）">
        <Row k="总消息" v={sys ? `${sys.inbox.total} 条` : "…"} />
        {Object.entries(sys?.inbox?.byFrom ?? {}).map(([f, n]: any) => (
          <Row key={f} k={`来自 ${f}`} v={`${n} 条`} />
        ))}
      </Card>
      {(["bob", "alice"] as const).map((p) => (
        <Card key={p} title={`${p} 的信箱（peer 间中转）`}>
          <Row k="收到" v={`${sys?.received?.[p]?.length ?? 0} 条`} />
          {(sys?.received?.[p] ?? [])
            .slice(-3)
            .map((m: any, i: number) => (
              <Row
                key={i}
                k={`来自 ${m.from}`}
                v={`${m.payload}（证明 ${m.proof_ok ? "验过" : "未验"}）`}
              />
            ))}
        </Card>
      ))}
      <p className="text-muted-foreground text-sm">
        peer 之间不直连：一切消息经 edge 中转、authd 按连接签名、收方验签。
      </p>
    </div>
  );
}

function DevicesSection({ sys }: { sys: Sys }) {
  return (
    <div>
      <p className="text-muted-foreground mb-3 text-sm">
        这台“VM”就是 compose 里的 9 个 cell，跑在你的 MacBook Air 上；
        编排层（后端、前端、控制面）在 VM 外的宿主机上。
      </p>
      <Card title="宿主机进程日志（VM 之外）">
        <Row k="后端 LangGraph" v={<LogViewer source="backend" />} />
        <Row k="前端 Next.js" v={<LogViewer source="frontend" />} />
        <Row k="固定隧道" v={<LogViewer source="tunnel" />} />
      </Card>
      {(sys?.containers ?? []).map((c: any) => (
        <Card key={c.name}>
          <div className="flex items-center justify-between">
            <span className="font-medium">{c.name}</span>
            <Badge ok={c.state === "running"} text={c.state} />
          </div>
          <Row k="服务" v={c.service} />
          <Row k="状态" v={c.status} />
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
      toast.success("线程已删除");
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
      <Card title="会话数据">
        <Row
          k="检查点库"
          v={
            sys?.checkpointCount != null
              ? `${sys.checkpointCount} 个检查点 · Supabase · 重启不丢`
              : "不可达"
          }
        />
        <Button size="sm" variant="outline" onClick={exp}>
          <Download className="mr-1 h-3.5 w-3.5" />
          导出线程清单（JSON）
        </Button>
      </Card>
      <div className="mb-2 font-medium">线程（{sys?.threads?.length ?? 0}）</div>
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
            aria-label="删除线程"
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
    "复刻版主 agent",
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
      "你好，我是你的主 agent，这是一段试听。",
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
          本地保存。本体里这位叫木木枭；复刻栈里的主 agent 是 LangGraph 后端。
        </p>
      </Card>
      <Card title="声音（浏览器 TTS）">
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
      <Card title="复刻工程">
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
        <Row k="路线图" v="hatch-os-lab/docs/replication-roadmap.md（M1–M5 全绿）" />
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
    toast.success("本地偏好已清除（复刻环境无服务端账户会话）");
    close();
  };
  return (
    <div>
      <p className="text-muted-foreground mb-3 text-sm">
        复刻栈没有服务端账户会话，“退出”只清掉本页存的本地偏好。
      </p>
      <Button variant="outline" onClick={out}>
        <LogOut className="mr-1 h-4 w-4" />
        退出并清除本地偏好
      </Button>
    </div>
  );
}
