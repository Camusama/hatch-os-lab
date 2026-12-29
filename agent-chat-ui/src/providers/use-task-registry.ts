import { useCallback, useEffect, useState } from "react";
import { type HubTask, watchTasks } from "@/lib/api/hub";

/** 任务登记表：SSE 实时推送，断线自动重连 */
export function useTaskRegistry() {
  const [tasks, setTasks] = useState<HubTask[]>([]);
  const [revs, setRevs] = useState<Record<string, number>>({});
  const [live, setLive] = useState(false);
  useEffect(
    () =>
      watchTasks({
        live: setLive,
        tasks: (nextTasks, nextRevs) => {
          setTasks(nextTasks);
          setRevs(nextRevs);
        },
      }),
    [],
  );
  const forgetTasksOf = useCallback(
    (conversationId: string) =>
      setTasks((prev) =>
        prev.filter((t) => t.conversation_id !== conversationId),
      ),
    [],
  );
  return { tasks, revs, live, forgetTasksOf };
}
