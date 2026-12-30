"use client";

import { useCallback, useEffect, useState } from "react";
import { toast } from "sonner";
import { Button } from "@/components/ui/button";
import {
  checkHealth,
  loadConnector,
  newPairingCode,
  revokeConnector,
  type ConnectorInvoke,
  type ConnectorView,
} from "@/lib/api/connector";
import { Badge, Card, Row } from "./parts";

const REFRESH_MS = 4000;
const time = (iso: string) =>
  new Date(iso).toLocaleString("zh-CN", { hour12: false });

/** 把用户自己的 Mac 接进来：配对、撤销、最近跑过什么。没配对时，「本地电脑」那一端选不了。 */
export function LocalComputerSection() {
  const [view, setView] = useState<ConnectorView | null>(null);
  const [error, setError] = useState("");
  const load = useCallback(async () => {
    try {
      setView(await loadConnector());
      setError("");
    } catch (e) {
      setError((e as Error).message);
    }
  }, []);
  useEffect(() => {
    void load();
    const timer = setInterval(() => void load(), REFRESH_MS);
    return () => clearInterval(timer);
  }, [load]);

  if (!view)
    return (
      <p className="text-muted-foreground text-sm">
        {error ? `暂时读不到：${error}` : "读取中…"}
      </p>
    );
  return (
    <div data-testid="local-computer">
      <p className="text-muted-foreground mb-3 text-sm">
        接上之后，可以让某条对话的命令在你自己的 Mac
        上跑。每条新命令都会先问你，而且用的是单独的低权限账号，看不到你的个人文件夹。
      </p>
      {view.node ? (
        <PairedCard
          view={view}
          reload={load}
        />
      ) : (
        <PairingCard />
      )}
      <InvokesCard invokes={view.invokes} />
      <AuditCard audit={view.audit} />
    </div>
  );
}

function PairingCard() {
  const [code, setCode] = useState<{ code: string; minutes: number } | null>(
    null,
  );
  const create = async () => {
    try {
      setCode(await newPairingCode());
    } catch (e) {
      toast.error((e as Error).message);
    }
  };
  return (
    <Card title="还没有配对">
      <p className="text-muted-foreground mb-2 text-sm">
        在 Mac 上运行连接器的配对命令，再把下面的配对码贴给它。
      </p>
      {code && (
        <p className="mb-2 text-sm">
          <span
            data-testid="pairing-code"
            className="font-mono text-lg tracking-widest"
          >
            {code.code}
          </span>
          <br />
          {code.minutes} 分钟内有效，只能用一次。别发给任何人。
        </p>
      )}
      <Button
        size="sm"
        onClick={() => void create()}
      >
        {code ? "重新生成" : "生成配对码"}
      </Button>
    </Card>
  );
}

function PairedCard({
  view,
  reload,
}: {
  view: ConnectorView;
  reload: () => Promise<void>;
}) {
  const [health, setHealth] = useState("");
  const node = view.node!;
  const revoke = async () => {
    try {
      await revokeConnector();
      toast.success("已撤销，这台电脑不能再跑命令");
    } catch (e) {
      toast.error((e as Error).message);
    }
    await reload();
  };
  const check = async () => {
    setHealth("正在问…");
    try {
      const h = await checkHealth();
      const hours = h.uptime_s === null ? "?" : Math.round(h.uptime_s / 3600);
      setHealth(
        `macOS ${h.os_version}，开机 ${hours} 小时，硬盘剩 ${h.disk_gb.free} GB，跑命令的账号是 ${h.account}`,
      );
    } catch (e) {
      setHealth((e as Error).message);
    }
  };
  return (
    <Card>
      <div className="flex items-center justify-between gap-2">
        <span className="font-medium">{node.name}</span>
        <Badge
          ok={!view.reason}
          text={view.reason ? "用不了" : "在线"}
        />
      </div>
      {view.reason && <p className="text-danger text-sm">{view.reason}</p>}
      <Row
        label="配对时间"
        value={time(node.paired_at)}
      />
      <Row
        label="最近一次联系"
        value={node.last_seen ? time(node.last_seen) : "还没有"}
      />
      {health && (
        <Row
          label="状况"
          value={health}
        />
      )}
      <div className="mt-2 flex gap-2">
        <Button
          size="sm"
          variant="outline"
          disabled={!!view.reason}
          onClick={() => void check()}
        >
          看看状况
        </Button>
        <Button
          size="sm"
          variant="outline"
          onClick={() => void revoke()}
        >
          撤销配对
        </Button>
      </div>
      <PairedHints />
    </Card>
  );
}

function PairedHints() {
  return (
    <div className="text-muted-foreground mt-2 space-y-1 text-xs">
      <p>
        撤销马上生效：还没开始的命令取消，正在跑的叫停。再用要重新配对。
      </p>
      <p>
        想让它在登录 Mac 后自己上线，在项目文件夹里运行一次：
        <br />
        <code className="break-all">
          /usr/bin/python3 connector/hatch_connector.py autostart on
        </code>
      </p>
    </div>
  );
}

const STATUS = {
  sent: "已发出",
  started: "已开始",
  done: "已结束",
  unknown: "结果不明",
};
const COMMAND: Record<string, string> = {
  "file.read": "读文件",
  "file.write": "写文件",
  "device.health": "看电脑状况",
};

function InvokesCard({ invokes }: { invokes: ConnectorInvoke[] }) {
  return (
    <Card title="最近的命令">
      {!invokes.length && (
        <p className="text-muted-foreground text-sm">还没有</p>
      )}
      {invokes.map((x) => (
        <div
          key={x.id}
          className="border-border border-b py-1.5 last:border-0"
        >
          <div className="flex items-center justify-between gap-2">
            <span className="font-mono text-xs break-all">
              {x.detail ?? COMMAND[x.command] ?? x.command}
            </span>
            <span className="shrink-0">
              <Badge
                ok={x.status !== "unknown" && x.ok !== false}
                text={
                  x.status === "done" && !x.ok ? "没有执行成" : STATUS[x.status]
                }
              />
            </span>
          </div>
          <p className="text-muted-foreground text-[11px]">
            {time(x.at)}
            {x.error && ` · ${x.error}`}
          </p>
        </div>
      ))}
    </Card>
  );
}

const EVENT: Record<string, string> = {
  code_created: "生成了配对码",
  paired: "配对成功",
  pair_refused: "配对被拒",
  registered: "连接器上线",
  revoked: "撤销了配对",
  sent: "发出命令",
  started: "核对通过，开始跑",
  refused: "核对没过，没有跑",
  finished: "收到结果",
  cancelled: "没有开始，已取消",
  unknown: "结果不明",
  late_result: "结果来晚了，状态不改",
};

function AuditCard({ audit }: { audit: ConnectorView["audit"] }) {
  return (
    <Card title="记录">
      {!audit.length && <p className="text-muted-foreground text-sm">还没有</p>}
      {audit.map((x, i) => (
        <Row
          key={i}
          label={time(x.at)}
          value={EVENT[x.event] ?? x.event}
        />
      ))}
    </Card>
  );
}
