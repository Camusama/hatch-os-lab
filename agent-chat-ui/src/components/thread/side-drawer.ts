import { type CSSProperties, useCallback, useEffect, useRef, useState } from "react";

type Side = "left" | "right";

/** 顶栏高度。变暗的遮罩从它下面开始，开着一栏时仍点得到另一栏的按钮。 */
export const HEADER_H = 52;

/**
 * 抽屉的定位、宽度和显隐写成行内样式，不靠样式表：
 * 样式表万一是旧的或没加载到，它也只会盖在聊天区上或不显示，不会挤进版面。
 */
export const drawerStyle = (side: Side, open: boolean): CSSProperties => ({
  position: "fixed",
  top: 0,
  bottom: 0,
  [side]: 0,
  zIndex: 40,
  display: open ? "flex" : "none",
  width: side === "left" ? 280 : 360,
  maxWidth: side === "left" ? "85vw" : "88vw",
});

/** 两侧栏在任何宽度下都是盖在聊天区上的抽屉。只有一个状态，所以不可能同时开着两个。 */
export function useSideDrawer() {
  const [drawer, setDrawer] = useState<Side | null>(null);
  const opener = useRef<HTMLElement | null>(null);

  const open = useCallback((side: Side) => {
    opener.current = document.activeElement as HTMLElement | null;
    setDrawer(side);
  }, []);
  const close = useCallback(() => setDrawer(null), []);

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
