import { NextRequest } from "next/server";

/**
 * 主对话 / 侧聊 / 任务登记的服务端代理：浏览器只连本站，
 * 这里转给编排服务的 /hub/*（含 SSE 实时流，原样透传不缓冲）。
 */
export const dynamic = "force-dynamic";
const LG = process.env.HUB_API_URL ?? "http://localhost:2024";

async function proxy(req: NextRequest, ctx: { params: Promise<{ path: string[] }> }) {
  const { path } = await ctx.params;
  const url = `${LG}/hub/${path.join("/")}${req.nextUrl.search}`;
  const hasBody = req.method !== "GET" && req.method !== "HEAD";
  try {
    const upstream = await fetch(url, {
      method: req.method,
      headers: {
        "content-type": req.headers.get("content-type") ?? "application/json",
        authorization: req.headers.get("authorization") ?? "", // 由 src/proxy.ts 验过并写入
      },
      body: hasBody ? await req.text() : undefined,
      signal: req.signal,
      cache: "no-store",
    });
    return new Response(upstream.body, {
      status: upstream.status,
      headers: {
        "content-type": upstream.headers.get("content-type") ?? "application/json",
        "cache-control": "no-cache, no-transform",
      },
    });
  } catch (e) {
    return Response.json({ error: String(e) }, { status: 502 });
  }
}

export const GET = proxy;
export const POST = proxy;
export const PATCH = proxy;
export const DELETE = proxy;
