import { useStreamContext } from "@/providers/stream";
import { Message } from "@langchain/langgraph-sdk";
import { useState } from "react";
import { getContentString } from "../message-content";
import { cn } from "@/lib/utils";
import { Textarea } from "@/components/ui/textarea";
import { BranchSwitcher, MessageActions } from "./message-actions";
import { AttachmentPreview } from "@/components/thread/attachment-preview";
import { RUN_OPTIONS } from "@/lib/run-options";
import { FilesRollback, useFilesRollback } from "./files-rollback";
import { toast } from "sonner";
import { isAttachmentBlock } from "@/lib/attachments";

function EditableContent({
  value,
  setValue,
  onSubmit,
}: {
  value: string;
  setValue: React.Dispatch<React.SetStateAction<string>>;
  onSubmit: () => void;
}) {
  const handleKeyDown = (e: React.KeyboardEvent) => {
    if ((e.metaKey || e.ctrlKey) && e.key === "Enter") {
      e.preventDefault();
      onSubmit();
    }
  };

  return (
    <Textarea
      value={value}
      onChange={(e) => setValue(e.target.value)}
      onKeyDown={handleKeyDown}
      className="focus-visible:ring-0"
    />
  );
}

/** 改一条旧消息：从它之前的检查点另起一支，重新跑。勾了一起退回文件的，先退好再跑。 */
function useMessageEdit(message: Message) {
  const stream = useStreamContext();
  const { firstSeenState } = stream.getMessagesMetadata(message) ?? {};
  const [editing, setEditing] = useState(false);
  const [draft, setDraft] = useState("");

  const files = useFilesRollback(
    firstSeenState?.checkpoint.thread_id ?? null,
    firstSeenState?.created_at,
    editing,
  );

  const submit = async () => {
    try {
      await files.apply();
    } catch (e) {
      toast.error(`文件没有退回，先没有重新发送：${(e as Error).message}`);
      return;
    }
    setEditing(false);
    const newMessage: Message = { type: "human", content: draft };
    stream.submit(
      { messages: [newMessage] },
      {
        checkpoint: firstSeenState?.parent_checkpoint,
        ...RUN_OPTIONS,
        optimisticValues: (prev) => {
          const before = firstSeenState?.values;
          if (!before) return prev;
          return {
            ...before,
            messages: [...(before.messages ?? []), newMessage],
          };
        },
      },
    );
  };

  return {
    editing,
    files,
    draft,
    setDraft,
    start: () => {
      setDraft(getContentString(message.content));
      setEditing(true);
    },
    cancel: () => setEditing(false),
    submit,
  };
}

export function HumanMessage({
  message,
  isLoading,
  readOnly = false,
}: {
  message: Message;
  isLoading: boolean;
  /** 定时任务的对话：这里的「用户消息」其实是系统交给助手的材料，收起显示，不可编辑 */
  readOnly?: boolean;
}) {
  const stream = useStreamContext();
  const meta = stream.getMessagesMetadata(message);
  const edit = useMessageEdit(message);
  const contentString = getContentString(message.content);

  if (readOnly) return <RoutineMaterial text={contentString} />;

  return (
    <div
      className={cn(
        "group ml-auto flex max-w-[min(35rem,86%)] items-center gap-2",
        edit.editing && "w-full max-w-xl",
      )}
    >
      <div className={cn("flex flex-col gap-2", edit.editing && "w-full")}>
        {edit.editing ? (
          <>
            <EditableContent
              value={edit.draft}
              setValue={edit.setDraft}
              onSubmit={() => void edit.submit()}
            />
            <FilesRollback {...edit.files} />
          </>
        ) : (
          <MessageBody content={message.content} />
        )}

        <div
          className={cn(
            "ml-auto flex items-start gap-2 transition-opacity",
            !edit.editing && "-mt-2 h-0 overflow-visible",
            "opacity-0 group-focus-within:opacity-100 group-hover:opacity-100",
            edit.editing && "opacity-100",
          )}
        >
          <BranchSwitcher
            branch={meta?.branch}
            branchOptions={meta?.branchOptions}
            onSelect={(branch) => stream.setBranch(branch)}
            isLoading={isLoading}
          />
          <MessageActions
            isLoading={isLoading}
            content={contentString}
            messageId={message.id}
            edit={{ ...edit, submit: () => void edit.submit() }}
          />
        </div>
      </div>
    </div>
  );
}

/** 附件在上，文字气泡在下；哪样没有就不画 */
function MessageBody({ content }: { content: Message["content"] }) {
  const text = getContentString(content);
  return (
    <div className="flex flex-col gap-2">
      {Array.isArray(content) && content.length > 0 && (
        <div className="flex flex-wrap items-end justify-end gap-2">
          {content.map((block, idx) =>
            isAttachmentBlock(block) ? (
              <AttachmentPreview
                key={idx}
                block={block}
              />
            ) : null,
          )}
        </div>
      )}
      {text ? (
        <p className="bg-bubble-user text-bubble-user-ink ml-auto w-fit max-w-[min(35rem,100%)] rounded-[18px] px-3.5 py-2.5 text-left text-[15px] leading-[22px] [overflow-wrap:anywhere] whitespace-pre-wrap">
          {text}
        </p>
      ) : null}
    </div>
  );
}

/** 定时任务的对话里，「用户消息」其实是系统交给助手的材料：收起显示，不可编辑 */
function RoutineMaterial({ text }: { text: string }) {
  return (
    <details
      data-testid="routine-material"
      className="text-ink-tertiary text-[13px]"
    >
      <summary className="hover:text-ink w-fit cursor-pointer">
        系统交给助手的材料
      </summary>
      <p className="mt-2 [overflow-wrap:anywhere] whitespace-pre-wrap">
        {text}
      </p>
    </details>
  );
}
