import { AIMessage, ToolMessage } from "@langchain/langgraph-sdk";
import { useState } from "react";
import {
  ChevronDown,
  ChevronRight,
  Wrench,
  CornerDownRight,
} from "lucide-react";
import { plainToolResult, toolLabel } from "@/lib/plain-words";
import { isComplexValue } from "@/lib/is-complex-value";
import { cn } from "@/lib/utils";
import { codeBox } from "@/components/thread/markdown/code-box";
import { LiveOutput } from "./live-output";

/* 工具调用 / 工具结果：低调的折叠卡片（OMB ActivityRun 的视觉：card 底、0.5px 边、等宽小字）。 */

const asText = (v: unknown) =>
  isComplexValue(v) ? JSON.stringify(v, null, 2) : String(v);

function Card(props: {
  icon: React.ReactNode;
  title: React.ReactNode;
  meta?: React.ReactNode;
  open: boolean;
  onToggle?: () => void;
  children?: React.ReactNode;
  testid?: string;
}) {
  const { onToggle } = props;
  return (
    <div
      data-testid={props.testid}
      className="bg-card ring-ink/10 w-full max-w-[44rem] min-w-0 overflow-hidden rounded-xl ring-[0.5px]"
    >
      <button
        type="button"
        onClick={onToggle}
        disabled={!onToggle}
        className="text-ink-secondary hover:text-ink flex w-full items-center gap-2 px-3 py-2 text-left text-[13px] disabled:cursor-default"
      >
        <span className="shrink-0">{props.icon}</span>
        <span className="min-w-0 flex-1 truncate font-medium">
          {props.title}
        </span>
        {props.meta && (
          <span className="text-ink-tertiary max-w-[40%] shrink-0 truncate font-mono text-[11px]">
            {props.meta}
          </span>
        )}
        {onToggle &&
          (props.open ? (
            <ChevronDown className="size-4 shrink-0" />
          ) : (
            <ChevronRight className="size-4 shrink-0" />
          ))}
      </button>
      {props.children}
    </div>
  );
}

const CODE_BOX = codeBox("max-h-72");

export function ToolCalls({
  toolCalls,
}: {
  toolCalls: AIMessage["tool_calls"];
}) {
  if (!toolCalls || toolCalls.length === 0) return null;
  return (
    <div className="flex w-full flex-col gap-2">
      {toolCalls.map((tc, idx) => (
        <ToolCallCard
          key={tc.id ?? idx}
          tc={tc}
        />
      ))}
    </div>
  );
}

/** 只对后台有意义的参数，收起时不显示 */
const HIDDEN_ARGS = new Set([
  "env",
  "session",
  "sandbox_env",
  "fork_id",
  "sub_id",
  "checkpoint_id",
  "from_checkpoint",
  "wake",
  "reply",
  "target",
]);

function ToolCallCard({
  tc,
}: {
  tc: NonNullable<AIMessage["tool_calls"]>[number];
}) {
  const [open, setOpen] = useState(false);
  const args = (tc.args ?? {}) as Record<string, any>;
  const entries = Object.entries(args);
  const hasArgs = entries.length > 0;
  // 收起时只给人看内容；工具原名和完整参数展开后都在
  const brief = entries
    .filter(([k]) => !HIDDEN_ARGS.has(k) && !(k === "task" && args.title))
    .slice(0, 2)
    .map(([, v]) => asText(v).replace(/\s+/g, " ").slice(0, 60))
    .join(" · ");
  return (
    <Card
      testid="tool-call"
      icon={<Wrench className="size-3.5" />}
      title={toolLabel(tc.name)}
      meta={!open ? brief : undefined}
      open={open}
      onToggle={hasArgs ? () => setOpen((o) => !o) : undefined}
    >
      {open && hasArgs && (
        <div className="space-y-1.5 px-3 pb-3">
          <div className="text-ink-tertiary font-mono text-[11px]">
            {tc.name}
          </div>
          {entries.map(([key, value]) => (
            <div key={key}>
              <div className="text-ink-tertiary mb-0.5 text-[11px]">{key}</div>
              <div className={CODE_BOX}>{asText(value)}</div>
            </div>
          ))}
        </div>
      )}
      {tc.id && <LiveOutput callId={tc.id} />}
    </Card>
  );
}

/** 后端 agent/compute/recovery.py 接在结果后面的那段说明 → 给人看的一句；没断过是空串 */
function cutNotice(text: string): string {
  const cut = /\[机器(中途断了|换过一台)：/.exec(text);
  if (!cut) return "";
  const kept = /已经存好、现在还在的文件有 (\d+) 个/.exec(text)?.[1];
  const what =
    cut[1] === "中途断了" ? "机器中途断了" : "机器断过，已换新的一台";
  return `${what}。${kept ? `已经存好的 ${kept} 个文件还在，` : ""}从断的地方接着做`;
}

const COLLAPSED_LINES = 4;
const COLLAPSED_CHARS = 400;

/** 工具返回的原文。JSON 重新排版，别的原样。 */
function rawText(content: ToolMessage["content"]): string {
  if (typeof content !== "string") return JSON.stringify(content, null, 2);
  try {
    const parsed = JSON.parse(content);
    if (isComplexValue(parsed)) return JSON.stringify(parsed, null, 2);
  } catch {
    // 不是 JSON，就是普通文字
  }
  return content;
}

function firstFewLines(text: string): string {
  if (text.length > COLLAPSED_CHARS)
    return text.slice(0, COLLAPSED_CHARS) + "…";
  const lines = text.split("\n");
  return (
    lines.slice(0, COLLAPSED_LINES).join("\n") +
    (lines.length > COLLAPSED_LINES ? "\n…" : "")
  );
}

/** 收起时给人看的说法，展开是原文；短的、又没有换过说法的，直接全放出来。 */
export function ToolResult({ message }: { message: ToolMessage }) {
  const [isExpanded, setIsExpanded] = useState(false);
  const raw = rawText(message.content);
  const plain =
    typeof message.content === "string"
      ? plainToolResult(message.content)
      : raw;
  const reworded = plain !== message.content;
  const brief = reworded ? plain : raw;
  const collapsible =
    reworded ||
    brief.split("\n").length > COLLAPSED_LINES ||
    brief.length > COLLAPSED_CHARS;
  const cut = cutNotice(raw);
  const toolName = message.name ? `${toolLabel(message.name)} · ` : "";

  return (
    <Card
      testid="tool-result"
      icon={<CornerDownRight className="size-3.5" />}
      title={`${toolName}${isExpanded ? "原始结果" : "结果"}`}
      open={isExpanded}
      onToggle={collapsible ? () => setIsExpanded((o) => !o) : undefined}
    >
      <div className="px-3 pb-3">
        {cut && (
          <div
            data-testid="tool-cut"
            className="bg-success/10 border-success mb-2 rounded-md border-l-2 px-2 py-1.5 text-[12px] leading-5"
          >
            {cut}
          </div>
        )}
        <div className={cn(CODE_BOX, !isExpanded && "max-h-40")}>
          {collapsible && !isExpanded ? firstFewLines(brief) : raw}
        </div>
      </div>
    </Card>
  );
}
