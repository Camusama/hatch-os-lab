import { useState } from "react";
import { Button } from "@/components/ui/button";
import { approvalContent, approvalReason } from "@/lib/approval-words";
import { toolLabel } from "@/lib/plain-words";
import { RUN_OPTIONS } from "@/lib/run-options";
import { useStreamContext } from "@/providers/stream";
import {
  type ApprovalScope,
  EXPIRED_HINT,
  ScopePicker,
  termRows,
  useExpiry,
} from "../approval-terms";

/**
 * 审批卡：后端 interrupt({type:"approval_request", ...}) 的专用视图。
 * 显示动作、内容（命令/消息原文）、内容哈希、原因，以及批准 / 拒绝两个按钮；
 * 按钮用 command.resume 把 {卡的编号: {decision: "approve"|"reject", hash, scope}} 回给后端，
 * 同一张卡后端只认第一次决定，再来的回 409 already_decided（见 agent/policy/card_decisions.py）；
 * scope 是批到什么范围，能选哪几种、什么时候过期由后端写在卡里、放行前再核对；
 * hash 对不上眼前要跑的那一条就不算批准；后端只认 approve，其余一律当拒绝（见 agent/policy/gate.py 的 exec_gate）。
 */
export function isApprovalRequest(v: any): v is Record<string, any> {
  return !!v && !Array.isArray(v) && v.type === "approval_request";
}

export function ApprovalRequestCard({
  cardId,
  value,
}: {
  cardId: string;
  value: Record<string, any>;
}) {
  const stream = useStreamContext();
  const [busy, setBusy] = useState(false);
  const [scope, setScope] = useState<ApprovalScope>("once");
  const { left, expired } = useExpiry(value);
  const decide = (decision: "approve" | "reject") => {
    setBusy(true);
    stream.submit(undefined, {
      command: { resume: { [cardId]: { decision, hash: value.hash, scope } } },
      ...RUN_OPTIONS,
    });
  };
  const rows: [string, string][] = [
    ["动作", value.peer ? `请同伴助手 ${value.peer} 发消息` : toolLabel(value.action)],
    ["内容", approvalContent(value.action, value.content)],
    ...(value.to ? ([["收件人", value.to === "user" ? "你" : String(value.to)]] as [string, string][]) : []),
    ["原因", approvalReason(value.reason)],
    ...termRows(value, left),
    ["核对码", String(value.hash ?? "")],
  ];
  return (
    <div
      data-testid="approval-card"
      className="overflow-hidden rounded-lg border border-border"
    >
      <div className="border-b border-border bg-muted px-4 py-2 font-medium">
        需要你批准
      </div>
      <div className="bg-muted/50 p-3 text-sm">
        {rows.map(([k, v]) => (
          <div key={k} className="flex gap-3 border-b border-border/50 py-1.5 last:border-0">
            <span className="text-muted-foreground w-16 shrink-0">{k}</span>
            <span className="font-mono break-all">{v}</span>
          </div>
        ))}
        {expired ? (
          <div className="text-danger mt-2">{EXPIRED_HINT}</div>
        ) : (
          <ScopePicker
            name={cardId}
            terms={value}
            value={scope}
            onChange={setScope}
            disabled={busy}
          />
        )}
        <div className="mt-3 flex gap-2">
          <Button size="sm" disabled={busy || expired} onClick={() => decide("approve")}>
            批准
          </Button>
          <Button size="sm" variant="outline" disabled={busy} onClick={() => decide("reject")}>
            拒绝
          </Button>
        </div>
      </div>
    </div>
  );
}
