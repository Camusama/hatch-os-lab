"use client";

import type { Sys } from "@/lib/api/system";
import { Card, OnlineBadge, Row } from "./parts";

export function BrowserSection({ sys }: { sys: Sys }) {
  return (
    <div>
      <Card title="代你登录网站">
        <Row
          label="代登录服务"
          value={<OnlineBadge ok={!!sys?.health?.loginagent} />}
        />
        <Row
          label="原理"
          value="密码只在安全盒与登录页之间流动，助手永远看不到密码"
        />
        <Row
          label="验证方式"
          value="每次代登录都会留下一个核对码，可以和安全盒的记录对上"
        />
      </Card>
      <p className="text-muted-foreground text-sm">
        网站的账号密码由你自己在「安全存储」里填写，助手只能请代登录服务去填，
        自己看不到。
      </p>
    </div>
  );
}
