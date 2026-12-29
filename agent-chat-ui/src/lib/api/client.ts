/** 浏览器端唯一的取数出口：只连本站 /api/*，登录靠 cookie。 */
export class ApiError extends Error {
  constructor(
    readonly status: number,
    /** 服务端给的原因；没有就是 HTTP 状态码 */
    message: string,
  ) {
    super(message);
  }
}

type Options = {
  method?: string;
  body?: unknown;
  signal?: AbortSignal;
  timeoutMs?: number;
};

export async function api<T = unknown>(
  path: string,
  { method = "GET", body, signal, timeoutMs }: Options = {},
): Promise<T> {
  const r = await fetch(`/api/${path}`, {
    method,
    cache: "no-store",
    signal: signal ?? (timeoutMs ? AbortSignal.timeout(timeoutMs) : undefined),
    ...(body !== undefined && {
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(body),
    }),
  });
  // 不是 JSON 的当作没有内容；读到一半超时或断线要照常报错，不能当成「成功但内容是空的」
  const data = await r.json().catch((e) => {
    if (r.ok && !(e instanceof SyntaxError)) throw e;
    return null;
  });
  if (!r.ok)
    throw new ApiError(r.status, String(data?.error ?? `HTTP ${r.status}`));
  return data as T;
}

/** 路径里的一段 */
export const seg = encodeURIComponent;
