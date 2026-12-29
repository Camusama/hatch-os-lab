"use client";

import { useEffect, useState } from "react";
import { Button } from "@/components/ui/button";
import { loadEngine, loadPace, type Sys } from "@/lib/api/system";
import { PACE_TIER, paceReason, wakeReason } from "@/lib/plain-words";
import { Card, Row, usePref } from "./shared";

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

/** 引擎与协调器节奏：直接读编排服务的 /hub/engine 与 /hub/pace，不黑盒 */
function EnginePaceCard() {
  const [eng, setEng] = useState<any>(null);
  const [pace, setPace] = useState<any>(null);
  useEffect(() => {
    let alive = true;
    const load = async () => {
      try {
        const [a, b] = await Promise.all([
          loadEngine().catch(() => null),
          loadPace().catch(() => null),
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
    ms == null
      ? "—"
      : ms >= 60000
        ? `${ms / 60000} 分钟`
        : ms >= 1000
          ? `${ms / 1000} 秒`
          : `${ms} 毫秒`;
  return (
    <Card title="助手的运行方式">
      <div data-testid="engine-card">
        <Row
          k="当前方式"
          v={
            <span
              data-testid="engine-name"
              data-engine={eng?.engine}
            >
              {eng ? (ENGINE[eng.engine]?.[0] ?? eng.engine) : "…"}
            </span>
          }
        />
        <Row
          k="说明"
          v={eng ? (ENGINE[eng.engine]?.[1] ?? eng.label) : "…"}
        />
        <Row
          k="可选方式"
          v={
            eng
              ? eng.available
                  .map((x: any) => ENGINE[x.name]?.[0] ?? x.name)
                  .join(" / ")
              : "…"
          }
        />
        <Row
          k="切换方式"
          v="需要在后台改配置并重启，这里不能切换"
        />
        <Row
          k="能力"
          v={
            eng
              ? Object.entries(eng.capabilities)
                  .map(
                    ([k, v]) => `${CAPABILITY[k] ?? k}${v ? "" : "（没有）"}`,
                  )
                  .join("、")
              : "…"
          }
        />
      </div>
      <div
        data-testid="pace-card"
        className="mt-2 border-t pt-2"
      >
        <Row
          k="后台检查节奏"
          v={
            <b
              data-testid="pace-tier"
              data-tier={pace?.tier}
            >
              {pace ? (PACE_TIER[pace.tier] ?? pace.tier) : "…"}
            </b>
          }
        />
        <Row
          k="从何时开始"
          v={ago(pace?.since)}
        />
        <Row
          k="上次切换原因"
          v={paceReason(
            pace?.history?.length
              ? pace.history[pace.history.length - 1].reason
              : pace?.reason,
          )}
        />
        <Row
          k="现在的依据"
          v={paceReason(pace?.reason)}
        />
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
          v={
            pace
              ? `${wakeReason(pace.last_wake_reason)}（${ago(pace.last_wake_at)}，共 ${pace.wakes} 次）`
              : "—"
          }
        />
        <Row
          k="切换次数 / 检查次数"
          v={pace ? `${pace.switches} / ${pace.ticks}` : "—"}
        />
        <Row
          k="规则"
          v="有任务在做或刚有活动算忙时；只剩等你批准的算等你批准时；都没有算空闲时"
        />
      </div>
    </Card>
  );
}

export function GeneralSection({ sys }: { sys: Sys }) {
  const [lang, setLang] = usePref("replica-lang", "简体中文");
  const [appearance, setAppearanceRaw] = usePref("replica-appearance", "light");
  // 只在用户点击时切换（以前 effect 用初始值 "dark" 在挂载时先强制变深色，再被存储值改回，存在竞态）
  const setAppearance = (v: string) => {
    setAppearanceRaw(v);
    const dark = v === "dark";
    document.documentElement.classList.toggle("dark", dark);
  };
  return (
    <div>
      <Card title="本地账户">
        <Row
          k="账户"
          v="Tianbo Yang"
        />
        <Row
          k="方案"
          v="在自己的电脑上运行，不按订阅计费"
        />
      </Card>
      <EnginePaceCard />
      <Card title="使用情况（真实计数）">
        <Row
          k="对话"
          v={
            sys?.threads ? `${sys.threads.length} 条` : sys ? "暂时读不到" : "…"
          }
        />
        <Row
          k="自动保存的对话进度"
          v={
            sys?.checkpointCount != null
              ? `${sys.checkpointCount} 份，重启不丢`
              : "暂时读不到"
          }
        />
        <Row
          k="安全盒条目"
          v={
            sys?.vaultEntries != null ? `${sys.vaultEntries} 条` : "暂时读不到"
          }
        />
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
          界面文字目前只有中文，不会跟着切换。 助手说什么语言，跟着你的消息走。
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
