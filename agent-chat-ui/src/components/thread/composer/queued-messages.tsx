import { XIcon } from "lucide-react";
import { getContentString } from "@/components/thread/messages/message-content";
import type { QueuedMessage } from "@/lib/api/hub";

/** 助手还在回复、或停着等你批准时发的消息：排在后端，刷新不会丢，轮到前都能取消。 */
export function QueuedMessages({
  queued,
  onCancel,
}: {
  queued: QueuedMessage[];
  onCancel: (item: QueuedMessage) => void;
}) {
  if (queued.length === 0) return null;
  return (
    <div
      data-testid="queued-messages"
      className="text-ink-secondary space-y-1 px-3 pt-1.5 pb-1 text-[13px]"
    >
      {queued.map((item) => (
        <div key={item.id} className="flex items-center gap-2">
          <span className="bg-ink/[0.07] shrink-0 rounded-full px-2 py-0.5 text-[11px]">
            排队中
          </span>
          <span className="min-w-0 flex-1 truncate">
            {getContentString(item.content)}
          </span>
          <button
            type="button"
            aria-label="取消这条排队消息"
            title="取消这条排队消息"
            className="hover:text-ink shrink-0"
            onClick={() => onCancel(item)}
          >
            <XIcon className="size-3.5" />
          </button>
        </div>
      ))}
    </div>
  );
}
