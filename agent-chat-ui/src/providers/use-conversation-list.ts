import { useCallback, useEffect, useRef, useState } from "react";
import { type Conversation, listConversations } from "@/lib/api/hub";

/**
 * 左栏那份对话列表。新建侧聊时先放一条占位：点 + 立刻看得到，不等后端；
 * 占位同时只有一条，后端给出真实 id 后换成真条目，失败就撤掉。
 */
export function useConversationList(onFirstLoad: (main: Conversation) => void) {
  const [main, setMain] = useState<Conversation | null>(null);
  const [routines, setRoutines] = useState<Conversation[]>([]);
  const [sides, setSides] = useState<Conversation[]>([]);
  const [placeholderId, setPlaceholderId] = useState<string | null>(null);
  const placeholder = useRef<Conversation | null>(null);
  const loadedOnce = useRef(false);

  const refresh = useCallback(async () => {
    try {
      const list = await listConversations();
      setMain(list.main);
      setRoutines(list.routines ?? []);
      // 占位条还没对上真实 id 时保留它，避免被一次刷新冲掉
      const real = list.sides ?? [];
      setSides(placeholder.current ? [...real, placeholder.current] : real);
      if (!loadedOnce.current) {
        loadedOnce.current = true;
        onFirstLoad(list.main);
      }
    } catch {
      /* 后端暂时不可达：保留旧数据 */
    }
  }, [onFirstLoad]);

  useEffect(() => {
    refresh();
  }, [refresh]);

  /** 上一条占位还没对上时返回 false（忽略连点） */
  const addPlaceholder = (): boolean => {
    if (placeholder.current) return false;
    const pending: Conversation = {
      thread_id: `pending-${Date.now()}`,
      kind: "side",
      parent_thread_id: main?.thread_id ?? null,
      title: "新侧聊…", // 名字由后端起，对上真实 id 时一起换
      created_at: new Date().toISOString(),
    };
    placeholder.current = pending;
    setPlaceholderId(pending.thread_id);
    setSides((prev) => [...prev, pending]);
    return true;
  };

  /** 换成真条目；null = 没建成，撤掉。按 id 去重：期间的刷新可能已经带回了它。 */
  const settlePlaceholder = (real: Conversation | null) => {
    const stale = [placeholder.current?.thread_id, real?.thread_id];
    placeholder.current = null;
    setSides((prev) => [
      ...prev.filter((c) => !stale.includes(c.thread_id)),
      ...(real ? [real] : []),
    ]);
    setPlaceholderId(null);
  };

  const forgetSide = (id: string) =>
    setSides((prev) => prev.filter((c) => c.thread_id !== id));

  return {
    main,
    routines,
    sides,
    placeholderId,
    refresh,
    addPlaceholder,
    settlePlaceholder,
    forgetSide,
  };
}
