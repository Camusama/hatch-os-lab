"use client";

import { useCallback, useEffect, useState } from "react";
import { toast } from "sonner";
import { Button } from "@/components/ui/button";
import {
  loadApprovals,
  revokeApproval,
  type StandingApproval,
  type Sys,
} from "@/lib/api/system";
import { approvalContent, placeLabel } from "@/lib/approval-words";
import { toolLabel } from "@/lib/plain-words";
import { Card } from "./parts";

/** 你批过「以后都允许」「本对话内」、现在还有效的，可以撤销。 */
export function StandingApprovalsCard({ sys }: { sys: Sys }) {
  const [items, setItems] = useState<StandingApproval[] | null>(null);
  const [failed, setFailed] = useState(false);
  const load = useCallback(async () => {
    try {
      setItems(await loadApprovals());
      setFailed(false);
    } catch {
      setFailed(true);
    }
  }, []);
  // sys 变了 = 用户点了「刷新状态」
  useEffect(() => {
    load();
  }, [load, sys]);
  const revoke = async (id: number) => {
    try {
      await revokeApproval(id);
      toast.success("已撤销，下次会重新问你");
    } catch {
      toast.error("没有撤销成，请刷新后再试");
    }
    await load();
  };
  const always = items?.filter((x) => x.scope === "always") ?? [];
  const inThread = items?.filter((x) => x.scope === "thread") ?? [];
  return (
    <Card title="已经允许、不再问你的">
      {failed && <div className="text-sm">暂时读不到</div>}
      {items && (
        <div data-testid="standing-approvals">
          <Group
            title="以后都允许"
            items={always}
            onRevoke={revoke}
          />
          <Group
            title="只在某条对话内"
            items={inThread}
            onRevoke={revoke}
          />
        </div>
      )}
      <p className="text-muted-foreground mt-2 text-xs">
        撤销马上生效。直接在你的 Mac 上跑的命令不能选「以后都允许」。
      </p>
    </Card>
  );
}

function Group({
  title,
  items,
  onRevoke,
}: {
  title: string;
  items: StandingApproval[];
  onRevoke: (id: number) => void;
}) {
  return (
    <>
      <div className="mt-1 mb-1 text-sm font-medium">
        {title}（{items.length}）
      </div>
      {items.map((x) => (
        <div
          key={x.id}
          data-testid={`approval-${x.id}`}
          className="border-border/50 flex items-start justify-between gap-3 border-b py-2 text-sm last:border-0"
        >
          <div className="min-w-0">
            <div className="font-mono break-all">
              {approvalContent(x.action, x.content)}
            </div>
            <div className="text-muted-foreground text-xs">
              {toolLabel(x.action)}
              {x.place && ` · ${placeLabel(x.place)}`}
              {x.scope === "thread" &&
                ` · 对话「${x.conversation ?? "已删除"}」`}
              {` · ${new Date(x.created_at).toLocaleString("zh-CN")} 批准`}
            </div>
          </div>
          <Button
            size="sm"
            variant="outline"
            onClick={() => onRevoke(x.id)}
          >
            撤销
          </Button>
        </div>
      ))}
    </>
  );
}
