"use client";

import { Button } from "@/components/ui/button";
import { deleteConversation } from "@/lib/api/hub";
import type { Sys } from "@/lib/api/system";
import { useHub } from "@/providers/hub";
import { Download, Trash2 } from "lucide-react";
import { toast } from "sonner";
import { Card, Row } from "./parts";

/** 这几种不能在这里单独删 */
const KEPT: Record<string, string> = {
  main: "主对话",
  routine: "定时任务的对话",
  sub: "另开的任务",
};
const WHY_KEPT: Record<string, string> = {
  main: "不能删除",
  routine: "由定时任务使用",
  sub: "随派出它的对话一起删",
};

export function ConversationDataSection({
  sys,
  refresh,
}: {
  sys: Sys;
  refresh: () => void;
}) {
  const { refreshConversations } = useHub();
  const remove = async (id: string) => {
    try {
      const existed = await deleteConversation(id);
      toast.success(existed ? "对话已删除" : "这条对话已经不在了");
      refresh();
      await refreshConversations(); // 左侧列表跟着更新
    } catch (e) {
      toast.error("删除失败", { description: (e as Error).message });
    }
  };
  return (
    <div>
      <Card title="对话数据">
        <Row
          label="自动保存的对话进度"
          value={
            sys?.checkpointCount != null
              ? `${sys.checkpointCount} 份，重启不丢`
              : "暂时读不到"
          }
        />
        <Button
          size="sm"
          variant="outline"
          onClick={() => downloadList(sys?.threads ?? [])}
        >
          <Download className="mr-1 h-3.5 w-3.5" />
          导出对话清单
        </Button>
      </Card>
      <div className="mb-2 font-medium">
        对话（{sys?.threads?.length ?? 0}）
      </div>
      {(sys?.threads ?? []).map((t: any) => (
        <ConversationRow
          key={t.id}
          conversation={t}
          onRemove={() => remove(t.id)}
        />
      ))}
    </div>
  );
}

function ConversationRow({
  conversation,
  onRemove,
}: {
  conversation: any;
  onRemove: () => void;
}) {
  return (
    <div className="flex items-center justify-between py-1.5 text-sm">
      <span className="break-all">
        {conversation.title || KEPT[conversation.kind] || "没有登记的对话"}{" "}
        <span className="text-muted-foreground">
          {conversation.id.slice(0, 8)}…
        </span>{" "}
        <span className="text-muted-foreground">
          {conversation.updatedAt
            ? new Date(conversation.updatedAt).toLocaleString()
            : ""}
        </span>
      </span>
      {conversation.kind in KEPT ? (
        <span className="text-muted-foreground shrink-0 text-xs">
          {WHY_KEPT[conversation.kind]}
        </span>
      ) : (
        <Button
          size="sm"
          variant="ghost"
          onClick={onRemove}
          aria-label="删除对话"
        >
          <Trash2 className="h-4 w-4" />
        </Button>
      )}
    </div>
  );
}

function downloadList(conversations: unknown[]) {
  const blob = new Blob([JSON.stringify(conversations, null, 2)], {
    type: "application/json",
  });
  const link = document.createElement("a");
  link.href = URL.createObjectURL(blob);
  link.download = "threads-export.json";
  link.click();
  URL.revokeObjectURL(link.href);
}
