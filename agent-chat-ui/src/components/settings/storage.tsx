"use client";

import { Button } from "@/components/ui/button";
import { deleteConversation } from "@/lib/api/hub";
import type { Sys } from "@/lib/api/system";
import { useHub } from "@/providers/Hub";
import { Download, Trash2 } from "lucide-react";
import { toast } from "sonner";
import { Card, Row } from "./shared";

const VOLUME_INFO: Record<string, [string, string]> = {
  home_data: ["你的文件", "收件箱、聊天记录；归收件箱服务用"],
  home_staged: ["等待写入的文件", "先放在这里，再写进你的文件"],
  home_checkpoints: ["你的文件的留底", "用来退回到之前的样子"],
  authd_secrets: ["钥匙", "只有钥匙保管服务能打开"],
  state_data: ["批准与检查记录", "归权限检查服务用"],
  bob_share: ["分享给 bob 的文件", "bob 只能看，不能改"],
  alice_share: ["分享给 alice 的文件", "alice 只能看，不能改"],
  bob_mail: ["bob 的信箱", "只有 bob 自己用"],
  alice_mail: ["alice 的信箱", "只有 alice 自己用"],
  sandbox_ws: ["VM 的工作文件夹", "干活时的文件和成果"],
  sandbox_skills: ["VM 的技能", "助手保存下来的技能"],
  checkpoints_data: ["VM 的留底", "用来把 VM 退回到之前的样子"],
  pg_data: ["本机数据库", "备用的一份"],
};

export function FilesystemSection({ sys }: { sys: Sys }) {
  const vols: string[] = sys?.volumes ?? [];
  return (
    <div>
      <p className="text-muted-foreground mb-3 text-sm">
        文件分开存放，谁能打开哪一块是固定好的：同伴助手碰不到你的文件，
        更碰不到钥匙。下面是现在真实存在的每一块存储。
      </p>
      {vols.map((full) => {
        const short = full.replace(/^hatch-os-lab_/, "");
        const info = VOLUME_INFO[short];
        return (
          <Card key={full}>
            <Row
              k={
                info?.[0] ??
                (full.startsWith("fork-") ? "复制出来的电脑的文件" : "其他存储")
              }
              v={
                <span title={full}>
                  {info?.[1] ?? `编号 ${short.slice(0, 16)}`}
                </span>
              }
            />
          </Card>
        );
      })}
      {vols.length === 0 && (
        <p className="text-muted-foreground text-sm">暂时读不到存储列表</p>
      )}
    </div>
  );
}

/** 这几种不能在这里单独删 */
const KEPT: Record<string, string> = {
  main: "主对话",
  routine: "定时任务的对话",
  sub: "另开的任务",
};
const WHY_KEPT: Record<string, string> = {
  main: "不能删除",
  routine: "由定时任务使用",
  sub: "随派出它的对话一起删",
};

export function DataSection({
  sys,
  refresh,
}: {
  sys: Sys;
  refresh: () => void;
}) {
  const { refreshConversations } = useHub();
  const del = async (id: string) => {
    try {
      const existed = await deleteConversation(id);
      toast.success(existed ? "对话已删除" : "这条对话已经不在了");
      refresh();
      await refreshConversations(); // 左侧列表跟着更新
    } catch (e) {
      toast.error("删除失败", { description: (e as Error).message });
    }
  };
  const exp = () => {
    const blob = new Blob([JSON.stringify(sys?.threads ?? [], null, 2)], {
      type: "application/json",
    });
    const a = document.createElement("a");
    a.href = URL.createObjectURL(blob);
    a.download = "threads-export.json";
    a.click();
    URL.revokeObjectURL(a.href);
  };
  return (
    <div>
      <Card title="对话数据">
        <Row
          k="自动保存的对话进度"
          v={
            sys?.checkpointCount != null
              ? `${sys.checkpointCount} 份，重启不丢`
              : "暂时读不到"
          }
        />
        <Button
          size="sm"
          variant="outline"
          onClick={exp}
        >
          <Download className="mr-1 h-3.5 w-3.5" />
          导出对话清单
        </Button>
      </Card>
      <div className="mb-2 font-medium">
        对话（{sys?.threads?.length ?? 0}）
      </div>
      {(sys?.threads ?? []).map((t: any) => (
        <div
          key={t.id}
          className="flex items-center justify-between py-1.5 text-sm"
        >
          <span className="break-all">
            {t.title || KEPT[t.kind] || "没有登记的对话"}{" "}
            <span className="text-muted-foreground">{t.id.slice(0, 8)}…</span>{" "}
            <span className="text-muted-foreground">
              {t.updatedAt ? new Date(t.updatedAt).toLocaleString() : ""}
            </span>
          </span>
          {t.kind in KEPT ? (
            <span className="text-muted-foreground shrink-0 text-xs">
              {WHY_KEPT[t.kind]}
            </span>
          ) : (
            <Button
              size="sm"
              variant="ghost"
              onClick={() => del(t.id)}
              aria-label="删除对话"
            >
              <Trash2 className="h-4 w-4" />
            </Button>
          )}
        </div>
      ))}
    </div>
  );
}
