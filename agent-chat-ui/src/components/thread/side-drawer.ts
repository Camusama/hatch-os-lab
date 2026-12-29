import { useCallback, useEffect, useRef, useState } from "react";
import { useMediaQuery } from "@/hooks/useMediaQuery";

type Side = "left" | "right";

/**
 * 1280 以下（平板、手机）两侧栏是盖在聊天区上的抽屉，同一时间只开一个；
 * 1280 以上是常驻的占位列，这里的状态不起作用。
 */
export function useSideDrawer() {
  const [drawer, setDrawer] = useState<Side | null>(null);
  const isWide = useMediaQuery("(min-width: 1280px)");
  const opener = useRef<HTMLElement | null>(null);

  const open = useCallback((side: Side) => {
    opener.current = document.activeElement as HTMLElement | null;
    setDrawer(side);
  }, []);
  const close = useCallback(() => setDrawer(null), []);

  // 抽屉开着时转到宽屏：清掉状态，免得再缩回来时自己弹开
  useEffect(() => {
    if (isWide) setDrawer(null);
  }, [isWide]);

  // 打开后焦点进抽屉，Esc 关闭；关掉后焦点还给原来的按钮
  useEffect(() => {
    if (!drawer) return;
    document.querySelector<HTMLElement>(`[data-drawer-close="${drawer}"]`)?.focus();
    const onKey = (e: KeyboardEvent) => {
      // 设置面板这类弹层自己处理过的 Esc 不再连带关抽屉
      if (e.key === "Escape" && !e.defaultPrevented) setDrawer(null);
    };
    document.addEventListener("keydown", onKey);
    return () => {
      document.removeEventListener("keydown", onKey);
      requestAnimationFrame(() => opener.current?.focus());
    };
  }, [drawer]);

  return { drawer, open, close };
}
