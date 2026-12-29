import { NextRequest } from "next/server";
import { allowed } from "@/lib/server/chat-routes";
import { forward } from "@/lib/server/forward";

/** 编排服务原生接口的同源代理，只放聊天用到的那几条（见 chat-routes.ts）。 */
export const dynamic = "force-dynamic";

async function handle(req: NextRequest) {
  const path = req.nextUrl.pathname.replace(/^\/api\//, "");
  if (!allowed(req.method, path))
    return Response.json({ error: "not found" }, { status: 404 });
  return forward(req, path);
}

export {
  handle as GET,
  handle as POST,
  handle as PUT,
  handle as PATCH,
  handle as DELETE,
};
