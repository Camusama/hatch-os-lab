import { useHub } from "@/providers/hub";

export type OpenConversation = ReturnType<typeof useOpenConversation>;

/** 当前打开的对话：标题、能不能发消息、空白时显示什么 */
export function useOpenConversation(threadId: string | null) {
  const { main, routines, sides } = useHub();
  const isMain = !threadId || threadId === main?.thread_id;
  const routine = routines.find((c) => c.thread_id === threadId);
  const side = sides.find((c) => c.thread_id === threadId);
  if (routine)
    return {
      title: routine.title,
      // 定时任务写的对话：发消息、改旧消息、重新回答都会改动它的历史，影响下一次写入
      readOnly: true,
      emptyHint: "还没有内容，定时任务跑过后会写在这里",
    };
  return isMain
    ? { title: "主对话", readOnly: false, emptyHint: "有什么可以帮你？" }
    : {
        title: side?.title ?? "侧聊",
        readOnly: false,
        // 对话列表还没读回来：不能说它是空白的
        emptyHint: main ? "这是一条空白侧聊，随便问点什么" : "加载中…",
      };
}
