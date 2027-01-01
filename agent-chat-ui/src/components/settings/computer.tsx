"use client";

import type { Sys } from "@/lib/api/system";
import { toolLabel } from "@/lib/plain-words";
import { Badge, Card, OnlineBadge, Row } from "./parts";

/** 后台说明里的状态词 */
const LEDGER_STATUS: Record<string, string> = {
  done: "已完成",
  running: "进行中",
  failed: "失败",
};

export function ComputerSection({ sys }: { sys: Sys }) {
  return (
    <div>
      <Card title="助手能替你做的事">
        <Row
          label={toolLabel("check_order")}
          value="用安全盒里的密码代你登录；账号打码显示，并给出核对码"
        />
        <Row
          label={toolLabel("ask_peer")}
          value="通过加密通道问 bob / alice"
        />
        <Row
          label={toolLabel("message_peer")}
          value="发送前先检查内容；敏感的会先问你批不批准"
        />
      </Card>
      <Card title="HatchOS VM（探索用，平时跑命令用 E2B）">
        <Row
          label="状态"
          value={<OnlineBadge ok={!!sys?.health?.sandbox} />}
        />
        <Row
          label="能做什么"
          value="运行命令、保存技能、使用技能、查看有哪些技能"
        />
        <Row
          label="已有技能"
          value={
            sys?.sandboxSkills
              ? sys.sandboxSkills
                  .map((x: any) => x.name.replace(/\.\w+$/, ""))
                  .join("、") || "空"
              : "它睡着时看不到"
          }
        />
        <Row
          label="安全"
          value="和别的服务隔开；里面的程序冒用身份发请求会被拦下"
        />
        <Row
          label="正在运行的程序"
          value={
            sys?.sandboxDetail?.processes
              ? sys.sandboxDetail.processes
                  .map((x: any) => `${x.pid}: ${x.cmd.slice(0, 48)}`)
                  .join(" · ") || "无"
              : "它睡着时看不到"
          }
        />
      </Card>
      <TerminalsCard sessions={sys?.sandboxDetail?.sessions} />
      <JournalCard entries={sys?.sandboxDetail?.journal} />
      <LongTaskCard ledger={sys?.orchestrator} />
    </div>
  );
}

const sessionName = (sid: string) => (sid === "main" ? "主" : sid);

function TerminalsCard({ sessions }: { sessions?: any[] }) {
  return (
    <Card title="VM 里的命令窗口（实时）">
      {sessions?.length ? (
        sessions.map((session) => (
          <div
            key={session.sid}
            className="mb-3"
          >
            <div className="flex items-center justify-between">
              <span className="font-mono text-sm">
                窗口「{sessionName(session.sid)}」 · 所在文件夹 {session.cwd}
              </span>
              <Badge
                ok={!!session.alive}
                text={session.alive ? "开着" : "已关闭"}
              />
            </div>
            {session.terminal ? (
              <pre className="bg-muted/50 mt-1 max-h-56 overflow-auto rounded p-2 text-[11px] leading-relaxed whitespace-pre-wrap">
                {session.terminal}
              </pre>
            ) : (
              <p className="text-muted-foreground text-xs">暂无输出</p>
            )}
          </div>
        ))
      ) : (
        <p className="text-muted-foreground text-sm">
          现在没有命令窗口。让助手跑一条命令，这里就会出现。
        </p>
      )}
    </Card>
  );
}

const JOURNAL_ROWS = 15;

function JournalCard({ entries }: { entries?: any[] }) {
  return (
    <Card title="VM 最近的运行记录">
      {entries?.length ? (
        entries.slice(0, JOURNAL_ROWS).map((e, i) => (
          <div
            key={i}
            className="border-border border-b py-1.5 last:border-0"
          >
            <div className="flex items-center justify-between gap-2">
              <span className="font-mono text-xs break-all">{e.label}</span>
              <span className="shrink-0 text-xs">
                <Badge
                  ok={e.exit === 0}
                  text={e.exit === 0 ? "成功" : `出错（代码 ${e.exit}）`}
                />{" "}
                {e.ms} 毫秒
              </span>
            </div>
            <p className="text-muted-foreground text-[11px]">
              {new Date(e.ts * 1000).toLocaleTimeString("zh-CN", {
                hour12: false,
              })}
              {e.session
                ? ` · 窗口「${sessionName(e.session)}」`
                : " · 单次运行"}
            </p>
            {e.preview ? (
              <pre className="bg-muted/50 mt-1 max-h-24 overflow-auto rounded p-1.5 text-[11px] whitespace-pre-wrap">
                {e.preview}
              </pre>
            ) : null}
          </div>
        ))
      ) : (
        <p className="text-muted-foreground text-sm">还没有运行记录</p>
      )}
    </Card>
  );
}

/** 宿主机上那份编排示例的任务账本 */
function LongTaskCard({ ledger }: { ledger: any }) {
  return (
    <Card title="长任务记录">
      {ledger ? (
        <>
          <Row
            label="最近任务"
            value={ledger.task}
          />
          <Row
            label="状态"
            value={`${LEDGER_STATUS[ledger.status] ?? ledger.status}，${ledger.done_steps.length}/${ledger.steps.length} 步`}
          />
          <Row
            label="说明"
            value="记录不放在 VM 里，VM 重建后也能接着做"
          />
        </>
      ) : (
        <p className="text-muted-foreground text-sm">记录暂时读不到</p>
      )}
    </Card>
  );
}
