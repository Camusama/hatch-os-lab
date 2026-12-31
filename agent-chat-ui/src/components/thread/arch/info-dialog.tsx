"use client";

import { type ReactNode, useEffect, useState } from "react";
import * as Dialog from "@radix-ui/react-dialog";
import { InfoIcon, XIcon } from "lucide-react";
import { cn } from "@/lib/utils";

const REFRESH_MS = 5000;

/** 名字后面的 info 图标，点开是弹窗；悬停只有一句 hint。 */
export function InfoDialog({ id, title, hint, children }: {
  id: string;
  title: string;
  hint: string;
  children: ReactNode;
}) {
  const [open, setOpen] = useState(false);
  const trigger = (
    <Dialog.Trigger
      data-testid={`${id}-info`}
      aria-label={title}
      title={hint}
      className={cn(
        "text-ink-tertiary hover:text-ink relative flex size-5 items-center justify-center rounded-full",
        "before:absolute before:-inset-2 before:content-['']", // 手指点得到的范围比图标大
      )}
    >
      <InfoIcon className="size-3.5" />
    </Dialog.Trigger>
  );
  return (
    <PanelDialog id={`${id}-info`} title={title} trigger={trigger} open={open} onOpenChange={setOpen}>
      {children}
    </PanelDialog>
  );
}

/**
 * 右栏里点开的弹窗。
 * 正文只在开着时存在，所以关掉就停止查询，再开从头查，不先亮旧值。
 * 高度固定，内容查回来时叉号不会跳位。
 * 叉、点弹窗外、Esc 都能关；Esc 由弹窗处理掉，下面的抽屉不会一起关。
 */
export function PanelDialog({ id, title, trigger, open, onOpenChange, children }: {
  id: string;
  title: string;
  /** Dialog.Trigger */
  trigger: ReactNode;
  open: boolean;
  onOpenChange: (open: boolean) => void;
  children: ReactNode;
}) {
  return (
    <Dialog.Root open={open} onOpenChange={onOpenChange}>
      {trigger}
      <Dialog.Portal>
        <Dialog.Overlay data-testid="info-dialog-overlay" className="fixed inset-0 z-50 bg-black/30" />
        <Dialog.Content
          data-testid={`${id}-card`}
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
            {children}
          </div>
        </Dialog.Content>
      </Dialog.Portal>
    </Dialog.Root>
  );
}

/** 弹窗正文的取数：开着时隔几秒现查一次，查不到 failed 为真，不沿用旧值。load 要是固定的函数。 */
export function useLiveInfo<T>(load: () => Promise<T>) {
  const [state, setState] = useState<{ info: T | null; failed: boolean }>({ info: null, failed: false });
  useEffect(() => {
    let off = false;
    let timer: ReturnType<typeof setTimeout>;
    const loop = async () => {
      let next: typeof state;
      try {
        next = { info: await load(), failed: false };
      } catch {
        next = { info: null, failed: true };
      }
      if (off) return;
      setState(next);
      timer = setTimeout(loop, REFRESH_MS);
    };
    void loop();
    return () => {
      off = true;
      clearTimeout(timer);
    };
  }, [load]);
  return state;
}

/** 弹窗里的一段 */
export function InfoPart({ title, children }: { title: string; children: ReactNode }) {
  return (
    <section>
      <h3 className="border-edge mb-1.5 border-b-[0.5px] pb-1 font-medium">{title}</h3>
      <ul className="space-y-1.5">{children}</ul>
    </section>
  );
}
