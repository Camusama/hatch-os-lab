import { useEffect, useState } from "react";
import type { CloudEnd } from "@/lib/api/system";
import { placeLabel } from "@/lib/approval-words";

export type ApprovalScope = "once" | "thread" | "always";

/** 卡上除了「做什么」以外的几项，全由后端给（agent/policy/approval_cards.py）；改版前弹的旧卡没有。 */
export type ApprovalTerms = {
  where?: "sandbox" | CloudEnd | null;
  /** 命令最多跑几秒；不是跑命令的没有 */
  timeout_s?: number | null;
  origin?: { kind: "conversation" | "task"; title?: string };
  requested_at?: string;
  expires_at?: string;
  options?: { scope: ApprovalScope; label: string }[];
};

const clock = (iso: string) =>
  new Date(iso).toLocaleString("zh-CN", {
    month: "numeric",
    day: "numeric",
    hour: "2-digit",
    minute: "2-digit",
  });

function timeLeft(ms: number) {
  const minutes = Math.ceil(ms / 60000);
  if (minutes <= 60) return `还剩 ${minutes} 分钟`;
  const hours = Math.floor(minutes / 60);
  return hours < 48 ? `还剩 ${hours} 小时` : `还剩 ${Math.floor(hours / 24)} 天`;
}

/** 倒计时只是给人看的；过没过期由后端在放行前判。 */
export function useExpiry(terms: ApprovalTerms) {
  const [now, setNow] = useState(() => Date.now());
  useEffect(() => {
    const timer = setInterval(() => setNow(Date.now()), 10000);
    return () => clearInterval(timer);
  }, []);
  const left = terms.expires_at
    ? new Date(terms.expires_at).getTime() - now
    : null;
  return { left, expired: left !== null && left <= 0 };
}

export function termRows(
  terms: ApprovalTerms,
  left: number | null,
): [string, string][] {
  const { origin } = terms;
  const rows: [string, string | undefined][] = [
    ["在哪跑", terms.where === undefined ? undefined : placeLabel(terms.where)],
    ["最长跑", terms.timeout_s ? `${terms.timeout_s} 秒` : undefined],
    [
      "谁发起",
      origin &&
        (origin.kind === "task" ? "任务" : "对话") +
          (origin.title ? `「${origin.title}」` : ""),
    ],
    ["提出时间", terms.requested_at && clock(terms.requested_at)],
    [
      "失效时间",
      terms.expires_at &&
        `${clock(terms.expires_at)}（${left! > 0 ? timeLeft(left!) : "已过期"}）`,
    ],
  ];
  return rows.filter((row): row is [string, string] => !!row[1]);
}

const SCOPE_HINT: Record<ApprovalScope, string> = {
  once: "下次再做同样的事，还会问你",
  thread: "这条对话和它派出的任务里，同样的内容不再问",
  always: "所有对话里同样的内容都不再问，可以在设置的「权限」里撤销",
};

/** 批到什么范围。默认只这一次；能选哪几种由后端定，只有一种时只写明、不用选。 */
export function ScopePicker({
  name,
  terms,
  value,
  onChange,
  disabled,
}: {
  /** 一页上可能同时有几张卡，单选框要分得开 */
  name: string;
  terms: ApprovalTerms;
  value: ApprovalScope;
  onChange: (scope: ApprovalScope) => void;
  disabled: boolean;
}) {
  const options = terms.options ?? [];
  if (options.length < 2)
    return (
      <div className="text-muted-foreground py-1">批准只管这一次。</div>
    );
  return (
    <fieldset
      disabled={disabled}
      className="py-1"
      data-testid="approval-scope"
    >
      <legend className="text-muted-foreground mb-1">批准到什么范围</legend>
      <div className="flex flex-wrap gap-x-4 gap-y-1">
        {options.map(({ scope, label }) => (
          <label
            key={scope}
            className="flex min-h-7 cursor-pointer items-center gap-1.5"
          >
            <input
              type="radio"
              name={`scope-${name}`}
              checked={value === scope}
              onChange={() => onChange(scope)}
              className="accent-brand"
            />
            {label}
          </label>
        ))}
      </div>
      <div className="text-muted-foreground mt-0.5 text-xs">
        {SCOPE_HINT[value]}
      </div>
    </fieldset>
  );
}

/** 面板里的窄版：每项一行 */
export function TermLines({ rows }: { rows: [string, string][] }) {
  return rows.map(([label, text]) => (
    <div
      key={label}
      className="flex gap-2"
    >
      <span className="text-ink-tertiary shrink-0">{label}</span>
      <span className="break-all">{text}</span>
    </div>
  ));
}

export const EXPIRED_HINT =
  "这张卡已经过期，不能再批准。点「拒绝」关掉它，需要的话让助手重新来一次。";
