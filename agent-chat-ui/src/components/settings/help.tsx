"use client";

import { Card, Row } from "./parts";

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
            label={label}
            value={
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
          label="路线图"
          value="代码仓库 docs/replication-roadmap.md"
        />
        <Row
          label="架构说明"
          value="agent-backend/docs/ARCHITECTURE.md"
        />
        <Row
          label="蓝本"
          value="Meta《How We Built Muse Network》"
        />
      </Card>
    </div>
  );
}
