import { type FormEvent, type KeyboardEvent, useState } from "react";
import type { Message } from "@langchain/langgraph-sdk";
import { toast } from "sonner";
import { useHub } from "@/providers/hub";
import type { MessageSender } from "../chat/use-message-sender";
import {
  isKnownSlashCommand,
  type SlashCommand,
} from "./slash-commands";
import { useAttachments } from "./use-attachments";
import { useSlashMenu } from "./use-slash-menu";

/** 正在写、还没发的这一条：文字、附件、斜杠菜单，以及按键和发送。 */
export function useDraft(sender: MessageSender) {
  const hub = useHub();
  const [input, setInput] = useState("");
  const files = useAttachments();
  const pickCommand = (command: SlashCommand) => setInput(`/${command.name} `);
  const slash = useSlashMenu(input, pickCommand);
  const empty = !input.trim() && files.attachments.length === 0;

  const submit = (e: FormEvent) => {
    e.preventDefault();
    if (empty) return;
    if (hub.pendingSideId) return; // 新侧聊还在对齐真实 id，避免发出去落到幽灵线程
    // 名单还没读到时不拦：说不准是不是认得的，交给后台认
    if (
      input.trim().startsWith("/") &&
      !slash.quietMissing &&
      !isKnownSlashCommand(input, slash.commands)
    ) {
      toast.error("未知技能命令", {
        description:
          "可用：" + slash.commands.map((c) => "/" + c.name).join("  "),
      });
      return;
    }
    sender.send([
      ...(input.trim() ? [{ type: "text", text: input }] : []),
      ...files.attachments,
    ] as Message["content"]);
    setInput("");
    files.clearAttachments();
  };

  const handleKeyDown = (e: KeyboardEvent<HTMLTextAreaElement>) => {
    if (slash.handleKey(e)) return;
    // 输入法选词时的回车不算发送
    const isSendKey =
      e.key === "Enter" &&
      !e.shiftKey &&
      !e.metaKey &&
      !e.nativeEvent.isComposing;
    if (!isSendKey) return;
    e.preventDefault();
    e.currentTarget.form?.requestSubmit();
  };

  return {
    input,
    type: (text: string) => {
      setInput(text);
      slash.resetCursor();
    },
    empty,
    files,
    slash,
    pickCommand,
    submit,
    handleKeyDown,
  };
}
