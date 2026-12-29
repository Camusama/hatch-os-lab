"use client";

import type { Sys } from "@/lib/api/system";
import { serviceLabel } from "@/lib/plain-words";
import { Badge, Card, LogViewer, Row } from "./parts";

const CONTAINER_STATE: Record<string, string> = {
  running: "运行中",
  exited: "已停止",
  paused: "已暂停",
  restarting: "重启中",
  created: "未启动",
};

/** docker 的 "Up 18 hours (healthy)" → 「已运行 18 小时」；认不出的原样显示 */
const containerStatus = (s: string) => {
  const m =
    /^(Up|Exited \(\d+\)) (?:about |About )?(an?|\d+|Less than a) (second|minute|hour|day|week|month)s?( ago)?/.exec(
      s ?? "",
    );
  if (!m) return s;
  const unit = {
    second: "秒",
    minute: "分钟",
    hour: "小时",
    day: "天",
    week: "周",
    month: "个月",
  }[m[3]];
  const n = /^\d+$/.test(m[2])
    ? m[2]
    : m[2].startsWith("Less")
      ? "不到 1"
      : "1";
  return m[1] === "Up" ? `已运行 ${n} ${unit}` : `${n} ${unit}前停止`;
};

export function DevicesSection({ sys }: { sys: Sys }) {
  return (
    <div>
      <p className="text-muted-foreground mb-3 text-sm">
        下面这些服务都跑在你自己的电脑上，助手后台和网页界面也是。
      </p>
      <Card title="主要程序的日志">
        <Row
          label="助手后台"
          value={<LogViewer source="backend" />}
        />
        <Row
          label="网页界面"
          value={<LogViewer source="frontend" />}
        />
        <Row
          label="外网访问通道"
          value={<LogViewer source="tunnel" />}
        />
      </Card>
      {sys && !sys.containers && (
        <p className="text-muted-foreground text-sm">暂时读不到服务列表</p>
      )}
      {(sys?.containers ?? []).map((c: any) => (
        <Card key={c.name}>
          <div className="flex items-center justify-between">
            <span
              className="font-medium"
              title={c.name}
            >
              {serviceLabel(c.service)}
            </span>
            <Badge
              ok={c.state === "running"}
              text={CONTAINER_STATE[c.state] ?? c.state}
            />
          </div>
          <Row
            label="状态"
            value={containerStatus(c.status)}
          />
          <LogViewer source={c.name} />
        </Card>
      ))}
    </div>
  );
}
