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
import { Card, Row } from "./parts";
import { StandingApprovalsCard } from "./standing-approvals";

function LevelSelect({
  label,
  value,
  levels,
  inheritLabel,
  onChange,
}: {
  label: string;
  value: string;
  levels: string[];
  /** 给了才有「跟随默认」这一项，选它时 onChange 收到空串 */
  inheritLabel?: string;
  onChange: (level: string) => void;
}) {
  return (
    <select
      aria-label={label}
      className="bg-background text-foreground rounded border px-2 py-1 text-sm"
      value={value}
      onChange={(e) => onChange(e.target.value)}
    >
      {inheritLabel && <option value="">{inheritLabel}</option>}
      {levels.map((level) => (
        <option
          key={level}
          value={level}
        >
          {levelLabel(level)}
        </option>
      ))}
    </select>
  );
}

function ConversationLevelRow({
  id,
  config,
  deleted = false,
  onSave,
}: {
  id: string;
  config: Levels;
  /** 对话已经删了，只剩这行设置 */
  deleted?: boolean;
  onSave: (level: string | null) => void;
}) {
  const own = config.overrides[id];
  const inherited = `跟随默认（${levelLabel(config.default)}）`;
  return (
    <div
      className="flex items-center justify-between gap-2 py-1.5 text-sm"
      data-testid={`level-row-${id}`}
    >
      <span className="break-all">
        {id.slice(0, 8)}…
        {deleted && (
          <span className="text-muted-foreground"> （对话已删除）</span>
        )}
        {!own && (
          <span className="text-muted-foreground">
            {" "}
            跟随默认：{levelLabel(config.default)}
          </span>
        )}
      </span>
      <span className="flex items-center gap-1">
        <LevelSelect
          label={`对话 ${id.slice(0, 8)} 的审批等级`}
          value={own ?? ""}
          levels={config.levels}
          inheritLabel={inherited}
          onChange={(level) => onSave(level || null)}
        />
        {deleted && (
          <Button
            size="sm"
            variant="ghost"
            onClick={() => onSave(null)}
            aria-label="清理该行"
          >
            <Trash2 className="h-4 w-4" />
          </Button>
        )}
      </span>
    </div>
  );
}

function ApprovalLevelsCard({ sys }: { sys: Sys }) {
  const [config, setConfig] = useState<Levels | null>(null);
  const [failed, setFailed] = useState(false);
  const load = useCallback(async () => {
    try {
      setConfig(await loadLevels());
      setFailed(false);
    } catch {
      setFailed(true);
    }
  }, []);
  // sys 变了 = 用户点了「刷新状态」，这里一起重取
  useEffect(() => {
    load();
  }, [load, sys]);
  const save = async (subject: string, level: string | null) => {
    try {
      setConfig(await saveLevel(subject, level));
      toast.success("审批等级已保存，即时生效");
    } catch {
      toast.error("保存失败");
    }
  };
  return (
    <Card title="审批等级">
      {failed && <div className="text-sm">暂时读不到</div>}
      {config && (
        <LevelsForm
          config={config}
          save={save}
        />
      )}
    </Card>
  );
}

function LevelsForm({
  config,
  save,
}: {
  config: Levels;
  save: (subject: string, level: string | null) => void;
}) {
  const conversations = config.threadIds;
  const deleted = Object.keys(config.overrides).filter(
    (id) => !conversations.includes(id),
  );
  const customized = conversations.filter((id) => config.overrides[id]);
  return (
    <>
      <Row
        label="默认等级"
        value={
          <LevelSelect
            label="默认审批等级"
            value={config.default}
            levels={config.levels}
            onChange={(level) => save("default", level)}
          />
        }
      />
      <p className="text-muted-foreground my-2 text-xs">
        先看对话自己设的，没设就用默认的；另开的任务跟随派出它的那条对话。改完马上生效。
        命令直接在你的 Mac 上跑时例外：除了「一律拒绝」，不管哪一档，每条新命令都会先问你。
      </p>
      <div className="mb-1 text-sm font-medium">
        对话（{conversations.length}），其中单独设过的 {customized.length} 条
      </div>
      {conversations.map((id) => (
        <ConversationLevelRow
          key={id}
          id={id}
          config={config}
          onSave={(level) => save(`thread:${id}`, level)}
        />
      ))}
      {deleted.length > 0 && (
        <>
          <div className="mt-2 mb-1 text-sm font-medium">
            已删除对话留下的设置（{deleted.length}）
          </div>
          {deleted.map((id) => (
            <ConversationLevelRow
              key={id}
              id={id}
              config={config}
              deleted
              onSave={(level) => save(`thread:${id}`, level)}
            />
          ))}
        </>
      )}
    </>
  );
}

export function PermissionsSection({ sys }: { sys: Sys }) {
  const policy = sys?.policy ?? {};
  return (
    <div>
      <ApprovalLevelsCard sys={sys} />
      <StandingApprovalsCard sys={sys} />
      <p className="text-muted-foreground mb-3 text-sm">
        每个角色能做什么是固定好的，超出范围的当场拦下并记录。下面是现在的规定。
      </p>
      {Object.entries(policy).map(([caller, scope]: [string, any]) => (
        <Card
          key={caller}
          title={whoLabel(caller)}
        >
          <Row
            label="可用动作"
            value={
              (scope.allowed_actions ?? []).map(actionLabel).join("、") || "无"
            }
          />
          {scope.may_message && (
            <Row
              label="可发消息给"
              value={scope.may_message.map(whoLabel).join("、") || "无"}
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
