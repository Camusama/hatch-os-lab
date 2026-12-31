import { type ComponentProps, useState } from "react";
import { AnimatePresence, motion } from "framer-motion";
import { Copy, CopyCheck } from "lucide-react";
import { TooltipIconButton } from "@/components/thread/tooltip-icon-button";

const SHOW_COPIED_MS = 2000;

/** 复制按钮：点了换成对勾，过一会儿换回来。 */
export function CopyButton({
  content,
  disabled,
}: {
  content: string;
  disabled: boolean;
}) {
  const [copied, setCopied] = useState(false);
  const handleCopy: ComponentProps<"button">["onClick"] = (e) => {
    e.stopPropagation();
    navigator.clipboard.writeText(content);
    setCopied(true);
    setTimeout(() => setCopied(false), SHOW_COPIED_MS);
  };

  return (
    <TooltipIconButton
      onClick={handleCopy}
      variant="ghost"
      tooltip="复制"
      disabled={disabled}
    >
      <AnimatePresence
        mode="wait"
        initial={false}
      >
        <motion.div
          key={copied ? "check" : "copy"}
          initial={{ opacity: 0, scale: 0.8 }}
          animate={{ opacity: 1, scale: 1 }}
          exit={{ opacity: 0, scale: 0.8 }}
          transition={{ duration: 0.15 }}
        >
          {copied ? <CopyCheck className="text-success" /> : <Copy />}
        </motion.div>
      </AnimatePresence>
    </TooltipIconButton>
  );
}
