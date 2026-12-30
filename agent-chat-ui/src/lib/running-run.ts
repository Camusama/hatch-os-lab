/**
 * 每条对话正在跑的那一轮的编号。SDK 开了 reconnectOnMount 后自己记在 sessionStorage 里：
 * 开跑时写，正常结束时删，刷新后照它接回去。这里只读它，和在它不删的时候补删。
 */
const key = (threadId: string) => `lg:stream:${threadId}`;

export const runningRun = (threadId: string) =>
  sessionStorage.getItem(key(threadId));

/** 接上不是本页面发起的那一轮（排队的消息轮到了）时记下，停止键和刷新后接回都靠它 */
export const rememberRun = (threadId: string, runId: string) =>
  sessionStorage.setItem(key(threadId), runId);

export function forgetRun(threadId: string, runId: string) {
  if (runningRun(threadId) === runId) sessionStorage.removeItem(key(threadId));
}

/** 连接本身断了时，浏览器和 SDK 给的几种错误名 */
const DISCONNECTED = new Set([
  "TypeError",
  "ConnectionError",
  "MaxReconnectAttemptsError",
  "StreamIdleTimeoutError",
]);

/**
 * 出错之后这一轮还接得回去吗：连接断了接得回（后台还在跑）；
 * 这一轮自己报了错、被停下、或编排服务说没有这一轮（HTTP 4xx），再接也只是把同一个错再放一遍。
 */
export function canRejoin(error: unknown): boolean {
  const { name = "", message = "" } = (error ?? {}) as Partial<Error>;
  if (/^HTTP 4\d\d/.test(message)) return false;
  return DISCONNECTED.has(name) || /^HTTP 5\d\d/.test(message);
}

/** 这一轮是被人点了停止 */
export const wasStopped = (error: unknown) =>
  (error as Partial<Error> | null)?.name === "UserInterrupt";

/** 想接回去的那一轮后台已经没有了（隔了很久，或后台重启过） */
export const runIsGone = (message: string) =>
  /^HTTP 404: .*\brun\b.*not found/i.test(message);
