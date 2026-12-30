"use client";

import { useEffect, useState } from "react";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import {
  changeConnection,
  type Connection,
  type ConnectionAction,
  type Sys,
} from "@/lib/api/system";
import { whoLabel } from "@/lib/plain-words";
import { toast } from "sonner";
import { Badge, Card, OnlineBadge, Row } from "./parts";

const WAITING_REFRESH_MS = 4000;

type Act = (action: ConnectionAction, code?: string) => Promise<void>;

/** 后台给连接起名 bob-link 这样的编号 */
const connectionLabel = (id: string) =>
  /^\w+-link$/.test(id) ? `和 ${id.replace(/-link$/, "")} 的连接` : id;

const STATUS: Record<Connection["status"], string> = {
  none: "还没连过",
  invited: "已邀请，等对方接受",
  pending: "等双方核对",
  active: "生效中",
  quarantined: "已断开",
  ended: "已结束",
};
const DONE: Record<ConnectionAction, string> = {
  invite: "的邀请已生成",
  confirm: "：你这边已确认",
  end: "已结束",
  quarantine: "已断开",
  restore: "已恢复",
};
const END_REASON: Record<string, string> = {
  ended_by_inviter: "你结束的",
  ended_by_invitee: "对方结束的",
  invite_expired: "邀请过期，没有激活",
  code_mismatch: "核对码连续对不上，自动作废",
};

export function ConnectorsSection({
  sys,
  refresh,
}: {
  sys: Sys;
  refresh: () => void;
}) {
  const connections = (sys?.connections ?? []) as Connection[];
  // 对方接受、确认都不经过这个页面，等的时候得自己去看
  const waiting = connections.some(
    (c) => c.status === "invited" || c.status === "pending",
  );
  useEffect(() => {
    if (!waiting) return;
    const timer = setInterval(refresh, WAITING_REFRESH_MS);
    return () => clearInterval(timer);
  }, [waiting, refresh]);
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
      {connections.map((c) => (
        <ConnectionCard
          key={c.id}
          connection={c}
          refresh={refresh}
        />
      ))}
      <p className="text-muted-foreground text-sm">
        断开是暂停：钥匙立刻不能用，点「恢复连接」接着用原来的。结束是彻底了断：要再连，得重新邀请、重新核对，以前的通行证全部作废。
      </p>
    </div>
  );
}

function ConnectionCard({
  connection: c,
  refresh,
}: {
  connection: Connection;
  refresh: () => void;
}) {
  // 邀请串后台只给一次，不存；关掉设置页就看不到了
  const [invite, setInvite] = useState<string | null>(null);
  const act: Act = async (action, code) => {
    try {
      const after = await changeConnection(c, action, code);
      setInvite(after.invite ?? null);
      toast.success(
        action === "confirm" && after.status === "active"
          ? `${connectionLabel(c.id)}已激活`
          : `${connectionLabel(c.id)}${DONE[action]}`,
      );
    } catch (e) {
      toast.error(e instanceof Error ? e.message : "操作失败");
    }
    refresh();
  };
  return (
    <Card>
      <div className="flex items-center justify-between">
        <span className="font-medium">{connectionLabel(c.id)}</span>
        <Badge
          ok={c.status === "active"}
          text={STATUS[c.status] ?? c.status}
        />
      </div>
      <Row
        label="两头"
        value={c.peers.map(whoLabel).join(" ↔ ")}
      />
      {c.generation > 0 && (
        <Row
          label="第几次连接"
          value={`第 ${c.generation} 次`}
        />
      )}
      {c.status === "ended" && c.end_reason && (
        <Row
          label="怎么结束的"
          value={END_REASON[c.end_reason] ?? c.end_reason}
        />
      )}
      {c.expires_at && (
        <Row
          label="邀请有效到"
          value={new Date(c.expires_at * 1000).toLocaleString("zh-CN")}
        />
      )}
      {(c.status === "active" || c.status === "quarantined") && (
        <Row
          label="已发通行证"
          value={`${c.tickets_issued} 张`}
        />
      )}
      {c.status === "invited" && invite && <InviteText text={invite} />}
      {c.status === "pending" && (
        <CodeCheck
          connection={c}
          act={act}
        />
      )}
      <Actions
        status={c.status}
        act={act}
      />
    </Card>
  );
}

function InviteText({ text }: { text: string }) {
  const copy = () =>
    navigator.clipboard.writeText(text).then(
      () => toast.success("已复制"),
      () => toast.error("没复制成，请手动选中复制"),
    );
  return (
    <div className="mt-2 text-sm">
      <p className="text-muted-foreground mb-1">
        把这串邀请交给对方，只能用一次。它只在这里显示一次，没存下来就结束这次邀请、重新发。
      </p>
      <code className="bg-background block max-h-24 overflow-y-auto rounded p-2 text-xs break-all">
        {text}
      </code>
      <Button
        size="sm"
        variant="outline"
        className="mt-2"
        onClick={copy}
      >
        复制邀请
      </Button>
    </div>
  );
}

/** 两边各看各的核对码，念给对方听；填的是对方念来的那串 */
function CodeCheck({ connection, act }: { connection: Connection; act: Act }) {
  const [heard, setHeard] = useState("");
  const mine = connection.confirmed?.includes("inviter");
  const theirs = connection.confirmed?.includes("invitee");
  return (
    <div className="mt-2 text-sm">
      <Row
        label="我这边的核对码"
        value={<span className="font-mono text-base">{connection.code}</span>}
      />
      <Row
        label="确认情况"
        value={`你${mine ? "已确认" : "还没确认"}，对方${theirs ? "已确认" : "还没确认"}`}
      />
      {!mine && (
        <form
          className="mt-2 flex gap-2"
          onSubmit={(e) => {
            e.preventDefault();
            void act("confirm", heard);
          }}
        >
          <Input
            value={heard}
            onChange={(e) => setHeard(e.target.value)}
            placeholder="填对方念给你的核对码"
            aria-label="对方念给你的核对码"
            inputMode="numeric"
          />
          <Button
            size="sm"
            type="submit"
            disabled={heard.replace(/\D/g, "").length !== 6}
          >
            核对并确认
          </Button>
        </form>
      )}
      <p className="text-muted-foreground mt-2">
        两边的码应当一模一样。不一样说明中间有人动过手脚，不要确认。
      </p>
    </div>
  );
}

function Actions({ status, act }: { status: Connection["status"]; act: Act }) {
  const [asking, setAsking] = useState(false);
  if (status === "none" || status === "ended")
    return (
      <Button
        size="sm"
        className="mt-2"
        onClick={() => act("invite")}
      >
        {status === "none" ? "邀请" : "重新邀请"}
      </Button>
    );
  if (asking)
    return (
      <div className="mt-2 text-sm">
        <p className="mb-2">结束后要重新邀请、重新核对，才能再连上。</p>
        <div className="flex gap-2">
          <Button
            size="sm"
            variant="destructive"
            onClick={() => {
              setAsking(false);
              void act("end");
            }}
          >
            确定结束
          </Button>
          <Button
            size="sm"
            variant="outline"
            onClick={() => setAsking(false)}
          >
            先不结束
          </Button>
        </div>
      </div>
    );
  const live = status === "active" || status === "quarantined";
  return (
    <div className="mt-2 flex gap-2">
      {status === "active" && (
        <Button
          size="sm"
          variant="outline"
          onClick={() => act("quarantine")}
        >
          断开这条连接
        </Button>
      )}
      {status === "quarantined" && (
        <Button
          size="sm"
          onClick={() => act("restore")}
        >
          恢复连接
        </Button>
      )}
      <Button
        size="sm"
        variant="outline"
        onClick={() => (live ? setAsking(true) : void act("end"))}
      >
        {live ? "结束连接" : "取消邀请"}
      </Button>
    </div>
  );
}
