"use client";

import { Button } from "@/components/ui/button";
import { LogOut } from "lucide-react";
import { toast } from "sonner";
import { Card, Row } from "./shared";

export function WalletSection() {
  return (
    <div>
      <Card title="代付规矩（你 2026-12-09 定的）">
        <p className="text-sm">
          付款前先让我选卡。不设默认卡，先列可选卡、你选定后再付；
          所给卡与你的选择不符时停下说明，不得悄悄替换。Shop Pay 已断开。
        </p>
      </Card>
      <Card title="三卡分工（无卡号，只记分工）">
        <Row
          k="Amex BCE"
          v="网购 / 超市 / 加油 3%"
        />
        <Row
          k="Freedom Unlimited"
          v="餐厅 / 药店 3%，兜底 1.5%，Costco 只能刷它"
        />
        <Row
          k="Choice Rewards"
          v="出国卡，无境外交易费"
        />
      </Card>
      <p className="text-muted-foreground text-sm">
        这里不会真的付款，只记着你定的规矩。
      </p>
    </div>
  );
}

export function HelpSection() {
  const links: [string, string][] = [
    ["Camusama/hatch-os-lab", "https://github.com/Camusama/hatch-os-lab"],
    ["Camusama/agent-backend", "https://github.com/Camusama/agent-backend"],
    ["Camusama/agent-chat-ui", "https://github.com/Camusama/agent-chat-ui"],
  ];
  return (
    <div>
      <Card title="关于这个项目">
        {links.map(([label, url]) => (
          <Row
            key={url}
            k={label}
            v={
              <a
                className="text-brand underline"
                href={url}
                target="_blank"
                rel="noreferrer"
              >
                打开仓库
              </a>
            }
          />
        ))}
        <Row
          k="路线图"
          v="代码仓库 docs/replication-roadmap.md"
        />
        <Row
          k="架构说明"
          v="agent-backend/docs/ARCHITECTURE.md"
        />
        <Row
          k="蓝本"
          v="Meta《How We Built Muse Network》"
        />
      </Card>
    </div>
  );
}

export function SignoutSection({ close }: { close: () => void }) {
  const out = () => {
    for (const k of [
      "replica-lang",
      "replica-appearance",
      "replica-assistant-name",
    ])
      localStorage.removeItem(k);
    toast.success("这个浏览器里的偏好已清除");
    close();
  };
  return (
    <div>
      <p className="text-muted-foreground mb-3 text-sm">
        这里的“退出”只清掉这个浏览器里存的偏好，不会退出登录。
      </p>
      <Button
        variant="outline"
        onClick={out}
      >
        <LogOut className="mr-1 h-4 w-4" />
        清除这个浏览器里的偏好
      </Button>
    </div>
  );
}
