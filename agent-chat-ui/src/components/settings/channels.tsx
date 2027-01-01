"use client";

import { useEffect, useState } from "react";
import { loadOutsideMail, type Mail, type Sys } from "@/lib/api/system";
import type { Which } from "@/lib/api/vault";
import { whoLabel } from "@/lib/plain-words";
import { Card, Row } from "./parts";
import { WhichHatchOS } from "./which-hatchos";

/** Sprites 那台里的信箱：选到它才去取，会叫醒那台机器 */
function useOutsideMail(wanted: boolean) {
  const [mail, setMail] = useState<Mail | null>(null);
  const [error, setError] = useState<string | null>(null);
  useEffect(() => {
    if (!wanted) return;
    let left = false;
    loadOutsideMail()
      .then((m) => !left && (setMail(m), setError(null)))
      .catch((e) => !left && setError((e as Error).message));
    return () => {
      left = true;
    };
  }, [wanted]);
  return { mail, error };
}

export function ChannelsSection({ sys }: { sys: Sys }) {
  const [which, setWhich] = useState<Which>("hatch_cloud");
  const outside = useOutsideMail(which === "hatch_cloud");
  const mail: Mail | null = which === "hatch_cloud" ? outside.mail : sys;
  return (
    <div>
      <WhichHatchOS
        which={which}
        onPick={setWhich}
      />
      {which === "hatch_cloud" && outside.error && (
        <p className="text-danger mb-3 text-sm">{outside.error}</p>
      )}
      <Card title="你的收件箱">
        <Row
          label="总消息"
          value={mail?.inbox ? `${mail.inbox.total} 条` : "…"}
        />
        {Object.entries(mail?.inbox?.byFrom ?? {}).map(([from, n]) => (
          <Row
            key={from}
            label={`来自 ${whoLabel(from)}`}
            value={`${n} 条`}
          />
        ))}
        <Letters letters={mail?.inbox?.latest} />
      </Card>
      {(["bob", "alice"] as const).map((p) => (
        <Card
          key={p}
          title={`${p} 的信箱（同伴助手之间的消息）`}
        >
          <Row
            label="收到"
            value={`${mail?.received?.[p]?.length ?? 0} 条`}
          />
          <Letters letters={mail?.received?.[p]} />
        </Card>
      ))}
      <p className="text-muted-foreground text-sm">
        同伴助手之间不直接联系：每条消息都经过统一的进出口，盖章后由收的一方核对。
      </p>
    </div>
  );
}

/** 最近三条 */
function Letters({ letters }: { letters?: Mail["received"]["bob"] }) {
  return (letters ?? []).slice(-3).map((m, i) => (
    <Row
      key={i}
      label={`来自 ${whoLabel(m.from)}`}
      value={`${m.payload}（${m.proof_ok ? "已确认是本人发的" : "没有确认是谁发的"}）`}
    />
  ));
}
