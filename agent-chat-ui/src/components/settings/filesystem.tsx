"use client";

import type { Sys } from "@/lib/api/system";
import { Card, Row } from "./parts";

const VOLUME_INFO: Record<string, [string, string]> = {
  home_data: ["你的文件", "收件箱、聊天记录；归收件箱服务用"],
  home_staged: ["你的文件早先的排队区", "搬到 R2 之前的，没人用了"],
  home_checkpoints: ["你的文件早先的留底", "搬到 R2 之前的，没人用了"],
  r2mount_cache: ["HatchOS VM 的文件缓存", "正本在 R2，这里只是读过的和正在传的"],
  authd_secrets: ["钥匙", "只有钥匙保管服务能打开"],
  state_data: ["批准与检查记录", "归权限检查服务用"],
  bob_share: ["分享给 bob 的文件", "bob 只能看，不能改"],
  alice_share: ["分享给 alice 的文件", "alice 只能看，不能改"],
  bob_mail: ["bob 的信箱", "只有 bob 自己用"],
  alice_mail: ["alice 的信箱", "只有 alice 自己用"],
  sandbox_files_ws: ["HatchOS VM 早先的工作文件夹", "搬到 R2 之前的，没人用了"],
  sandbox_files_skills: ["HatchOS VM 早先的脚本技能", "搬到 R2 之前的，没人用了"],
  sandbox_ws: ["HatchOS VM 旧的工作文件夹", "搬走之前的那份，没人用了"],
  sandbox_skills: ["HatchOS VM 旧的脚本技能", "搬走之前的那份，没人用了"],
  checkpoints_data: ["HatchOS VM 旧的留底", "搬走之前的那份，没人用了"],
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
              label={
                info?.[0] ??
                (full.startsWith("fork-") ? "复制出来的电脑的文件" : "其他存储")
              }
              value={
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
