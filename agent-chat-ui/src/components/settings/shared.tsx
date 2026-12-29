"use client";

import React, { useEffect, useState } from "react";
import { loadLogs } from "@/lib/api/system";

export function Row({ k, v }: { k: string; v: React.ReactNode }) {
  return (
    <div className="flex items-start justify-between gap-4 py-1.5 text-sm">
      <span className="text-muted-foreground shrink-0">{k}</span>
      <span className="text-right break-all">{v}</span>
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

export function usePref(key: string, initial: string) {
  const [v, setV] = useState(initial);
  useEffect(() => {
    const s = localStorage.getItem(key);
    if (s) setV(s);
  }, [key]);
  const set = (x: string) => {
    setV(x);
    localStorage.setItem(key, x);
  };
  return [v, set] as const;
}

export function LogViewer({
  source,
  label = "查看日志",
}: {
  source: string;
  label?: string;
}) {
  const [open, setOpen] = useState(false);
  const [lines, setLines] = useState<string[] | null>(null);
  const [err, setErr] = useState<string | null>(null);
  const load = async () => {
    setErr(null);
    try {
      const d = await loadLogs(source);
      if (d.error) setErr(d.error);
      else setLines(d.lines ?? []);
    } catch (e) {
      setErr(String(e));
    }
  };
  return (
    <div className="mt-2 text-left">
      <button
        className="text-primary text-xs underline"
        onClick={() => {
          const n = !open;
          setOpen(n);
          if (n && lines === null) load();
        }}
      >
        {open ? "收起日志" : label}
      </button>
      {open && (
        <div className="mt-1">
          <button
            className="text-primary mb-1 text-xs underline"
            onClick={load}
          >
            刷新
          </button>
          {err && <p className="text-destructive text-xs">{err}</p>}
          {lines === null && !err && (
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
