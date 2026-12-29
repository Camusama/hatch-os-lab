"use client";

import type { Sys } from "@/lib/api/system";
import { whoLabel } from "@/lib/plain-words";
import { Card, Row } from "./parts";

export function ChannelsSection({ sys }: { sys: Sys }) {
  return (
    <div>
      <Card title="你的收件箱">
        <Row
          label="总消息"
          value={sys ? `${sys.inbox.total} 条` : "…"}
        />
        {Object.entries(sys?.inbox?.byFrom ?? {}).map(([f, n]: any) => (
          <Row
            key={f}
            label={`来自 ${whoLabel(f)}`}
            value={`${n} 条`}
          />
        ))}
      </Card>
      {(["bob", "alice"] as const).map((p) => (
        <Card
          key={p}
          title={`${p} 的信箱（同伴助手之间的消息）`}
        >
          <Row
            label="收到"
            value={`${sys?.received?.[p]?.length ?? 0} 条`}
          />
          {(sys?.received?.[p] ?? []).slice(-3).map((m: any, i: number) => (
            <Row
              key={i}
              label={`来自 ${whoLabel(m.from)}`}
              value={`${m.payload}（${m.proof_ok ? "已确认是本人发的" : "没有确认是谁发的"}）`}
            />
          ))}
        </Card>
      ))}
      <p className="text-muted-foreground text-sm">
        同伴助手之间不直接联系：每条消息都经过统一的进出口，盖章后由收的一方核对。
      </p>
    </div>
  );
}
