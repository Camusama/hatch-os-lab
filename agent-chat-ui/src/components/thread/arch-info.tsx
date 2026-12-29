"use client";

import { type ReactNode, useEffect, useState } from "react";
import * as Dialog from "@radix-ui/react-dialog";
import { InfoIcon, XIcon } from "lucide-react";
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

/**
 * 行尾的 info 图标，点开是弹窗；悬停只有一句「这是什么」。
 * 内容全部来自后端 /hub/arch/info 现查的容器，只在开着时查；查不到就说查不到。
 * 高度固定，内容查回来时叉号不会跳位。
 * 叉、点弹窗外、Esc 都能关；Esc 由弹窗处理掉，下面的抽屉不会一起关。
 */
export function ArchInfo({ id, name }: { id: "vm" | "fs"; name: string }) {
  const [open, setOpen] = useState(false);
  const title = `${name}${/\w$/.test(name) ? " " : ""}是什么`;
  return (
    <Dialog.Root open={open} onOpenChange={setOpen}>
      <Dialog.Trigger
        data-testid={`arch-${id}-info`}
        aria-label={title}
        title="这是什么"
        className={cn(
          "text-ink-tertiary hover:text-ink relative flex size-5 items-center justify-center rounded-full",
          "before:absolute before:-inset-2 before:content-['']", // 手指点得到的范围比图标大
        )}
      >
        <InfoIcon className="size-3.5" />
      </Dialog.Trigger>
      <Dialog.Portal>
        <Dialog.Overlay data-testid="arch-info-overlay" className="fixed inset-0 z-50 bg-black/30" />
        <Dialog.Content
          data-testid={`arch-${id}-info-card`}
          aria-describedby={undefined}
          className="bg-popover text-ink border-edge shadow-float fixed top-1/2 left-1/2 z-50 flex h-[min(740px,85dvh)] w-[min(560px,calc(100vw-32px))] -translate-x-1/2 -translate-y-1/2 flex-col rounded-2xl border-[0.5px] outline-none"
        >
          <div className="flex shrink-0 items-center justify-between py-3 pr-3 pl-5">
            <Dialog.Title className="text-[16px] font-medium">{title}</Dialog.Title>
            <Dialog.Close
              aria-label="关闭"
              className="text-ink-secondary hover:bg-menu-hover hover:text-ink flex size-9 items-center justify-center rounded-lg"
            >
              <XIcon className="size-[18px]" />
            </Dialog.Close>
          </div>
          <div className="min-h-0 overflow-y-auto overscroll-contain px-5 pb-5 text-[13px] leading-5">
            <Body id={id} />
          </div>
        </Dialog.Content>
      </Dialog.Portal>
    </Dialog.Root>
  );
}

/** 只在弹窗开着时存在，所以关掉就停止查询，再开从头查，不先亮旧值。 */
function Body({ id }: { id: "vm" | "fs" }) {
  const [info, setInfo] = useState<Info | null>(null);
  useEffect(() => {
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
    return () => {
      off = true;
      clearTimeout(timer);
    };
  }, [id]);

  if (!info) return <div className="text-ink-tertiary">正在查容器…</div>;
  if (info.error) return <div className="text-danger">{info.error}</div>;
  return (
    <div className="space-y-4">
      <Part title="由哪些容器组成">
        {info.containers?.map((c) => (
          <li key={c.name}>
            <div className="flex flex-wrap items-center gap-x-1.5">
              <span className="font-mono font-medium">{c.name}</span>
              <span className={cn("size-1.5 shrink-0 rounded-full", c.running ? "bg-success" : "bg-ink-tertiary/50")} />
              <span className="text-ink-tertiary text-xs">{c.running ? "开着" : "停着"}</span>
              <span className="text-ink-secondary text-xs">· {c.role}</span>
            </div>
            <div className="text-ink-secondary font-mono text-xs break-all">{c.image}</div>
          </li>
        ))}
      </Part>
      <Part title="怎么提供服务">{info.how?.map((t) => <li key={t}>{t}</li>)}</Part>
      <Part title="端口">{info.ports?.map(fact)}</Part>
      <Part title="路径">{info.paths?.map(fact)}</Part>
    </div>
  );
}

const fact = (f: Fact) => (
  <li key={f.label + f.value} className="flex flex-col sm:flex-row sm:gap-3">
    <span className="text-ink-tertiary shrink-0 sm:w-36">{f.label}</span>
    <span className="min-w-0 font-mono text-xs leading-5 break-all">{f.value}</span>
  </li>
);

function Part({ title, children }: { title: string; children: ReactNode }) {
  return (
    <section>
      <h3 className="border-edge mb-1.5 border-b-[0.5px] pb-1 font-medium">{title}</h3>
      <ul className="space-y-1.5">{children}</ul>
    </section>
  );
}
