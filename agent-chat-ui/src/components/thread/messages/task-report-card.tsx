import type { Message } from "@langchain/langgraph-sdk";
import { plainResult, plainTaskText } from "@/lib/plain-words";
import { cn } from "@/lib/utils";
import { DebugButton } from "../debug/debug-button";
import { MarkdownText } from "@/components/thread/markdown/markdown-text";

/** 后端写回来的任务结果卡，字段见 agent/subagents/runner.py 的 _post_report */
type TaskReport = {
  sub_id: string;
  agent: string;
  task: string;
  status: "done" | "failed" | "cancelled";
  summary: string;
};

const STATUS_LABEL: Record<TaskReport["status"], string> = {
  done: "已完成",
  cancelled: "已叫停",
  failed: "失败",
};

/** 这条消息是任务结果卡就取出内容，不是就返回 undefined */
export const taskReportOf = (message?: Message): TaskReport | undefined =>
  (message as any)?.additional_kwargs?.subconversation_report;

/** 后端打的分层标记（docs/dispatch-mode.md）：commentary = 过程话；task_report = 任务回报；没有 = 正式答复 */
export const messageKind = (message?: Message): string | undefined =>
  (message as any)?.additional_kwargs?.message_kind;

export function TaskReportCard({
  report,
  messageId,
}: {
  report: TaskReport;
  messageId?: string;
}) {
  const ok = report.status === "done";
  return (
    <div
      data-testid={`sub-report-${report.sub_id}`}
      data-status={report.status}
      className={cn(
        "ring-ink/10 text-ink-secondary mr-auto w-full max-w-[40rem] rounded-xl px-3 py-2.5 text-[13px] ring-[0.5px]",
        !ok && "ring-danger/50",
      )}
    >
      <div className="text-muted-foreground mb-1 flex items-center gap-2 text-xs">
        <span
          className={cn(
            "rounded-full px-2 py-0.5 font-medium",
            ok ? "bg-success/15 text-success" : "bg-danger/15 text-danger",
          )}
        >
          任务{STATUS_LABEL[report.status] ?? "失败"}
        </span>
        <span title="任务自己送回来的结果，不是主对话的答复">任务回报</span>
        {report.agent !== "默认" && <span>{report.agent}</span>}
        <span className="ml-auto" />
        <DebugButton messageId={messageId} />
      </div>
      <div className="mb-1 font-medium break-words">
        {plainTaskText(report.task)}
      </div>
      <div className="text-muted-foreground mb-0.5 text-xs">
        {ok ? "结果" : "原因"}
      </div>
      <div className="break-words whitespace-pre-wrap">
        <MarkdownText>{plainResult(report.summary)}</MarkdownText>
      </div>
    </div>
  );
}
