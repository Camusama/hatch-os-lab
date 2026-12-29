import { useState } from "react";
import { motion, AnimatePresence } from "framer-motion";
import { ChevronDown, ChevronUp } from "lucide-react";
import { isComplexValue } from "@/lib/is-complex-value";

function isUrl(value: any): boolean {
  if (typeof value !== "string") return false;
  try {
    new URL(value);
    return value.startsWith("http://") || value.startsWith("https://");
  } catch {
    return false;
  }
}

function renderValue(value: any): React.ReactNode {
  if (isComplexValue(value)) {
    return (
      <code className="bg-muted rounded px-2 py-1 font-mono text-sm">
        {JSON.stringify(value, null, 2)}
      </code>
    );
  }
  if (isUrl(value)) {
    return (
      <a
        href={value}
        target="_blank"
        rel="noopener noreferrer"
        className="text-brand break-all underline hover:opacity-80"
      >
        {value}
      </a>
    );
  }
  return String(value);
}

const MAX_TEXT = 100;
const MAX_LINES = 4;
const MAX_CHARS = 500;
const MAX_LIST_ITEMS = 5;

/** 收起时：长文字截断（网址留全，要能点），数组只留前两项，大对象只说有多长 */
function shorten(value: any): any {
  if (typeof value === "string" && value.length > MAX_TEXT)
    return isUrl(value) ? value : value.substring(0, MAX_TEXT) + "...";
  if (Array.isArray(value)) return value.slice(0, 2).map(shorten);
  if (isComplexValue(value)) {
    const length = JSON.stringify(value, null, 2).length;
    if (length > MAX_TEXT) return `Truncated ${length} characters...`;
  }
  return value;
}

/** 后端停下来等人、但不是审批卡时的兜底视图：把内容按「键 — 值」列出来。 */
export function GenericInterruptView({
  interrupt,
}: {
  interrupt: Record<string, any> | Record<string, any>[];
}) {
  const [isExpanded, setIsExpanded] = useState(false);

  const fullText = JSON.stringify(interrupt, null, 2);
  const isLong =
    fullText.split("\n").length > MAX_LINES || fullText.length > MAX_CHARS;
  const entries: [string, any][] = Object.entries(interrupt);
  const collapse = () => {
    if (Array.isArray(interrupt)) return entries.slice(0, MAX_LIST_ITEMS);
    if (!isLong) return entries;
    return entries.map(([key, value]) => [key, shorten(value)] as const);
  };
  const shown = isExpanded ? entries : collapse();
  const canToggle =
    isLong || (Array.isArray(interrupt) && interrupt.length > MAX_LIST_ITEMS);

  return (
    <div className="border-border overflow-hidden rounded-lg border">
      <div className="border-border bg-muted border-b px-4 py-2">
        <div className="flex flex-wrap items-center justify-between gap-2">
          <h3 className="text-foreground font-medium">需要你处理</h3>
        </div>
      </div>
      <motion.div
        className="bg-muted min-w-full"
        initial={false}
        animate={{ height: "auto" }}
        transition={{ duration: 0.3 }}
      >
        <div className="p-3">
          <AnimatePresence
            mode="wait"
            initial={false}
          >
            <motion.div
              key={isExpanded ? "expanded" : "collapsed"}
              initial={{ opacity: 0, y: 20 }}
              animate={{ opacity: 1, y: 0 }}
              exit={{ opacity: 0, y: -20 }}
              transition={{ duration: 0.2 }}
              style={{
                maxHeight: isExpanded ? "none" : "500px",
                overflow: "auto",
              }}
            >
              <EntryTable entries={shown} />
            </motion.div>
          </AnimatePresence>
        </div>
        {canToggle && (
          <motion.button
            onClick={() => setIsExpanded(!isExpanded)}
            className="border-border text-muted-foreground hover:bg-muted hover:text-foreground flex w-full cursor-pointer items-center justify-center border-t-[1px] py-2 transition-all duration-200 ease-in-out"
            initial={{ scale: 1 }}
            whileHover={{ scale: 1.02 }}
            whileTap={{ scale: 0.98 }}
          >
            {isExpanded ? <ChevronUp /> : <ChevronDown />}
          </motion.button>
        )}
      </motion.div>
    </div>
  );
}

function EntryTable({ entries }: { entries: (readonly [string, any])[] }) {
  return (
    <table className="divide-border min-w-full divide-y">
      <tbody className="divide-border divide-y">
        {entries.map(([key, value]) => (
          <tr key={key}>
            <td className="text-foreground px-4 py-2 text-sm font-medium whitespace-nowrap">
              {key}
            </td>
            <td className="text-muted-foreground px-4 py-2 text-sm">
              {renderValue(value)}
            </td>
          </tr>
        ))}
      </tbody>
    </table>
  );
}
