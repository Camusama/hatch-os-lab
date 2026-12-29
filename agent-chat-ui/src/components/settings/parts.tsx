"use client";

import React, { useState } from "react";
import { loadLogs } from "@/lib/api/system";

/** 一行「名称 — 值」 */
export function Row({
  label,
  value,
}: {
  label: string;
  value: React.ReactNode;
}) {
  return (
    <div className="flex items-start justify-between gap-4 py-1.5 text-sm">
      <span className="text-muted-foreground shrink-0">{label}</span>
      <span className="text-right break-all">{value}</span>
    </div>
  );
}

export function Card({
  title,
  children,
}: {
  title?: string;
  children: React.ReactNode;
}) {
  return (
    <div className="bg-muted/40 mb-4 rounded-xl p-4">
      {title && <div className="mb-2 font-medium">{title}</div>}
      {children}
    </div>
  );
}

export function Badge({ ok, text }: { ok: boolean; text: string }) {
  return (
    <span
      className={`inline-block rounded-full px-2 py-0.5 text-xs ${ok ? "bg-success/15 text-success" : "bg-danger/15 text-danger"}`}
    >
      {text}
    </span>
  );
}

export const OnlineBadge = ({ ok }: { ok: boolean }) => (
  <Badge
    ok={ok}
    text={ok ? "在线" : "离线"}
  />
);

export function LogViewer({ source }: { source: string }) {
  const [open, setOpen] = useState(false);
  const [lines, setLines] = useState<string[] | null>(null);
  const [error, setError] = useState<string | null>(null);
  const load = async () => {
    setError(null);
    try {
      const log = await loadLogs(source);
      if (log.error) setError(log.error);
      else setLines(log.lines ?? []);
    } catch (e) {
      setError(String(e));
    }
  };
  return (
    <div className="mt-2 text-left">
      <button
        className="text-primary text-xs underline"
        onClick={() => {
          setOpen(!open);
          if (!open && lines === null) load();
        }}
      >
        {open ? "收起日志" : "查看日志"}
      </button>
      {open && (
        <div className="mt-1">
          <button
            className="text-primary mb-1 text-xs underline"
            onClick={load}
          >
            刷新
          </button>
          {error && <p className="text-destructive text-xs">{error}</p>}
          {lines === null && !error && (
            <p className="text-muted-foreground text-xs">读取中…</p>
          )}
          {lines && (
            <pre className="bg-muted/50 max-h-64 overflow-auto rounded p-2 text-[11px] leading-relaxed whitespace-pre-wrap">
              {lines.join("\n")}
            </pre>
          )}
        </div>
      )}
    </div>
  );
}
