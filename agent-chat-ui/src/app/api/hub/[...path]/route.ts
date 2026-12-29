import { NextRequest } from "next/server";
import { forward } from "@/lib/server/forward";

/** 对话、任务、架构状态等业务接口：原样转给编排服务的 /hub/*（含 SSE 实时流）。 */
export const dynamic = "force-dynamic";

async function handle(
  req: NextRequest,
  ctx: { params: Promise<{ path: string[] }> },
) {
  const { path } = await ctx.params;
  return forward(req, `hub/${path.map(encodeURIComponent).join("/")}`);
}

export { handle as GET, handle as POST, handle as PATCH, handle as DELETE };
