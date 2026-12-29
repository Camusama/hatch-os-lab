import { useEffect, useLayoutEffect, useRef } from "react";
import { restoreScroll, savedScroll, saveScroll } from "@/lib/scroll-memory";

/**
 * 让一个可滚动元素按 key 各记一份位置：换 key 时恢复到上次离开的地方。
 * empty：内容是空的；loaded：空是因为真的没有，不是还没加载到。
 * 恢复好之前的滚动不记，免得把切换途中的位置写进去。
 */
export function useRememberedScroll(
  key: string | null,
  { empty, loaded }: { empty: boolean; loaded: boolean },
) {
  const ref = useRef<HTMLDivElement>(null);
  const recordingKey = useRef<string | null>(null);

  useLayoutEffect(() => {
    const el = ref.current;
    recordingKey.current = null;
    if (!el || !key) return;
    const top = savedScroll(key);
    if (top === undefined || empty) {
      el.scrollTop = 0;
      if (!empty || loaded) recordingKey.current = key;
      return;
    }
    restoreScroll(el, top, () => (recordingKey.current = key));
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [key, empty]);

  useEffect(() => {
    const el = ref.current;
    if (!el) return;
    const record = () => {
      if (recordingKey.current) saveScroll(recordingKey.current, el.scrollTop);
    };
    el.addEventListener("scroll", record, { passive: true });
    return () => el.removeEventListener("scroll", record);
  }, []);

  return ref;
}
