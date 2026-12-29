import {
  type ChangeEvent,
  type ClipboardEvent,
  useCallback,
  useState,
} from "react";
import { toast } from "sonner";
import { ContentBlock } from "@langchain/core/messages";
import { fileToContentBlock, isSupportedFile } from "@/lib/attachments";
import { useFileDrop } from "./use-file-drop";

type Attachment = ContentBlock.Multimodal.Data;

const isAlreadyAttached = (file: File, attached: Attachment[]) =>
  attached.some((b) =>
    file.type === "application/pdf"
      ? b.type === "file" &&
        b.mimeType === "application/pdf" &&
        b.metadata?.filename === file.name
      : b.type === "image" &&
        b.mimeType === file.type &&
        b.metadata?.name === file.name,
  );

/** 这一条消息要带的附件：选文件、粘贴、拖进窗口三条路，规则只有 addFiles 这一份。 */
export function useAttachments() {
  const [attachments, setAttachments] = useState<Attachment[]>([]);

  const addFiles = useCallback(
    async (files: File[], how: "uploaded" | "pasted") => {
      const supported = files.filter(isSupportedFile);
      const duplicates = supported.filter((f) =>
        isAlreadyAttached(f, attachments),
      );
      const fresh = supported.filter((f) => !isAlreadyAttached(f, attachments));

      if (supported.length < files.length)
        toast.error(
          how === "pasted"
            ? "You have pasted an invalid file type. Please paste a JPEG, PNG, GIF, WEBP image or a PDF."
            : "You have uploaded invalid file type. Please upload a JPEG, PNG, GIF, WEBP image or a PDF.",
        );
      if (duplicates.length > 0)
        toast.error(
          `Duplicate file(s) detected: ${duplicates.map((f) => f.name).join(", ")}. Each file can only be uploaded once per message.`,
        );
      if (fresh.length === 0) return;
      const blocks = await Promise.all(fresh.map(fileToContentBlock));
      setAttachments((prev) => [...prev, ...blocks]);
    },
    [attachments],
  );

  const addDropped = useCallback(
    (files: File[]) => void addFiles(files, "uploaded"),
    [addFiles],
  );
  const { dragOver, dropRef } = useFileDrop(addDropped);

  const handleFileInput = async (e: ChangeEvent<HTMLInputElement>) => {
    const input = e.target;
    if (!input.files) return;
    await addFiles(Array.from(input.files), "uploaded");
    input.value = ""; // 清掉，下次选同一个文件也会触发
  };

  const handlePaste = async (e: ClipboardEvent<HTMLTextAreaElement>) => {
    const files = Array.from(e.clipboardData.items)
      .filter((item) => item.kind === "file")
      .map((item) => item.getAsFile())
      .filter((file) => file !== null);
    if (files.length === 0) return; // 粘的是文字，交给输入框
    e.preventDefault();
    await addFiles(files, "pasted");
  };

  return {
    attachments,
    dragOver,
    dropRef,
    handleFileInput,
    handlePaste,
    removeAttachment: (index: number) =>
      setAttachments((prev) => prev.filter((_, i) => i !== index)),
    clearAttachments: () => setAttachments([]),
  };
}
