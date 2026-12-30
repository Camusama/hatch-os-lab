import { useState } from "react";
import { decideTask } from "@/lib/api/hub";
import { approvalContent, approvalReason, toolLabel } from "@/lib/plain-words";
import {
  type ApprovalScope,
  type ApprovalTerms,
  EXPIRED_HINT,
  ScopePicker,
  termRows,
  useExpiry,
} from "../approval-terms";

export type TaskApprovalRequest = {
  interrupt_id: string;
  value: Record<string, unknown> | null;
};

/** 子对话停在审批卡上时，在面板里直接批：批完它从原处继续。 */
export function TaskApproval({
  taskId,
  approval,
  onDone,
}: {
  taskId: string;
  approval: TaskApprovalRequest;
  onDone: () => void;
}) {
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const [scope, setScope] = useState<ApprovalScope>("once");
  const terms = (approval.value ?? {}) as ApprovalTerms;
  const { left, expired } = useExpiry(terms);
  const decide = async (decision: "approve" | "reject") => {
    setBusy(true);
    setError("");
    try {
      await decideTask(taskId, approval.interrupt_id, decision, scope);
    } catch (e) {
      setError(String((e as Error).message));
      setBusy(false);
    }
    onDone();
  };
  const request = approval.value ?? {};
  return (
    <div
      data-testid={`task-approval-${taskId}`}
      className="bg-warning/10 mt-2 space-y-1.5 rounded-lg p-2.5 text-xs"
    >
      <div className="font-medium">
        需要你批准：{toolLabel(request.action as string)}
      </div>
      <pre className="max-h-40 overflow-y-auto font-mono break-all whitespace-pre-wrap">
        {approvalContent(request.action, request.content)}
      </pre>
      {!!request.reason && (
        <div className="text-ink-tertiary">
          {approvalReason(request.reason)}
        </div>
      )}
      {termRows(terms, left).map(([label, text]) => (
        <div
          key={label}
          className="flex gap-2"
        >
          <span className="text-ink-tertiary shrink-0">{label}</span>
          <span className="break-all">{text}</span>
        </div>
      ))}
      {expired ? (
        <div className="text-danger">{EXPIRED_HINT}</div>
      ) : (
        <ScopePicker
          name={approval.interrupt_id}
          terms={terms}
          value={scope}
          onChange={setScope}
          disabled={busy}
        />
      )}
      {error && <div className="text-danger">{error}</div>}
      <div className="flex gap-2 pt-0.5">
        <button
          disabled={busy || expired}
          onClick={() => void decide("approve")}
          className="bg-ink text-app rounded-md px-2.5 py-1 disabled:opacity-40"
        >
          批准
        </button>
        <button
          disabled={busy}
          onClick={() => void decide("reject")}
          className="ring-ink/20 rounded-md px-2.5 py-1 ring-[0.5px] disabled:opacity-40"
        >
          拒绝
        </button>
      </div>
    </div>
  );
}
