"use client";

import { useCallback, useEffect, useState } from "react";
import { Button } from "@/components/ui/button";
import { loadLevels, saveLevel, type Levels, type Sys } from "@/lib/api/system";
import {
  actionLabel,
  auditVerdict,
  levelLabel,
  whoLabel,
} from "@/lib/plain-words";
import { Trash2 } from "lucide-react";
import { toast } from "sonner";
import { Card, Row } from "./shared";

function ApprovalLevelsCard({ sys }: { sys: Sys }) {
  const [d, setD] = useState<Levels | null>(null);
  const [err, setErr] = useState(false);
  const load = useCallback(async () => {
    try {
      setD(await loadLevels());
      setErr(false);
    } catch {
      setErr(true);
    }
  }, []);
  useEffect(() => {
    load();
  }, [load, sys]);
  const save = async (subject: string, level: string | null) => {
    try {
      setD(await saveLevel(subject, level));
      toast.success("审批等级已保存，即时生效");
    } catch {
      toast.error("保存失败");
    }
  };
  const sel = (
    value: string,
    onChange: (v: string) => void,
    label: string,
    inherit?: string,
  ) => (
    <select
      aria-label={label}
      className="bg-background text-foreground rounded border px-2 py-1 text-sm"
      value={value}
      onChange={(e) => onChange(e.target.value)}
    >
      {inherit && <option value="">{inherit}</option>}
      {(d?.levels ?? []).map((l: string) => (
        <option
          key={l}
          value={l}
        >
          {levelLabel(l)}
        </option>
      ))}
    </select>
  );
  const live: string[] = d?.threadIds ?? [];
  const orphans = Object.keys(d?.overrides ?? {}).filter(
    (t) => !live.includes(t),
  );
  const row = (id: string, orphan = false) => {
    if (!d) return null;
    const own = d.overrides[id];
    return (
      <div
        key={id}
        className="flex items-center justify-between gap-2 py-1.5 text-sm"
        data-testid={`level-row-${id}`}
      >
        <span className="break-all">
          {id.slice(0, 8)}…
          {orphan && (
            <span className="text-muted-foreground"> （对话已删除）</span>
          )}
          {!own && (
            <span className="text-muted-foreground">
              {" "}
              跟随默认：{levelLabel(d.default)}
            </span>
          )}
        </span>
        <span className="flex items-center gap-1">
          {sel(
            own ?? "",
            (v) => save(`thread:${id}`, v || null),
            `对话 ${id.slice(0, 8)} 的审批等级`,
            `跟随默认（${levelLabel(d.default)}）`,
          )}
          {orphan && (
            <Button
              size="sm"
              variant="ghost"
              onClick={() => save(`thread:${id}`, null)}
              aria-label="清理该行"
            >
              <Trash2 className="h-4 w-4" />
            </Button>
          )}
        </span>
      </div>
    );
  };
  return (
    <Card title="审批等级">
      {err && <div className="text-sm">暂时读不到</div>}
      {d && (
        <>
          <Row
            k="默认等级"
            v={sel(d.default, (v) => save("default", v), "默认审批等级")}
          />
          <p className="text-muted-foreground my-2 text-xs">
            先看对话自己设的，没设就用默认的；另开的任务跟随派出它的那条对话。改完马上生效。
          </p>
          <div className="mb-1 text-sm font-medium">
            对话（{live.length}），其中单独设过的{" "}
            {live.filter((t) => d.overrides[t]).length} 条
          </div>
          {live.map((t) => row(t))}
          {orphans.length > 0 && (
            <>
              <div className="mt-2 mb-1 text-sm font-medium">
                已删除对话留下的设置（{orphans.length}）
              </div>
              {orphans.map((t) => row(t, true))}
            </>
          )}
        </>
      )}
    </Card>
  );
}

export function PermissionsSection({ sys }: { sys: Sys }) {
  const policy = sys?.policy ?? {};
  return (
    <div>
      <ApprovalLevelsCard sys={sys} />
      <p className="text-muted-foreground mb-3 text-sm">
        每个角色能做什么是固定好的，超出范围的当场拦下并记录。下面是现在的规定。
      </p>
      {Object.entries(policy).map(([caller, scope]: [string, any]) => (
        <Card
          key={caller}
          title={whoLabel(caller)}
        >
          <Row
            k="可用动作"
            v={
              (scope.allowed_actions ?? []).map(actionLabel).join("、") || "无"
            }
          />
          {scope.may_message && (
            <Row
              k="可发消息给"
              v={scope.may_message.map(whoLabel).join("、") || "无"}
            />
          )}
        </Card>
      ))}
      <div className="mb-2 font-medium">最近的检查记录</div>
      {(sys?.auditTail ?? []).map((a: any, i: number) => (
        <div
          key={i}
          className="py-1 text-sm"
        >
          <span className="text-muted-foreground">
            {new Date(a.ts * 1000).toLocaleTimeString()}
          </span>{" "}
          {whoLabel(a.caller)} · {actionLabel(a.action)} ·{" "}
          {auditVerdict(a.verdict)}
        </div>
      ))}
    </div>
  );
}
