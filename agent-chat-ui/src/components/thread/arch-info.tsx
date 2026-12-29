"use client";

import { type ReactNode, useCallback, useEffect, useRef, useState } from "react";
import { InfoIcon } from "lucide-react";
import { cn } from "@/lib/utils";

type Fact = { label: string; value: string };
type Info = {
  error?: string;
  containers?: { name: string; image: string; running: boolean; role: string }[];
  how?: string[];
  ports?: Fact[];
  paths?: Fact[];
};

const REFRESH_MS = 5000;
const LEAVE_MS = 200; // 鼠标从图标挪进浮层的余地

/**
 * 行尾的 info 图标 + 浮层。鼠标悬停显示；手指或键盘点一下开、再点图标或别处关。
 * 内容全部来自后端 /hub/arch/info 现查的容器，只在开着时查；查不到就说查不到。
 * 浮层相对外层的 relative 容器定位，占满面板宽度，抽屉和常驻栏里都放得下。
 */
export function ArchInfo({ id, name }: { id: "vm" | "fs"; name: string }) {
  const [open, setOpen] = useState(false);
  const [info, setInfo] = useState<Info | null>(null);
  const root = useRef<HTMLSpanElement>(null);
  const leave = useRef<ReturnType<typeof setTimeout>>(undefined);
  const byMouse = useRef(false);

  const enter = useCallback((e: React.PointerEvent) => {
    if (e.pointerType !== "mouse") return;
    clearTimeout(leave.current);
    byMouse.current = true;
    setOpen(true);
  }, []);
  const out = useCallback((e: React.PointerEvent) => {
    if (e.pointerType !== "mouse") return;
    leave.current = setTimeout(() => setOpen(false), LEAVE_MS);
  }, []);
  useEffect(() => () => clearTimeout(leave.current), []);

  useEffect(() => {
    if (!open) return;
    let off = false;
    let timer: ReturnType<typeof setTimeout>;
    const loop = async () => {
      let next: Info;
      try {
        const r = await fetch("/api/hub/arch/info", { cache: "no-store", signal: AbortSignal.timeout(20000) });
        if (!r.ok) throw new Error(String(r.status));
        next = (await r.json())[id];
      } catch {
        next = { error: "暂时查不到容器信息" };
      }
      if (off) return;
      setInfo(next);
      timer = setTimeout(loop, REFRESH_MS);
    };
    void loop();
    const down = (e: PointerEvent) => {
      if (!root.current?.contains(e.target as Node)) setOpen(false);
    };
    // 捕获阶段先处理并标记，抽屉看到处理过的 Esc 就不会一起关
    const key = (e: KeyboardEvent) => {
      if (e.key !== "Escape") return;
      e.preventDefault();
      setOpen(false);
    };
    document.addEventListener("pointerdown", down);
    document.addEventListener("keydown", key, true);
    return () => {
      off = true;
      clearTimeout(timer);
      setInfo(null); // 下次打开重新查，不先亮旧值
      document.removeEventListener("pointerdown", down);
      document.removeEventListener("keydown", key, true);
    };
  }, [open, id]);

  return (
    <span ref={root} onPointerEnter={enter} onPointerLeave={out} className="inline-flex">
      <button
        type="button"
        data-testid={`arch-${id}-info`}
        aria-label={`${name}是什么`}
        aria-expanded={open}
        onPointerDown={(e) => (byMouse.current = e.pointerType === "mouse")}
        onClick={(e) => {
          // 鼠标悬停时已经开着，点击不该把它关掉；键盘触发的点击 detail 为 0
          if (byMouse.current && e.detail > 0) setOpen(true);
          else setOpen((v) => !v);
        }}
        className={cn(
          "text-ink-tertiary hover:text-ink relative flex size-5 items-center justify-center rounded-full",
          "before:absolute before:-inset-2 before:content-['']", // 手指点得到的范围比图标大
          open && "text-ink",
        )}
      >
        <InfoIcon className="size-3.5" />
      </button>
      {open && (
        <div
          role="dialog"
          aria-label={`${name}的构成`}
          data-testid={`arch-${id}-info-card`}
          className="bg-popover border-edge shadow-float absolute inset-x-0 top-6 z-30 max-h-[80vh] cursor-default overflow-y-auto overscroll-contain rounded-xl border-[0.5px] p-3 text-[12px] leading-[17px]"
        >
          {!info ? (
            <div className="text-ink-tertiary">正在查容器…</div>
          ) : info.error ? (
            <div className="text-danger">{info.error}</div>
          ) : (
            <div className="space-y-2.5">
              <Part title="由哪些容器组成">
                {info.containers?.map((c) => (
                  <li key={c.name}>
                    <div className="flex items-center gap-1.5">
                      <span className="font-mono font-medium">{c.name}</span>
                      <span className={cn("size-1.5 shrink-0 rounded-full", c.running ? "bg-success" : "bg-ink-tertiary/50")} />
                      <span className="text-ink-tertiary text-[11px]">{c.running ? "开着" : "停着"}</span>
                    </div>
                    <div className="text-ink-tertiary text-[11px] leading-4">
                      <span className="text-ink-secondary font-mono break-all">{c.image}</span> · {c.role}
                    </div>
                  </li>
                ))}
              </Part>
              <Part title="怎么提供服务">{info.how?.map((t) => <li key={t}>{t}</li>)}</Part>
              <Part title="端口">{info.ports?.map(fact)}</Part>
              <Part title="路径">{info.paths?.map(fact)}</Part>
            </div>
          )}
        </div>
      )}
    </span>
  );
}

const fact = (f: Fact) => (
  <li key={f.label + f.value}>
    <span className="text-ink-tertiary">{f.label}：</span>
    <span className="font-mono text-[11px] break-all">{f.value}</span>
  </li>
);

function Part({ title, children }: { title: string; children: ReactNode }) {
  return (
    <section>
      <h3 className="text-ink-tertiary mb-0.5 text-[11px]">{title}</h3>
      <ul className="space-y-0.5">{children}</ul>
    </section>
  );
}
