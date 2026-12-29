"use client";

import { Button } from "@/components/ui/button";
import { switchConnection, type Sys } from "@/lib/api/system";
import { whoLabel } from "@/lib/plain-words";
import { toast } from "sonner";
import { Badge, Card, Row } from "./shared";

export function BrowserSection({ sys }: { sys: Sys }) {
  return (
    <div>
      <Card title="代你登录网站">
        <Row
          k="代登录服务"
          v={
            <Badge
              ok={!!sys?.health?.loginagent}
              text={sys?.health?.loginagent ? "在线" : "离线"}
            />
          }
        />
        <Row
          k="原理"
          v="密码只在安全盒与登录页之间流动，助手永远看不到密码"
        />
        <Row
          k="验证方式"
          v="每次代登录都会留下一个核对码，可以和安全盒的记录对上"
        />
      </Card>
      <p className="text-muted-foreground text-sm">
        网站的账号密码由你自己在「安全存储」里填写，助手只能请代登录服务去填，
        自己看不到。
      </p>
    </div>
  );
}

const connLabel = (id: string) =>
  /^\w+-link$/.test(id) ? `和 ${id.replace(/-link$/, "")} 的连接` : id;

export function ConnectorsSection({
  sys,
  refresh,
}: {
  sys: Sys;
  refresh: () => void;
}) {
  const act = async (connection: string, action: "quarantine" | "restore") => {
    try {
      await switchConnection(connection, action);
      toast.success(
        `${connLabel(connection)}已${action === "quarantine" ? "断开" : "恢复"}`,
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
          k="助手后台"
          v={
            <Badge
              ok={!!sys?.health?.backend}
              text={sys?.health?.backend ? "在线" : "离线"}
            />
          }
        />
        <Row
          k="消息进出口"
          v={
            <Badge
              ok={!!sys?.health?.edge}
              text={sys?.health?.edge ? "在线" : "离线"}
            />
          }
        />
        <Row
          k="连接管理"
          v={
            <Badge
              ok={!!sys?.health?.controlPlane}
              text={sys?.health?.controlPlane ? "在线" : "离线"}
            />
          }
        />
        <Row
          k="VM"
          v={
            <Badge
              ok={!!sys?.health?.sandbox}
              text={sys?.health?.sandbox ? "在线" : "离线"}
            />
          }
        />
      </Card>
      <div className="mb-2 font-medium">和同伴助手的连接</div>
      {(sys?.connections ?? []).map((c: any) => (
        <Card key={c.id}>
          <div className="flex items-center justify-between">
            <span className="font-medium">{connLabel(c.id)}</span>
            <Badge
              ok={c.status === "active"}
              text={c.status === "active" ? "生效中" : "已断开"}
            />
          </div>
          <Row
            k="两头"
            v={c.peers.map(whoLabel).join(" ↔ ")}
          />
          <Row
            k="已发通行证"
            v={`${c.tickets_issued} 张`}
          />
          <div className="mt-2">
            {c.status === "active" ? (
              <Button
                size="sm"
                variant="outline"
                onClick={() => act(c.id, "quarantine")}
              >
                断开这条连接
              </Button>
            ) : (
              <Button
                size="sm"
                onClick={() => act(c.id, "restore")}
              >
                恢复连接
              </Button>
            )}
          </div>
        </Card>
      ))}
      <p className="text-muted-foreground text-sm">
        断开后，这位同伴助手的钥匙立刻作废，不能再收发消息；点「恢复连接」可以重新启用。
      </p>
    </div>
  );
}
