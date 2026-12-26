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

export async function GET() {
  return callAdmin("/admin/entries");
}

export async function POST(req: NextRequest) {
  const body = await req.json().catch(() => ({}));
  if (body?.action === "revoke") {
    return callAdmin("/admin/revoke", {
      method: "POST",
      body: JSON.stringify({ entry_id: body.entry_id }),
    });
  }
  return callAdmin("/admin/entries", {
    method: "POST",
    body: JSON.stringify({
      label: body.label,
      username: body.username,
      password: body.password,
      bound_origin: body.bound_origin,
    }),
  });
}
