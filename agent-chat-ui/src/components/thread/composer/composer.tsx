import { type FormEvent, type KeyboardEvent, useState } from "react";
import type { Message } from "@langchain/langgraph-sdk";
import { toast } from "sonner";
import { cn } from "@/lib/utils";
import { useHub } from "@/providers/hub";
import type { MessageSender } from "../chat/use-message-sender";
import { AttachmentList } from "./attachment-list";
import { ComposerToolbar } from "./composer-toolbar";
import { QueuedMessages } from "./queued-messages";
import {
  isKnownSlashCommand,
  SLASH_COMMANDS,
  type SlashCommand,
} from "./slash-commands";
import { SlashMenu } from "./slash-menu";
import { useAttachments } from "./use-attachments";
import { useSlashMenu } from "./use-slash-menu";

/** 输入区：文字、附件、斜杠技能菜单、排队中的消息和工具按钮。怎么发由 sender 决定。 */
export function Composer({
  sender,
  hidden,
  onOpenVoice,
}: {
  sender: MessageSender;
  /** 只藏不卸载：拖放上传的监听挂在这个元素上 */
  hidden: boolean;
  onOpenVoice: () => void;
}) {
  const hub = useHub();
  const [input, setInput] = useState("");
  const files = useAttachments();
  const pickCommand = (command: SlashCommand) => setInput(`/${command.name} `);
  const slash = useSlashMenu(input, pickCommand);
  const empty = !input.trim() && files.attachments.length === 0;

  const handleSubmit = (e: FormEvent) => {
    e.preventDefault();
    if (empty) return;
    if (hub.pendingSideId) return; // 新侧聊还在对齐真实 id，避免发出去落到幽灵线程
    if (input.trim().startsWith("/") && !isKnownSlashCommand(input)) {
      toast.error("未知技能命令", {
        description:
          "可用：" + SLASH_COMMANDS.map((c) => "/" + c.name).join("  "),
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

  return (
    <div
      ref={files.dropRef}
      className={cn(
        "composer-shell bg-composer shadow-composer relative z-10 mx-auto w-full max-w-[47rem] rounded-[22px] p-2 ring-[0.5px] transition-shadow",
        hidden && "hidden",
        files.dragOver
          ? "ring-brand ring-2"
          : "ring-ink/10 focus-within:ring-ink/20 hover:ring-ink/20",
      )}
    >
      <SlashMenu
        matches={slash.matches}
        selected={slash.selected}
        onPick={pickCommand}
      />
      <QueuedMessages
        queued={sender.queued}
        onCancel={sender.cancelQueued}
      />
      <form
        onSubmit={handleSubmit}
        className="flex flex-col"
      >
        <AttachmentList
          blocks={files.attachments}
          onRemove={files.removeAttachment}
        />
        <textarea
          value={input}
          onChange={(e) => {
            setInput(e.target.value);
            slash.resetCursor();
          }}
          onPaste={files.handlePaste}
          onKeyDown={handleKeyDown}
          placeholder="输入消息，或按 / 唤出技能…"
          rows={1}
          className="placeholder:text-ink-tertiary field-sizing-content max-h-52 min-h-[44px] w-full resize-none overflow-y-auto border-none bg-transparent px-3 pt-2.5 pb-1 text-[15px] leading-[22px] shadow-none ring-0 outline-none focus:ring-0 focus:outline-none"
        />
        <ComposerToolbar
          empty={empty}
          onPickFiles={files.handleFileInput}
          onOpenVoice={onOpenVoice}
        />
      </form>
    </div>
  );
}
