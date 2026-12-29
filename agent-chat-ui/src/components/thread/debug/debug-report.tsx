import { cn } from "@/lib/utils";
import type { DebugData } from "./debug-data";
import {
  asText,
  Badge,
  BOX,
  clock,
  count,
  Fields,
  Json,
  milliseconds,
  RAW_BOX,
  Section,
} from "./debug-parts";

/** 一轮的完整记录，一块一节；后端没给的整节不画，不放占位。 */
export function DebugReport({ data }: { data: DebugData }) {
  return (
    <>
      <Overview data={data} />
      <Usage
        calls={data.llm_calls}
        totals={data.totals}
      />
      <ToolRuns tools={data.tools} />
      <Errors errors={data.errors} />
      <Approvals
        gates={data.gates}
        approvals={data.approvals}
      />
      <Events events={data.events} />
      <RawData data={data} />
    </>
  );
}

function Overview({ data }: { data: DebugData }) {
  return (
    <Section title="基本信息">
      <Fields
        rows={[
          ["消息", `${data.message.type} · ${data.message.id}`],
          ["对话线程", data.thread_id],
          [
            "这一轮",
            `${data.turn_messages.length} 条消息，${data.runs.length} 个 run`,
          ],
        ]}
      />
      {data.runs.map((r) => (
        <div
          key={r.run_id}
          className={BOX}
        >
          <Fields
            rows={[
              ["run", r.run_id],
              [
                "状态",
                [
                  r.status,
                  r.outcome && `outcome=${r.outcome}`,
                  r.resume && "审批后续跑",
                  r.paused_for_approval && "停在审批卡上",
                ]
                  .filter(Boolean)
                  .join(" · "),
              ],
              ["开始", clock(r.started_at)],
              ["结束", clock(r.finished_at)],
              [
                "引擎",
                [r.engine, r.loop && `loop=${r.loop}`]
                  .filter(Boolean)
                  .join(" · "),
              ],
              ["配置的模型", r.model],
              ["副本", r.replica],
              ["LangGraph", r.langgraph_version],
              ["第几次尝试", r.attempt],
              ["子对话", r.subconversation_id],
            ]}
          />
          {r.raw && (
            <Json
              label="run 原文（LangGraph）"
              value={r.raw}
            />
          )}
        </div>
      ))}
      {data.pace.length > 0 && (
        <Fields
          rows={data.pace.map((p, i) => [
            i === 0 ? "pace 档位" : "切换为",
            `${p.to}（${clock(p.at)} 起；${p.reason ?? ""}）`,
          ])}
        />
      )}
    </Section>
  );
}

function Usage({
  calls,
  totals,
}: {
  calls: DebugData["llm_calls"];
  totals: DebugData["totals"];
}) {
  if (calls.length === 0 && Object.keys(totals).length === 0) return null;
  return (
    <Section title="耗时与用量">
      <Fields
        rows={[
          ["run 总耗时", milliseconds(totals.run_ms)],
          ["模型耗时", milliseconds(totals.model_ms)],
          ["工具耗时", milliseconds(totals.tool_ms)],
          [
            "token",
            totals.total_tokens !== undefined
              ? `输入 ${count(totals.input_tokens)}（缓存命中 ${count(totals.cache_read_tokens)}）· 输出 ${count(totals.output_tokens)} · 合计 ${count(totals.total_tokens)}`
              : undefined,
          ],
        ]}
      />
      {calls.map((c, i) => (
        <div
          key={c.message_id}
          className={BOX}
        >
          <div className="flex flex-wrap items-center gap-2 text-[13px]">
            <span className="font-medium">模型调用 {i + 1}</span>
            <span className="font-mono text-[12px]">{c.model}</span>
            {c.finish_reason && <Badge>{c.finish_reason}</Badge>}
            <span className="text-ink-tertiary ml-auto font-mono text-[12px]">
              {milliseconds(c.duration_ms)}
            </span>
          </div>
          <div className="text-ink-secondary font-mono text-[12px]">
            {[
              c.step !== undefined && `step ${c.step}`,
              c.input_messages !== undefined && `上下文 ${c.input_messages} 条`,
              c.usage &&
                `输入 ${count(c.usage.input_tokens)} / 输出 ${count(c.usage.output_tokens)} token`,
            ]
              .filter(Boolean)
              .join(" · ")}
          </div>
          <Json
            label="JSON 原文"
            value={c}
          />
        </div>
      ))}
    </Section>
  );
}

function ToolRuns({ tools }: { tools: DebugData["tools"] }) {
  if (tools.length === 0) return null;
  return (
    <Section
      title="工具调用"
      count={tools.length}
    >
      {tools.map((c) => (
        <div
          key={c.tool_call_id}
          data-testid="debug-tool"
          className={BOX}
        >
          <div className="flex flex-wrap items-center gap-2 text-[13px]">
            <span className="font-mono font-medium">{c.name}</span>
            {c.status && (
              <Badge tone={c.status === "success" ? "ok" : "bad"}>
                {c.status}
              </Badge>
            )}
            {c.attempts && <Badge>进入 {c.attempts} 次（审批后重进）</Badge>}
            <span className="text-ink-tertiary ml-auto font-mono text-[12px]">
              {milliseconds(c.duration_ms)}
            </span>
          </div>
          <div className="text-ink-tertiary font-mono text-[11px]">
            {c.tool_call_id}
          </div>
          <Json
            label="入参"
            value={c.args}
          />
          {c.result !== undefined && (
            <Json
              label="结果全文"
              value={c.result}
            />
          )}
          <Json
            label="JSON 原文"
            value={c}
          />
        </div>
      ))}
    </Section>
  );
}

function Errors({ errors }: { errors: DebugData["errors"] }) {
  if (errors.length === 0) return null;
  return (
    <Section
      title="错误"
      count={errors.length}
    >
      {errors.map((e, i) => (
        <div
          key={i}
          className={cn(BOX, "ring-danger/50")}
        >
          <div className="text-danger text-[12px]">
            {[e.source, e.tool, clock(e.at)].filter(Boolean).join(" · ")}
          </div>
          <pre className={RAW_BOX}>{asText(e.error)}</pre>
        </div>
      ))}
    </Section>
  );
}

function Approvals({
  gates,
  approvals,
}: {
  gates: DebugData["gates"];
  approvals: DebugData["approvals"];
}) {
  if (gates.length + approvals.length === 0) return null;
  return (
    <Section
      title="审批与拒绝"
      count={gates.length + approvals.length}
    >
      {gates.map((g, i) => (
        <div
          key={`g${i}`}
          className={BOX}
        >
          <div className="flex flex-wrap items-center gap-2 text-[13px]">
            <span>闸门</span>
            <span className="font-mono">{g.action}</span>
            <Badge
              tone={
                g.verdict === "allow"
                  ? "ok"
                  : g.verdict === "deny"
                    ? "bad"
                    : "warn"
              }
            >
              {g.verdict}
            </Badge>
            <span className="text-ink-secondary font-mono text-[12px]">
              {[g.level && `等级 ${g.level}`, g.reason && `依据 ${g.reason}`]
                .filter(Boolean)
                .join(" · ")}
            </span>
            <span className="text-ink-tertiary ml-auto font-mono text-[12px]">
              {clock(g.at)}
            </span>
          </div>
          <Json
            label="JSON 原文"
            value={g}
          />
        </div>
      ))}
      {approvals.map((a, i) => (
        <div
          key={`a${i}`}
          className={BOX}
        >
          <span className="text-[13px]">
            {a.kind === "interrupt" ? "审批卡弹出" : "主人的决定"}
          </span>
          <Json
            label="JSON 原文"
            value={a}
          />
        </div>
      ))}
    </Section>
  );
}

function Events({ events }: { events: DebugData["events"] }) {
  if (events.length === 0) return null;
  return (
    <Section
      title="事件时间线"
      count={events.length}
    >
      <div className={BOX}>
        {events.map((e) => (
          <Json
            key={e.id}
            label={`${clock(e.at)}  ${e.kind}${e.step !== undefined ? `  ·  第 ${e.step} 步` : ""}`}
            value={e}
          />
        ))}
      </div>
    </Section>
  );
}

function RawData({ data }: { data: DebugData }) {
  return (
    <Section title="原始数据">
      <div className={BOX}>
        <Json
          label="这条消息"
          value={data.message}
        />
        <Json
          label={`这一轮的全部消息（${data.turn_messages.length}）`}
          value={data.turn_messages}
        />
        {data.checkpoints.length > 0 && (
          <Json
            label={`检查点（${data.checkpoints.length}）`}
            value={data.checkpoints}
          />
        )}
      </div>
    </Section>
  );
}
