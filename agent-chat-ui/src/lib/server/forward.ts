import { NextRequest } from "next/server";

/**
 * 把请求原样转给编排服务（:2024）。浏览器只连本站；登录 token 由 src/proxy.ts 验过后写在
 * Authorization 里，这里带过去。响应不缓冲，SSE 也能用。
 * 前端服务端只做转发：不跑命令、不连库、不直接找 edge。
 */
const ORCHESTRATOR = process.env.HUB_API_URL ?? "http://localhost:2024";
const SEND = ["content-type", "accept", "last-event-id", "authorization"];
const RETURN = [
  "content-type",
  "content-disposition",
  "x-content-type-options",
  "content-location",
  "location",
  "x-pagination-total",
  "x-pagination-next",
];

const pick = (from: Headers, names: string[]) =>
  Object.fromEntries(
    names.flatMap((n) => (from.has(n) ? [[n, from.get(n)!]] : [])),
  );

export async function forward(
  req: NextRequest,
  path: string,
): Promise<Response> {
  const hasBody = req.method !== "GET" && req.method !== "HEAD";
  try {
    const res = await fetch(`${ORCHESTRATOR}/${path}${req.nextUrl.search}`, {
      method: req.method,
      headers: pick(req.headers, SEND),
      body: hasBody ? await req.text() : undefined,
      signal: req.signal,
      cache: "no-store",
    });
    return new Response(res.body, {
      status: res.status,
      headers: {
        ...pick(res.headers, RETURN),
        "cache-control": "no-cache, no-transform",
      },
    });
  } catch (e) {
    return Response.json({ error: String(e) }, { status: 502 });
  }
}
