import { randomUUID } from "node:crypto";

/**
 * 找装在 Sprites 里那套 HatchOS 的保险柜写入面。只在前端服务端用：密码从你的浏览器到这里，再直接进那台机器，
 * 不经过编排后台，也不进命令行参数（那会留在记录里），走一个读完就删的文件。
 * 保险柜的口令在那台机器里现读，这里没有；进那台机器的令牌由 next.config.mjs 从编排后台的 .env 里拿，只存一份。
 */
const API = "https://api.sprites.dev/v1/sprites/";
const MACHINE = process.env.SPRITES_HATCHOS_CELL ?? "hatch-muse-try";
/** 替我们在那台机器里送信的小程序，装机时放好的 */
const RELAY = "/opt/hatch-os-lab/services/runner/hatch_ask.py";
const VAULT = ":17081";

async function call(method: string, where: string, body: string) {
  const res = await fetch(API + MACHINE + where, {
    method,
    headers: {
      Authorization: `Bearer ${process.env.SPRITES_TOKEN ?? ""}`,
      "Sprites-Api-Version": "2026-12-01",
      "Content-Type":
        method === "PUT" ? "application/octet-stream" : "application/json",
    },
    body,
    cache: "no-store",
    redirect: "error",
    signal: AbortSignal.timeout(100_000),
  });
  if (!res.ok) throw new Error(`sprites ${res.status}`);
  return res.text();
}

/** body 不给就是只看。回答里 status 是 HTTP 码 */
export async function askVault(
  route: string,
  body?: unknown,
): Promise<{ status: number; data: any }> {
  let given = "GET";
  if (body !== undefined) {
    const letter = `/tmp/hatch-${randomUUID()}`;
    await call("PUT", `/fs/write?path=${letter}`, JSON.stringify(body));
    given = `@${letter}`;
  }
  const argv = ["python3", "-I", RELAY, VAULT + route, "20", given];
  const events = (
    await call(
      "POST",
      "/exec",
      JSON.stringify({ argv, user: "root", dir: "/", timeout_ms: 90_000 }),
    )
  )
    .split("\n")
    .filter(Boolean)
    .map((line) => JSON.parse(line));
  const data = JSON.parse(
    events
      .filter((e) => e.type === "stdout")
      .map((e) => e.data)
      .join(""),
  );
  return { status: data.error ? (data.status ?? 502) : 200, data };
}
