import type { ReactNode } from "react";
import { motion } from "framer-motion";
import { parseAsBoolean, useQueryState } from "nuqs";
import { useMediaQuery } from "@/hooks/use-media-query";
import { cn } from "@/lib/utils";

const HISTORY_COLUMN_PX = 300;

/**
 * 中间一列。左边距和宽度跟着网址里的 chatHistoryOpen 走：那是上游自带的历史栏，
 * 界面上已经没有入口，只有手写这个网址参数才会让出位置。
 */
export function ChatColumn({
  chatStarted,
  children,
}: {
  chatStarted: boolean;
  children: ReactNode;
}) {
  const [historyOpen] = useQueryState(
    "chatHistoryOpen",
    parseAsBoolean.withDefault(false),
  );
  const isLargeScreen = useMediaQuery("(min-width: 1024px)");
  const inset = historyOpen && isLargeScreen ? HISTORY_COLUMN_PX : 0;
  return (
    <motion.div
      className={cn(
        "relative flex min-w-0 flex-1 flex-col overflow-hidden",
        !chatStarted && "grid-rows-[1fr]",
      )}
      layout={isLargeScreen}
      animate={{
        marginLeft: inset,
        width: inset ? `calc(100% - ${inset}px)` : "100%",
      }}
      transition={
        isLargeScreen
          ? { type: "spring", stiffness: 300, damping: 30 }
          : { duration: 0 }
      }
    >
      {children}
    </motion.div>
  );
}
