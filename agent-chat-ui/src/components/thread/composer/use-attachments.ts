import {
  type ChangeEvent,
  type ClipboardEvent,
  useEffect,
  useRef,
  useState,
} from "react";
import { toast } from "sonner";
import { ContentBlock } from "@langchain/core/messages";
import { fileToContentBlock, isSupportedFile } from "@/lib/attachments";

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

const swallow = (e: DragEvent) => {
  e.preventDefault();
  e.stopPropagation();
};
const carriesFiles = (e: DragEvent) => !!e.dataTransfer?.types?.includes("Files");

/** 这一条消息要带的附件：选文件、粘贴、拖进窗口三条路，规则只有 addFiles 这一份。 */
export function useAttachments() {
  const [attachments, setAttachments] = useState<Attachment[]>([]);
  const [dragOver, setDragOver] = useState(false);
  /** 拖到它上面时亮起边框；放手可以在窗口任何地方 */
  const dropRef = useRef<HTMLDivElement>(null);
  // 拖着文件经过子元素时会成对冒出 enter/leave，数到 0 才算真的离开窗口
  const dragDepth = useRef(0);

  const addFiles = async (files: File[], how: "uploaded" | "pasted") => {
    const supported = files.filter(isSupportedFile);
    const duplicates = supported.filter((f) => isAlreadyAttached(f, attachments));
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
  };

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

  useEffect(() => {
    const dropZone = dropRef.current;
    if (!dropZone) return;

    const endDrag = () => {
      dragDepth.current = 0;
      setDragOver(false);
    };
    const onWindowEnter = (e: DragEvent) => {
      if (!carriesFiles(e)) return;
      dragDepth.current += 1;
      setDragOver(true);
    };
    const onWindowLeave = (e: DragEvent) => {
      if (!carriesFiles(e)) return;
      dragDepth.current -= 1;
      if (dragDepth.current <= 0) endDrag();
    };
    const onWindowDrop = (e: DragEvent) => {
      swallow(e);
      endDrag();
      if (e.dataTransfer) void addFiles(Array.from(e.dataTransfer.files), "uploaded");
    };
    const onZoneOver = (e: DragEvent) => {
      swallow(e);
      setDragOver(true);
    };
    const onZoneLeave = (e: DragEvent) => {
      swallow(e);
      setDragOver(false);
    };

    // 随组件卸载、或附件变化后重挂时，一次全部解除
    const listening = new AbortController();
    const { signal } = listening;
    window.addEventListener("dragenter", onWindowEnter, { signal });
    window.addEventListener("dragleave", onWindowLeave, { signal });
    window.addEventListener("drop", onWindowDrop, { signal });
    window.addEventListener("dragend", endDrag, { signal });
    window.addEventListener("dragover", swallow, { signal });
    dropZone.addEventListener("dragover", onZoneOver, { signal });
    dropZone.addEventListener("dragenter", onZoneOver, { signal });
    dropZone.addEventListener("dragleave", onZoneLeave, { signal });
    return () => {
      listening.abort();
      dragDepth.current = 0;
    };
    // addFiles 每次渲染都是新的，但只跟 attachments 有关
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [attachments]);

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
