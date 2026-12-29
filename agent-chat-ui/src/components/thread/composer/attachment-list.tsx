import { ContentBlock } from "@langchain/core/messages";
import { AttachmentPreview } from "../attachment-preview";

/** 输入框上面那排待发送的附件，每个都能去掉。 */
export function AttachmentList({
  blocks,
  onRemove,
}: {
  blocks: ContentBlock.Multimodal.Data[];
  onRemove: (index: number) => void;
}) {
  if (blocks.length === 0) return null;
  return (
    <div className="flex flex-wrap gap-2 p-3.5 pb-0">
      {blocks.map((block, index) => (
        <AttachmentPreview
          key={index}
          block={block}
          onRemove={() => onRemove(index)}
        />
      ))}
    </div>
  );
}
