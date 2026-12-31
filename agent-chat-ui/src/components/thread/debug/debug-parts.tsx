import { useState } from "react";
import { ChevronRight } from "lucide-react";
import { cn } from "@/lib/utils";
import { codeBox } from "@/components/thread/markdown/code-box";

export const milliseconds = (n?: number) =>
  n === undefined
    ? undefined
    : n < 1000
      ? `${n} ms`
      : `${(n / 1000).toFixed(2)} s`;
export const count = (n?: number) => n?.toLocaleString("en-US");
export const clock = (iso?: string) => {
  if (!iso) return undefined;
  const d = new Date(iso);
  return `${d.toLocaleString("zh-CN", { hour12: false })}.${String(d.getMilliseconds()).padStart(3, "0")}`;
};
export const asText = (v: unknown) =>
  typeof v === "string" ? v : JSON.stringify(v, null, 2);

export const RAW_BOX = codeBox("max-h-96");

/** 点开才显示的原文 */
export function Json({ label, value }: { label: string; value: unknown }) {
  const [open, setOpen] = useState(false);
  return (
    <div>
      <button
        type="button"
        aria-expanded={open}
        onClick={() => setOpen((o) => !o)}
        className="text-ink-secondary hover:text-ink flex items-center gap-1 py-1 text-[12px]"
      >
        <ChevronRight
          className={cn("size-3.5 transition-transform", open && "rotate-90")}
        />
        {label}
      </button>
      {open && <pre className={RAW_BOX}>{asText(value)}</pre>}
    </div>
  );
}

export function Section({
  title,
  count,
  children,
}: {
  title: string;
  count?: number;
  children: React.ReactNode;
}) {
  return (
    <section
      data-testid="debug-section"
      className="flex flex-col gap-2"
    >
      <h3 className="text-ink text-[13px] font-semibold">
        {title}
        {count !== undefined && (
          <span className="text-ink-tertiary ml-1.5 font-normal">{count}</span>
        )}
      </h3>
      {children}
    </section>
  );
}

export function Fields({ rows }: { rows: [string, React.ReactNode][] }) {
  const shown = rows.filter(
    ([, v]) => v !== undefined && v !== null && v !== "",
  );
  return (
    <dl className="grid grid-cols-[7.5rem_minmax(0,1fr)] gap-x-3 gap-y-1 text-[13px]">
      {shown.map(([k, v]) => (
        <div
          key={k}
          className="contents"
        >
          <dt className="text-ink-tertiary">{k}</dt>
          <dd className="text-ink font-mono text-[12px] leading-5 break-words">
            {v}
          </dd>
        </div>
      ))}
    </dl>
  );
}

export const BOX =
  "bg-card ring-ink/10 flex flex-col gap-1 rounded-xl px-3 py-2.5 ring-[0.5px]";

export function Badge({
  tone,
  children,
}: {
  tone?: "ok" | "bad" | "warn";
  children: React.ReactNode;
}) {
  return (
    <span
      className={cn(
        "bg-control text-ink-secondary rounded-full px-2 py-0.5 text-[11px]",
        tone === "ok" && "bg-success/15 text-success",
        tone === "bad" && "bg-danger/15 text-danger",
        tone === "warn" && "bg-warning/15 text-warning",
      )}
    >
      {children}
    </span>
  );
}
