/**
 * 聊天真正用到的编排服务原生接口，就这几条（LangGraph SDK 的 useStream 在调）。
 * 名单外的一律 404：建、删、改对话必须走 /api/hub/*，那里才有「主对话不可删、
 * 级联清理」这些规则；从这里开第二个入口，规则就拦不住了。
 */
const ID = "[0-9A-Za-z_-]+";
const ALLOWED: [method: string, path: RegExp][] = [
  ["GET", /^info$/],
  ["POST", new RegExp(`^threads/${ID}/history$`)],
  ["POST", new RegExp(`^threads/${ID}/runs/stream$`)],
  ["GET", new RegExp(`^threads/${ID}/runs/${ID}/stream$`)],
  ["POST", new RegExp(`^threads/${ID}/runs/${ID}/cancel$`)],
];

export const allowed = (method: string, path: string) =>
  ALLOWED.some(([m, re]) => m === method && re.test(path));
