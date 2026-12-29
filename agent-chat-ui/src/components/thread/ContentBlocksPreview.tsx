import React from "react";
import { MultimodalPreview } from "./MultimodalPreview";
import { ContentBlock } from "@langchain/core/messages";

interface ContentBlocksPreviewProps {
  blocks: ContentBlock.Multimodal.Data[];
  onRemove: (idx: number) => void;
}

/**
 * Renders a preview of content blocks with optional remove functionality.
 */
export const ContentBlocksPreview: React.FC<ContentBlocksPreviewProps> = ({
  blocks,
  onRemove,
}) => {
  if (!blocks.length) return null;
  return (
    <div className={"flex flex-wrap gap-2 p-3.5 pb-0"}>
      {blocks.map((block, idx) => (
        <MultimodalPreview
          key={idx}
          block={block}
          removable
          onRemove={() => onRemove(idx)}
        />
      ))}
    </div>
  );
};
