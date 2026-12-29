import { NextRequest } from "next/server";
import { forward } from "@/lib/server/forward";

/** 设置页「审批等级」。读写在编排服务的 /hub/approval-levels 做，这里只转发。 */
export const dynamic = "force-dynamic";
const handle = (req: NextRequest) => forward(req, "hub/approval-levels");
export { handle as GET, handle as POST };
