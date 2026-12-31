import { useQueryState } from "nuqs";
import { useEffect, useSyncExternalStore } from "react";
import { useHub } from "@/providers/hub";

/** 每条对话看到第几版了（后端的 rev）。记在本浏览器里：关掉页面期间写进来的，回来照样标未读。 */
const KEY = "hatch:seen-revs";
const listeners = new Set<() => void>();

const read = () => localStorage.getItem(KEY) ?? "{}";
const parse = (text: string): Record<string, number> => {
  try {
    return JSON.parse(text) ?? {};
  } catch {
    return {}; // 存坏了就当都没记过
  }
};

function markSeen(threadId: string, rev: number) {
  const seen = parse(read());
  if (seen[threadId] === rev) return;
  localStorage.setItem(KEY, JSON.stringify({ ...seen, [threadId]: rev }));
  listeners.forEach((tell) => tell());
}

function subscribe(tell: () => void) {
  listeners.add(tell);
  window.addEventListener("storage", tell); // 在别的标签页里看过了
  return () => {
    listeners.delete(tell);
    window.removeEventListener("storage", tell);
  };
}

/** 这条对话有没有没看过的新内容。打开着、页面也在前台，就算看过；第一次见到的对话从现在算起。 */
export function useUnread(threadId: string): boolean {
  const { revs, live } = useHub();
  const [openId] = useQueryState("threadId");
  const seen = parse(useSyncExternalStore(subscribe, read, () => "{}"))[
    threadId
  ];
  const rev = revs[threadId] ?? 0;
  const open = openId === threadId;
  useEffect(() => {
    if (!live) return;
    const look = () => {
      if (seen === undefined || (open && !document.hidden))
        markSeen(threadId, rev);
    };
    look();
    document.addEventListener("visibilitychange", look);
    return () => document.removeEventListener("visibilitychange", look);
  }, [live, open, rev, seen, threadId]);
  return seen !== undefined && rev > seen && !open;
}
