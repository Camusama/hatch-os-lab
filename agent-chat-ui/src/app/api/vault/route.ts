import { NextRequest, NextResponse } from "next/server";

/**
 * 安全盒写入面的服务端代理。
 *
 * 信任边界（对照 hatch-os-lab 的安全盒规格）：
 * - 浏览器把表单发到这里，本路由在服务端带上管理口令去调 authd 的写入面；
 * - 管理口令只存在于服务端环境变量（VAULT_ADMIN_TOKEN，无 NEXT_PUBLIC_ 前缀，
 *   永远不会打进浏览器代码）；
 * - LangGraph 后端（agent）没有任何代码路径能碰到这个路由和口令，
 *   它只能走 loginagent 的使用面。写和用是两条路，这里是写的那条。
 */
const ADMIN_URL = process.env.VAULT_ADMIN_URL ?? "http://localhost:18081";
const ADMIN_TOKEN = process.env.VAULT_ADMIN_TOKEN ?? "";

async function callAdmin(path: string, init?: RequestInit) {
  try {
    const res = await fetch(ADMIN_URL + path, {
      ...init,
      headers: {
        "Content-Type": "application/json",
        "X-Admin-Token": ADMIN_TOKEN,
      },
      cache: "no-store",
    });
    const data = await res.json().catch(() => ({}));
    return NextResponse.json(data, { status: res.status });
  } catch {
    return NextResponse.json(
      { error: "vault_admin_unreachable" },
      { status: 502 },
    );
  }
}

const post = (path: string, body: unknown) =>
  callAdmin(path, { method: "POST", body: JSON.stringify(body) });

const readBody = (req: NextRequest) => req.json().catch(() => ({}));

/** 查：只有标签、打码账号和绑定站点；只列有效条目。 */
export async function GET() {
  const res = await callAdmin("/admin/entries");
  if (!res.ok) return res;
  const { entries = [] } = await res.json();
  return NextResponse.json({
    entries: entries.filter((e: { status: string }) => e.status === "active"),
  });
}

/** 增 */
export async function POST(req: NextRequest) {
  const { label, username, password, bound_origin } = await readBody(req);
  return post("/admin/entries", { label, username, password, bound_origin });
}

/** 改：没传的字段保持不变；密码只能重新输入覆盖，读不出来。 */
export async function PATCH(req: NextRequest) {
  const { entry_id, label, username, password, bound_origin } =
    await readBody(req);
  return post("/admin/entries/update", {
    entry_id,
    label,
    username,
    password,
    bound_origin,
  });
}

/** 删：记录直接消失，不留 revoked 行。 */
export async function DELETE(req: NextRequest) {
  const { entry_id } = await readBody(req);
  return post("/admin/entries/delete", { entry_id });
}
