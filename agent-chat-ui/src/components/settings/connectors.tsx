"use client";

import { Button } from "@/components/ui/button";
import { switchConnection, type Sys } from "@/lib/api/system";
import { whoLabel } from "@/lib/plain-words";
import { toast } from "sonner";
import { Badge, Card, OnlineBadge, Row } from "./parts";

type SwitchAction = "quarantine" | "restore";

/** 后台给连接起名 bob-link 这样的编号 */
const connectionLabel = (id: string) =>
  /^\w+-link$/.test(id) ? `和 ${id.replace(/-link$/, "")} 的连接` : id;

export function ConnectorsSection({
  sys,
  refresh,
}: {
  sys: Sys;
  refresh: () => void;
}) {
  const switchTo = async (connection: string, action: SwitchAction) => {
    try {
      await switchConnection(connection, action);
      toast.success(
        `${connectionLabel(connection)}已${action === "quarantine" ? "断开" : "恢复"}`,
      );
      refresh();
    } catch {
      toast.error("操作失败");
    }
  };
  return (
    <div>
      <Card title="各项服务是否正常">
        <Row
          label="助手后台"
          value={<OnlineBadge ok={!!sys?.health?.backend} />}
        />
        <Row
          label="消息进出口"
          value={<OnlineBadge ok={!!sys?.health?.edge} />}
        />
        <Row
          label="连接管理"
          value={<OnlineBadge ok={!!sys?.health?.controlPlane} />}
        />
        <Row
          label="VM"
          value={<OnlineBadge ok={!!sys?.health?.sandbox} />}
        />
      </Card>
      <div className="mb-2 font-medium">和同伴助手的连接</div>
      {(sys?.connections ?? []).map((c: any) => (
        <ConnectionCard
          key={c.id}
          connection={c}
          onSwitch={(action) => switchTo(c.id, action)}
        />
      ))}
      <p className="text-muted-foreground text-sm">
        断开后，这位同伴助手的钥匙立刻作废，不能再收发消息；点「恢复连接」可以重新启用。
      </p>
    </div>
  );
}

function ConnectionCard({
  connection,
  onSwitch,
}: {
  connection: any;
  onSwitch: (action: SwitchAction) => void;
}) {
  const active = connection.status === "active";
  return (
    <Card>
      <div className="flex items-center justify-between">
        <span className="font-medium">{connectionLabel(connection.id)}</span>
        <Badge
          ok={active}
          text={active ? "生效中" : "已断开"}
        />
      </div>
      <Row
        label="两头"
        value={connection.peers.map(whoLabel).join(" ↔ ")}
      />
      <Row
        label="已发通行证"
        value={`${connection.tickets_issued} 张`}
      />
      <div className="mt-2">
        {active ? (
          <Button
            size="sm"
            variant="outline"
            onClick={() => onSwitch("quarantine")}
          >
            断开这条连接
          </Button>
        ) : (
          <Button
            size="sm"
            onClick={() => onSwitch("restore")}
          >
            恢复连接
          </Button>
        )}
      </div>
    </Card>
  );
}
