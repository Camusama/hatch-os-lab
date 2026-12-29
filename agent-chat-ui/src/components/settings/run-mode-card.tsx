"use client";

import { useEffect, useState } from "react";
import { loadEngine, loadPace } from "@/lib/api/system";
import { PACE_TIER, paceReason, wakeReason } from "@/lib/plain-words";
import { Card, Row } from "./parts";

const REFRESH_MS = 2000;

/** 引擎编号 → [名称, 说明] */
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

const duration = (ms?: number) => {
  if (ms == null) return "—";
  if (ms >= 60000) return `${ms / 60000} 分钟`;
  return ms >= 1000 ? `${ms / 1000} 秒` : `${ms} 毫秒`;
};

/** 助手用哪种引擎、后台多久检查一次：直接读编排服务的 /hub/engine 与 /hub/pace。 */
export function RunModeCard() {
  const [engine, setEngine] = useState<any>(null);
  const [pace, setPace] = useState<any>(null);
  useEffect(() => {
    let alive = true;
    const load = async () => {
      const [nextEngine, nextPace] = await Promise.all([
        loadEngine().catch(() => null),
        loadPace().catch(() => null),
      ]);
      if (!alive) return;
      setEngine(nextEngine);
      setPace(nextPace);
    };
    void load();
    const timer = setInterval(load, REFRESH_MS);
    return () => {
      alive = false;
      clearInterval(timer);
    };
  }, []);
  return (
    <Card title="助手的运行方式">
      <EngineRows engine={engine} />
      <PaceRows pace={pace} />
    </Card>
  );
}

function EngineRows({ engine }: { engine: any }) {
  return (
    <div data-testid="engine-card">
      <Row
        label="当前方式"
        value={
          <span
            data-testid="engine-name"
            data-engine={engine?.engine}
          >
            {engine ? (ENGINE[engine.engine]?.[0] ?? engine.engine) : "…"}
          </span>
        }
      />
      <Row
        label="说明"
        value={engine ? (ENGINE[engine.engine]?.[1] ?? engine.label) : "…"}
      />
      <Row
        label="可选方式"
        value={
          engine
            ? engine.available
                .map((x: any) => ENGINE[x.name]?.[0] ?? x.name)
                .join(" / ")
            : "…"
        }
      />
      <Row
        label="切换方式"
        value="需要在后台改配置并重启，这里不能切换"
      />
      <Row
        label="能力"
        value={
          engine
            ? Object.entries(engine.capabilities)
                .map(([k, v]) => `${CAPABILITY[k] ?? k}${v ? "" : "（没有）"}`)
                .join("、")
            : "…"
        }
      />
    </div>
  );
}

function PaceRows({ pace }: { pace: any }) {
  const ago = (ts?: number | null) =>
    ts && pace?.now ? `${Math.max(0, Math.round(pace.now - ts))} 秒前` : "—";
  const intervals = pace?.intervals_ms;
  return (
    <div
      data-testid="pace-card"
      className="mt-2 border-t pt-2"
    >
      <Row
        label="后台检查节奏"
        value={
          <b
            data-testid="pace-tier"
            data-tier={pace?.tier}
          >
            {pace ? (PACE_TIER[pace.tier] ?? pace.tier) : "…"}
          </b>
        }
      />
      <Row
        label="从何时开始"
        value={ago(pace?.since)}
      />
      <Row
        label="上次切换原因"
        value={paceReason(pace?.history?.at(-1)?.reason ?? pace?.reason)}
      />
      <Row
        label="现在的依据"
        value={paceReason(pace?.reason)}
      />
      <Row
        label="多久检查一次"
        value={`忙时 ${duration(intervals?.busy)} / 等你批准时 ${duration(intervals?.parked)} / 空闲时 ${duration(intervals?.idle)}`}
      />
      <Row
        label="眼下情况"
        value={
          pace?.conditions
            ? `进行中的任务 ${pace.conditions.running_subconversations} 个（在干活 ${pace.conditions.running_active}），等你批准的对话 ${pace.conditions.waiting_on_owner} 条，距上次活动 ${Math.round(pace.conditions.since_activity_s)} 秒`
            : "—"
        }
      />
      <Row
        label="最近唤醒"
        value={
          pace
            ? `${wakeReason(pace.last_wake_reason)}（${ago(pace.last_wake_at)}，共 ${pace.wakes} 次）`
            : "—"
        }
      />
      <Row
        label="切换次数 / 检查次数"
        value={pace ? `${pace.switches} / ${pace.ticks}` : "—"}
      />
      <Row
        label="规则"
        value="有任务在做或刚有活动算忙时；只剩等你批准的算等你批准时；都没有算空闲时"
      />
    </div>
  );
}
