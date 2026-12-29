import { NextRequest } from "next/server";
import { forward } from "@/lib/server/forward";

/** 设置页的整套系统现状。汇总在编排服务的 /hub/system 做，这里只转发。 */
export const dynamic = "force-dynamic";
export const GET = (req: NextRequest) => forward(req, "hub/system");
