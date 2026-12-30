"use client";

import { useCallback, useEffect, useState } from "react";
import { toast } from "sonner";
import { Button } from "@/components/ui/button";
import {
  loadRoutines,
  manageRoutine,
  type Routine,
  type RoutineAction,
  type RoutineRun,
} from "@/lib/api/system";
import { Badge, Card, Row } from "./parts";

const REFRESH_MS = 3000;
const TRIGGER: Record<string, string> = {
  schedule: "到点自动运行",
  manual: "手动点的立即运行",
  retry: "上次没成，自动重试",
};
const DONE: Record<RoutineAction, string> = {
  run: "已安排，马上开始",
  pause: "已暂停，到点不会再跑",
  resume: "已恢复",
};
const time = (iso: string) =>
  new Date(iso).toLocaleString("zh-CN", {
    month: "numeric",
    day: "numeric",
    hour: "2-digit",
    minute: "2-digit",
  });

/** 定时任务：开着没有、下次什么时候、最近几次怎么样；可以立即运行、暂停、恢复。 */
export function RoutinesCard() {
  const [routines, setRoutines] = useState<Routine[] | null>(null);
  const [failed, setFailed] = useState(false);
  const load = useCallback(async () => {
    try {
      setRoutines(await loadRoutines());
      setFailed(false);
    } catch {
      setFailed(true);
    }
  }, []);
  useEffect(() => {
    void load();
    const timer = setInterval(load, REFRESH_MS);
    return () => clearInterval(timer);
  }, [load]);
  const act = async (name: string, action: RoutineAction) => {
    try {
      await manageRoutine(name, action);
      toast.success(DONE[action]);
    } catch (e) {
      toast.error((e as Error).message);
    }
    await load();
  };
  return (
    <Card title="定时任务">
      {failed && <div className="text-sm">暂时读不到</div>}
      {routines?.length === 0 && <div className="text-sm">没有定时任务</div>}
      {routines?.map((r) => (
        <RoutineItem
          key={r.name}
          routine={r}
          onAct={(action) => act(r.name, action)}
        />
      ))}
    </Card>
  );
}

function RoutineItem({
  routine: r,
  onAct,
}: {
  routine: Routine;
  onAct: (action: RoutineAction) => void;
}) {
  return (
    <div data-testid={`routine-${r.name}`}>
      <div className="flex items-center justify-between gap-2">
        <span className="text-sm font-medium">{r.title}</span>
        <Badge
          ok={r.enabled}
          text={r.running ? "正在运行" : r.enabled ? "开着" : "已暂停"}
        />
      </div>
      <Row
        label="多久一次"
        value={`每 ${r.interval_hours} 小时`}
      />
      <Row
        label="下次运行"
        value={r.next_due ? time(r.next_due) : "暂停中，不会运行"}
      />
      <div className="my-2 flex gap-2">
        <Button
          size="sm"
          disabled={!r.enabled || r.running}
          onClick={() => onAct("run")}
        >
          立即运行
        </Button>
        <Button
          size="sm"
          variant="outline"
          onClick={() => onAct(r.enabled ? "pause" : "resume")}
        >
          {r.enabled ? "暂停" : "恢复"}
        </Button>
      </div>
      <div className="text-muted-foreground text-xs">最近几次</div>
      {r.runs.length === 0 && <div className="py-1 text-sm">还没有记录</div>}
      {r.runs.map((run) => (
        <RunRow
          key={run.at}
          run={run}
        />
      ))}
    </div>
  );
}

/** 摘要是正文的开头一段，换行记成了 ⏎，还带着排版符号 */
const plainSummary = (text: string) =>
  text.replace(/\s*⏎\s*/g, " ").replace(/\*\*|^#+ /g, "");

function RunRow({ run }: { run: RoutineRun }) {
  const ok = run.outcome === "succeeded";
  // 早先的记录没有写明写没写，成功的都是写了的
  const wrote = run.wrote !== false;
  return (
    <div className="border-border/50 border-b py-1.5 text-sm last:border-0">
      <div className="flex justify-between gap-2">
        <span className={ok ? "" : "text-danger"}>
          {!ok ? "失败" : wrote ? "完成" : "完成，没有新内容"}
        </span>
        <span className="text-muted-foreground text-xs">
          {time(run.at)}
          {run.trigger && ` · ${TRIGGER[run.trigger] ?? run.trigger}`}
        </span>
      </div>
      {(run.summary || run.error) && (
        <div className="text-muted-foreground text-xs break-words">
          {run.error || plainSummary(run.summary ?? "")}
        </div>
      )}
    </div>
  );
}
