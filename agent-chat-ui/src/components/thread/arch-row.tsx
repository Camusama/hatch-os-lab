import type { CloudEnd } from "@/lib/api/system";
import { cn } from "@/lib/utils";
import { ArchInfo, type InfoId } from "./arch-info";
import { timeAgo } from "./arch-words";
import type { RecentActions } from "./compute-switch";

/** 一层一行：名字、说明图标、状态灯、状态；右边可以放按钮 */
export function Row({ id, info, name, state, dot, label, hint, children }: {
  id: "machine" | "vm" | "fs" | "work" | CloudEnd;
  /** 有说明弹窗的才给 */
  info?: InfoId;
  name: string;
  state: string;
  dot: string;
  label: string;
  hint: string;
  children?: React.ReactNode;
}) {
  return (
    <div data-testid={`arch-${id}`} data-state={state} className="flex items-center gap-2">
      <div className="min-w-0 flex-1">
        <div className="flex items-center gap-1.5 text-[13px] leading-5">
          <span className="font-medium">{name}</span>
          {info && <ArchInfo id={info} name={name} />}
          <span className={cn("size-2 shrink-0 rounded-full", dot)} />
          <span aria-live="polite">{label}</span>
        </div>
        {hint && <div className="text-ink-tertiary text-[11px] leading-4">{hint}</div>}
      </div>
      {children}
    </div>
  );
}

/** 行尾的小按钮 */
export function RowButton({ id, title, disabled, onClick, children }: {
  id: string;
  title?: string;
  disabled: boolean;
  onClick: () => void;
  children: React.ReactNode;
}) {
  return (
    <button
      type="button"
      data-testid={id}
      title={title}
      disabled={disabled}
      onClick={onClick}
      className="ring-ink/20 hover:bg-ink/[0.05] shrink-0 rounded-md px-2.5 py-1 text-xs ring-[0.5px] disabled:opacity-40"
    >
      {children}
    </button>
  );
}

/** 一处一个框：跑命令的机器一个，固定存储一个 */
export function PlaceBox({ id, title, note, children }: { id: string; title: string; note: string; children: React.ReactNode }) {
  return (
    <div data-testid={`arch-box-${id}`} role="group" aria-label={title} className="border-ink/20 space-y-2.5 rounded-md border px-2.5 pt-2 pb-2.5">
      <div className="text-ink-tertiary text-[11px] leading-4">
        <span className="text-ink-secondary font-medium">{title}</span> · {note}
      </div>
      {children}
    </div>
  );
}

const ACTION_LABEL: Record<string, string> = { exec: "运行", skill: "技能", read: "读了", list: "看了目录", write: "写了", delete: "删了" };

/** 最近 3 条真实动作，新的在上；后端执行成功才记，随状态一起刷新。太长的截断，完整命令在任务卡里。 */
export function RecentList({ id, title, items, empty }: { id: string; title?: string; items?: RecentActions; empty: string }) {
  if (!items?.length)
    return (
      <div data-testid={`arch-${id}-recent`} className="text-ink-tertiary -mt-1.5 text-[11px] leading-4">
        {title && `${title}：`}
        {items ? empty : "最近的动作暂时读不到"}
      </div>
    );
  return (
    <div data-testid={`arch-${id}-recent`} className="-mt-1 space-y-0.5">
      {title && <div className="text-ink-tertiary text-[11px] leading-4">{title}</div>}
      <ul className="border-edge space-y-0.5 border-l-[0.5px] pl-2.5 text-[11px] leading-4">
        {items.map((e) => (
          <li key={e.id} className="flex items-baseline gap-1.5">
            <span className="text-ink-tertiary shrink-0">{ACTION_LABEL[e.op] ?? e.op}</span>
            <span className="text-ink-secondary min-w-0 flex-1 truncate font-mono">{e.detail}</span>
            <span className="text-ink-tertiary shrink-0">{timeAgo(e.at)}</span>
          </li>
        ))}
      </ul>
    </div>
  );
}
