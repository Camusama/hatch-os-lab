import { useCallback, useEffect, useState } from "react";
import { type HubSnapshot, watchTasks } from "@/lib/api/hub";

const EMPTY: HubSnapshot = { tasks: [], revs: {}, queues: {}, running: [] };

/** 任务登记表、排着的消息、哪几条对话在跑：SSE 实时推送，断线自动重连 */
export function useTaskRegistry() {
  const [snapshot, setSnapshot] = useState(EMPTY);
  const [live, setLive] = useState(false);
  useEffect(() => watchTasks({ live: setLive, snapshot: setSnapshot }), []);
  const forgetTasksOf = useCallback(
    (conversationId: string) =>
      setSnapshot((prev) => ({
        ...prev,
        tasks: prev.tasks.filter((t) => t.conversation_id !== conversationId),
      })),
    [],
  );
  return { ...snapshot, live, forgetTasksOf };
}
