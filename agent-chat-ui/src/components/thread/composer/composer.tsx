import { cn } from "@/lib/utils";
import type { MessageSender } from "../chat/use-message-sender";
import { AttachmentList } from "./attachment-list";
import { ComposerToolbar } from "./composer-toolbar";
import { QueuedMessages } from "./queued-messages";
import { SlashMenu } from "./slash-menu";
import { useDraft } from "./use-draft";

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
  const draft = useDraft(sender);
  const { files, slash } = draft;
  const { dropRef } = files;
  return (
    <div
      ref={dropRef}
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
        quietMissing={slash.quietMissing}
        onPick={draft.pickCommand}
      />
      <QueuedMessages
        queued={sender.queued}
        onCancel={sender.cancelQueued}
      />
      <form
        onSubmit={draft.submit}
        className="flex flex-col"
      >
        <AttachmentList
          blocks={files.attachments}
          onRemove={files.removeAttachment}
        />
        <textarea
          value={draft.input}
          onChange={(e) => draft.type(e.target.value)}
          onPaste={files.handlePaste}
          onKeyDown={draft.handleKeyDown}
          placeholder="输入消息，或按 / 唤出技能…"
          rows={1}
          className="placeholder:text-ink-tertiary field-sizing-content max-h-52 min-h-[44px] w-full resize-none overflow-y-auto border-none bg-transparent px-3 pt-2.5 pb-1 text-[15px] leading-[22px] shadow-none ring-0 outline-none focus:ring-0 focus:outline-none"
        />
        <ComposerToolbar
          empty={draft.empty}
          onPickFiles={files.handleFileInput}
          onOpenVoice={onOpenVoice}
        />
      </form>
    </div>
  );
}
