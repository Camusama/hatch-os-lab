import Image from "next/image";
import { File, X as XIcon } from "lucide-react";
import { ContentBlock } from "@langchain/core/messages";

type Attachment = ContentBlock.Multimodal.Data;

/** 一个附件的缩略图：图片显示图，PDF 显示文件名，别的说明不支持。给了 onRemove 才有叉。 */
export function AttachmentPreview({
  block,
  onRemove,
}: {
  block: Attachment;
  onRemove?: () => void;
}) {
  if (block.type === "image" && block.mimeType?.startsWith("image/")) {
    return (
      <div className="relative inline-block">
        <Image
          src={`data:${block.mimeType};base64,${block.data}`}
          alt={String(block.metadata?.name || "uploaded image")}
          className="h-16 w-16 rounded-md object-cover text-lg"
          width={32}
          height={32}
        />
        <RemoveButton
          label="移除图片"
          className="bg-muted-foreground/80 hover:bg-muted-foreground absolute top-1 right-1 z-10 rounded-full text-white"
          onRemove={onRemove}
        />
      </div>
    );
  }

  if (block.type === "file" && block.mimeType === "application/pdf") {
    const filename =
      block.metadata?.filename || block.metadata?.name || "PDF file";
    return (
      <div className="bg-muted relative flex items-start gap-2 rounded-md border px-3 py-2">
        <div className="flex flex-shrink-0 flex-col items-start justify-start">
          <File className="h-7 w-7 text-teal-700" />
        </div>
        <span
          className="text-foreground min-w-0 flex-1 text-sm break-all"
          style={{ wordBreak: "break-all", whiteSpace: "pre-wrap" }}
        >
          {String(filename)}
        </span>
        <RemoveButton
          label="移除 PDF"
          className="bg-muted hover:bg-muted ml-2 self-start rounded-full p-1 text-teal-700"
          onRemove={onRemove}
        />
      </div>
    );
  }

  return (
    <div className="bg-muted text-muted-foreground flex items-center gap-2 rounded-md border px-3 py-2">
      <File className="h-5 w-5 flex-shrink-0" />
      <span className="truncate text-xs">不支持这种文件</span>
      <RemoveButton
        label="移除文件"
        className="bg-muted text-muted-foreground hover:bg-muted ml-2 rounded-full p-1"
        onRemove={onRemove}
      />
    </div>
  );
}

function RemoveButton({
  label,
  className,
  onRemove,
}: {
  label: string;
  className: string;
  onRemove?: () => void;
}) {
  if (!onRemove) return null;
  return (
    <button
      type="button"
      className={className}
      onClick={onRemove}
      aria-label={label}
    >
      <XIcon className="h-4 w-4" />
    </button>
  );
}
