import { ContentBlock } from "@langchain/core/messages";
import { toast } from "sonner";

const IMAGE_TYPES = ["image/jpeg", "image/png", "image/gif", "image/webp"];
const SUPPORTED_TYPES = [...IMAGE_TYPES, "application/pdf"];

export const isSupportedFile = (file: File) =>
  SUPPORTED_TYPES.includes(file.type);

/** 图片或 PDF → 消息里的附件块。别的类型提示后抛错。 */
export async function fileToContentBlock(
  file: File,
): Promise<ContentBlock.Multimodal.Data> {
  if (!isSupportedFile(file)) {
    toast.error(
      `Unsupported file type: ${file.type}. Supported types are: ${SUPPORTED_TYPES.join(", ")}`,
    );
    throw new Error(`Unsupported file type: ${file.type}`);
  }

  const data = await fileToBase64(file);

  if (IMAGE_TYPES.includes(file.type)) {
    return {
      type: "image",
      mimeType: file.type,
      data,
      metadata: { name: file.name },
    };
  }

  return {
    type: "file",
    mimeType: "application/pdf",
    data,
    metadata: { filename: file.name },
  };
}

function fileToBase64(file: File): Promise<string> {
  return new Promise((resolve, reject) => {
    const reader = new FileReader();
    // 结果是 data:类型;base64,正文，只要逗号后面的正文
    reader.onloadend = () => resolve((reader.result as string).split(",")[1]);
    reader.onerror = reject;
    reader.readAsDataURL(file);
  });
}

/** 是不是界面能预览的附件块（图片，或以文件形式存的图片 / PDF） */
export function isAttachmentBlock(
  block: unknown,
): block is ContentBlock.Multimodal.Data {
  if (typeof block !== "object" || block === null) return false;
  const { type, mimeType } = block as { type?: unknown; mimeType?: unknown };
  if (typeof mimeType !== "string") return false;
  if (type === "image") return mimeType.startsWith("image/");
  return (
    type === "file" &&
    (mimeType.startsWith("image/") || mimeType === "application/pdf")
  );
}
