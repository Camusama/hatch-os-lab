import { NextRequest } from "next/server";

/**
 * 编排服务标准接口（/threads、/runs、/info…）的同源代理：浏览器只连本站，
 * token 由 src/proxy.ts 验过后写在 Authorization 里，这里原样转发。SSE 不缓冲。
 */
export const dynamic = "force-dynamic";
const LG = process.env.HUB_API_URL ?? "http://localhost:2024";
const SEND = ["content-type", "accept", "last-event-id", "authorization"];
const RETURN = ["content-type", "content-location", "location", "x-pagination-total", "x-pagination-next"];

const pick = (from: Headers, names: string[]) =>
  Object.fromEntries(names.flatMap((n) => (from.has(n) ? [[n, from.get(n)!]] : [])));

async function forward(req: NextRequest) {
  const path = req.nextUrl.pathname.replace(/^\/api\//, "");
  try {
    const res = await fetch(`${LG}/${path}${req.nextUrl.search}`, {
      method: req.method,
      headers: pick(req.headers, SEND),
      body: req.method === "GET" ? undefined : await req.text(),
      signal: req.signal,
      cache: "no-store",
    });
    return new Response(res.body, {
      status: res.status,
      headers: { ...pick(res.headers, RETURN), "cache-control": "no-cache, no-transform" },
    });
  } catch (e) {
    return Response.json({ error: String(e) }, { status: 502 });
  }
}

export { forward as GET, forward as POST, forward as PUT, forward as PATCH, forward as DELETE };
