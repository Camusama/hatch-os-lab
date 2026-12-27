import { NextRequest, NextResponse } from "next/server";
import { execFile } from "child_process";
import { promisify } from "util";
import os from "os";
import path from "path";

/**
 * 设置页「审批等级」的服务端接口：浏览器不碰数据库，只调这里；
 * 本路由用 agent-backend 的 venv 跑 tools/approval_levels.py，由它读写
 * Supabase 的 approval_levels 表（DSN 只在服务端的 .env 里）。
 * 无缓存：后端每次工具调用现查同一张表，改完下一次调用即生效。
 */
const run = promisify(execFile);
const LAB = process.env.HATCH_LAB_DIR ?? path.join(os.homedir(), "hatch-os-lab");

async function tool(args: string[]) {
  try {
    const { stdout } = await run(
      path.join(LAB, "agent-backend", ".venv", "bin", "python"),
      [path.join(LAB, "tools", "approval_levels.py"), ...args],
      { timeout: 12000 },
    );
    return NextResponse.json(JSON.parse(stdout), {
      headers: { "Cache-Control": "no-store" },
    });
  } catch (e: any) {
    let body: any = { ok: false, error: "unreachable" };
    try {
      body = JSON.parse(e?.stdout ?? "");
    } catch {}
    return NextResponse.json(body, { status: body.error === "unreachable" ? 502 : 400 });
  }
}

export const dynamic = "force-dynamic";

export async function GET() {
  return tool(["list"]);
}

export async function POST(req: NextRequest) {
  const { subject, level, action } = await req.json();
  if (action === "clear") return tool(["delete", String(subject)]);
  return tool(["set", String(subject), String(level)]);
}
