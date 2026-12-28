import { AIMessage, ToolMessage } from "@langchain/langgraph-sdk";
import { useState } from "react";
import { ChevronDown, ChevronRight, Wrench, CornerDownRight } from "lucide-react";
import { plainToolResult, toolLabel } from "@/lib/plain-words";
import { cn } from "@/lib/utils";

/* 工具调用 / 工具结果：低调的折叠卡片（OMB ActivityRun 的视觉：card 底、0.5px 边、等宽小字）。 */

function isComplexValue(value: any): boolean {
  return Array.isArray(value) || (typeof value === "object" && value !== null);
}

const fmt = (v: unknown) =>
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
      className="bg-card w-full max-w-[44rem] min-w-0 overflow-hidden rounded-xl ring-[0.5px] ring-ink/10"
    >
      <button
        type="button"
        onClick={onToggle}
        disabled={!onToggle}
        className="text-ink-secondary hover:text-ink flex w-full items-center gap-2 px-3 py-2 text-left text-[13px] disabled:cursor-default"
      >
        <span className="shrink-0">{props.icon}</span>
        <span className="min-w-0 flex-1 truncate font-medium">{props.title}</span>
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

const codeBox =
  "bg-code-bg text-ink max-h-72 overflow-auto rounded-lg px-3 py-2 font-mono text-[12px] leading-[18px] whitespace-pre-wrap break-words";

export function ToolCalls({
  toolCalls,
}: {
  toolCalls: AIMessage["tool_calls"];
}) {
  if (!toolCalls || toolCalls.length === 0) return null;
  return (
    <div className="flex w-full flex-col gap-2">
      {toolCalls.map((tc, idx) => (
        <ToolCallCard key={tc.id ?? idx} tc={tc} />
      ))}
    </div>
  );
}

/** 只对后台有意义的参数，收起时不显示 */
const HIDDEN_ARGS = new Set(["env", "session", "sandbox_env", "fork_id", "sub_id", "checkpoint_id", "from_checkpoint", "wake"]);

function ToolCallCard({ tc }: { tc: NonNullable<AIMessage["tool_calls"]>[number] }) {
  const [open, setOpen] = useState(false);
  const args = (tc.args ?? {}) as Record<string, any>;
  const entries = Object.entries(args);
  const hasArgs = entries.length > 0;
  // 收起时只给人看内容；工具原名和完整参数展开后都在
  const brief = entries
    .filter(([k]) => !HIDDEN_ARGS.has(k) && !(k === "task" && args.title))
    .slice(0, 2)
    .map(([, v]) => fmt(v).replace(/\s+/g, " ").slice(0, 60))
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
          <div className="text-ink-tertiary font-mono text-[11px]">{tc.name}</div>
          {entries.map(([key, value]) => (
            <div key={key}>
              <div className="text-ink-tertiary mb-0.5 text-[11px]">{key}</div>
              <div className={codeBox}>{fmt(value)}</div>
            </div>
          ))}
        </div>
      )}
    </Card>
  );
}

export function ToolResult({ message }: { message: ToolMessage }) {
  const [isExpanded, setIsExpanded] = useState(false);

  let parsedContent: any;
  let isJsonContent = false;
  try {
    if (typeof message.content === "string") {
      parsedContent = JSON.parse(message.content);
      isJsonContent = isComplexValue(parsedContent);
    }
  } catch {
    parsedContent = message.content;
  }

  const contentStr = isJsonContent
    ? JSON.stringify(parsedContent, null, 2)
    : typeof message.content === "string"
      ? message.content
      : JSON.stringify(message.content, null, 2);
  const plain = typeof message.content === "string" ? plainToolResult(message.content) : contentStr;
  const reworded = plain !== message.content;
  const brief = reworded ? plain : contentStr;
  const lines = brief.split("\n");
  const shouldTruncate = reworded || lines.length > 4 || brief.length > 400;
  const shown =
    shouldTruncate && !isExpanded
      ? brief.length > 400
        ? brief.slice(0, 400) + "…"
        : lines.slice(0, 4).join("\n") + (lines.length > 4 ? "\n…" : "")
      : contentStr;

  return (
    <Card
      testid="tool-result"
      icon={<CornerDownRight className="size-3.5" />}
      title={`${message.name ? `${toolLabel(message.name)} · ` : ""}${isExpanded ? "原始结果" : "结果"}`}
      open={isExpanded}
      onToggle={shouldTruncate ? () => setIsExpanded((o) => !o) : undefined}
    >
      <div className="px-3 pb-3">
        <div className={cn(codeBox, !isExpanded && "max-h-40")}>{shown}</div>
      </div>
    </Card>
  );
}
