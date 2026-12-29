import React from "react";
import { AttachmentPreview } from "../attachment-preview";
import { ContentBlock } from "@langchain/core/messages";

interface AttachmentListProps {
  blocks: ContentBlock.Multimodal.Data[];
  onRemove: (idx: number) => void;
}

/**
 * Renders a preview of content blocks with optional remove functionality.
 */
export const AttachmentList: React.FC<AttachmentListProps> = ({
  blocks,
  onRemove,
}) => {
  if (!blocks.length) return null;
  return (
    <div className={"flex flex-wrap gap-2 p-3.5 pb-0"}>
      {blocks.map((block, idx) => (
        <AttachmentPreview
          key={idx}
          block={block}
          removable
          onRemove={() => onRemove(idx)}
        />
      ))}
    </div>
  );
};
