"use client";

import type { Sys } from "@/lib/api/system";
import { toolLabel } from "@/lib/plain-words";
import { Badge, Card, Row } from "./shared";

/** 后台说明里的状态词 */
const LEDGER_STATUS: Record<string, string> = {
  done: "已完成",
  running: "进行中",
  failed: "失败",
};

export function ComputerSection({ sys }: { sys: Sys }) {
  const orch = sys?.orchestrator;
  return (
    <div>
      <Card title="助手能替你做的事">
        <Row
          k={toolLabel("check_order")}
          v="用安全盒里的密码代你登录；账号打码显示，并给出核对码"
        />
        <Row
          k={toolLabel("ask_peer")}
          v="通过加密通道问 bob / alice"
        />
        <Row
          k={toolLabel("message_peer")}
          v="发送前先检查内容；敏感的会先问你批不批准"
        />
      </Card>
      <Card title="VM（助手干活用的电脑）">
        <Row
          k="状态"
          v={
            <Badge
              ok={!!sys?.health?.sandbox}
              text={sys?.health?.sandbox ? "在线" : "离线"}
            />
          }
        />
        <Row
          k="能做什么"
          v="运行命令、保存技能、使用技能、查看有哪些技能"
        />
        <Row
          k="已有技能"
          v={
            sys?.sandboxSkills
              ? sys.sandboxSkills
                  .map((x: any) => x.name.replace(/\.\w+$/, ""))
                  .join("、") || "空"
              : "暂时读不到"
          }
        />
        <Row
          k="安全"
          v="和别的服务隔开；里面的程序冒用身份发请求会被拦下"
        />
        <Row
          k="正在运行的程序"
          v={
            sys?.sandboxDetail?.processes
              ? sys.sandboxDetail.processes
                  .map((x: any) => `${x.pid}: ${x.cmd.slice(0, 48)}`)
                  .join(" · ") || "无"
              : "暂时读不到"
          }
        />
      </Card>
      <Card title="VM 里的命令窗口（实时）">
        {sys?.sandboxDetail?.sessions?.length ? (
          sys.sandboxDetail.sessions.map((ss: any) => (
            <div
              key={ss.sid}
              className="mb-3"
            >
              <div className="flex items-center justify-between">
                <span className="font-mono text-sm">
                  窗口「{ss.sid === "main" ? "主" : ss.sid}」 · 所在文件夹{" "}
                  {ss.cwd}
                </span>
                <Badge
                  ok={!!ss.alive}
                  text={ss.alive ? "开着" : "已关闭"}
                />
              </div>
              {ss.terminal ? (
                <pre className="bg-muted/50 mt-1 max-h-56 overflow-auto rounded p-2 text-[11px] leading-relaxed whitespace-pre-wrap">
                  {ss.terminal}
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
      <Card title="VM 最近的运行记录">
        {sys?.sandboxDetail?.journal?.length ? (
          sys.sandboxDetail.journal.slice(0, 15).map((e: any, i: number) => (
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
                  ? ` · 窗口「${e.session === "main" ? "主" : e.session}」`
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
      <Card title="长任务记录">
        {orch ? (
          <>
            <Row
              k="最近任务"
              v={orch.task}
            />
            <Row
              k="状态"
              v={`${LEDGER_STATUS[orch.status] ?? orch.status}，${orch.done_steps.length}/${orch.steps.length} 步`}
            />
            <Row
              k="说明"
              v="记录不放在 VM 里，VM 重建后也能接着做"
            />
          </>
        ) : (
          <p className="text-muted-foreground text-sm">记录暂时读不到</p>
        )}
      </Card>
    </div>
  );
}
