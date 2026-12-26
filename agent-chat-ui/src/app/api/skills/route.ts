import { NextRequest, NextResponse } from "next/server";

/**
 * 斜杠技能的服务端通道：浏览器不能也不该直接拿主 agent 口令，
 * 所以由这里持口令去调 edge 的 sandbox 通道（edge -> sentinel 审计
 * -> sandbox 执行）。只允许运行技能库里已存在的技能，不接受任意命令。
 */
const EDGE = process.env.EDGE_URL ?? "http://localhost:18080";
const TOKEN = process.env.MAIN_AGENT_TOKEN ?? "";

async function edge(path: string, init?: RequestInit) {
  const r = await fetch(`${EDGE}${path}`, {
    ...init,
    headers: {
      "Content-Type": "application/json",
      "X-Main-Agent-Token": TOKEN,
    },
    signal: AbortSignal.timeout(70000),
  });
  const d = await r.json().catch(() => ({}));
  if (!r.ok) throw new Error(d.error ?? `edge ${path} -> ${r.status}`);
  return d;
}

export async function GET() {
  try {
    const d = await edge("/sandbox/skills");
    return NextResponse.json({ skills: d.skills ?? [] });
  } catch (e) {
    return NextResponse.json({ error: String(e) }, { status: 502 });
  }
}

export async function POST(req: NextRequest) {
  const { skill, args } = await req.json();
  try {
    const list = await edge("/sandbox/skills");
    const known = (list.skills ?? []).some((s: any) => s.name.replace(/\.py$/, "") === skill.replace(/\.py$/, ""));
    if (!known)
      return NextResponse.json(
        { error: `技能库里没有 ${skill}` },
        { status: 404 },
      );
    const r = await edge("/sandbox/skills/run", {
      method: "POST",
      body: JSON.stringify({ name: skill, args: args ?? "", timeout: 60 }),
    });
    return NextResponse.json(r);
  } catch (e) {
    return NextResponse.json({ error: String(e) }, { status: 502 });
  }
}
