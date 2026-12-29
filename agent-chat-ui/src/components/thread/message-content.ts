import type { Message } from "@langchain/langgraph-sdk";

/** 消息里的文字部分；图片、文件不算，只有附件时返回空串。 */
export function getContentString(
  content: Message["content"],
  separator = " ",
): string {
  if (typeof content === "string") return content;
  const texts = content
    .filter((c): c is { type: "text"; text: string } => c.type === "text")
    .map((c) => c.text);
  return texts.join(separator);
}

/** 助手在这条对话里有没有留下过东西（说过话或用过工具） */
export const hasAssistantOutput = (messages: Message[]): boolean =>
  messages.some((m) => m.type === "ai" || m.type === "tool");
