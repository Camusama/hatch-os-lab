import { readFileSync } from "node:fs";

// 保险柜页面要直接找 Sprites 里那套 HatchOS（src/lib/server/hatchos-outside.ts）。令牌只存一份，在编排后台的 .env 里
if (!process.env.SPRITES_TOKEN) {
  try {
    const env = readFileSync(new URL("../agent-backend/.env", import.meta.url), "utf8");
    process.env.SPRITES_TOKEN = env.match(/^SPRITES_TOKEN=["']?([^"'\n]*)/m)?.[1].trim() ?? "";
  } catch {
    process.env.SPRITES_TOKEN = ""; // 没有后台的 .env（只跑前端时）：那一页会说连不上
  }
}

/** @type {import('next').NextConfig} */
const nextConfig = {
  devIndicators: false,
  // 静态文件的网址都带上这个标记。改它一次，所有浏览器里存着的旧文件一次作废
  deploymentId: "cache-20261228",
  // 开发模式的样式表和脚本网址不随内容变。Next 默认的 no-cache 会被 Cloudflare 改写成
  // 「浏览器直接用 4 小时」，结果是新页面配旧样式表，两栏挤进聊天区（2026-12-28 平板真机）。
  // 标成 private 后它不缓存也不改写，浏览器每次凭 ETag 核对，没变就不重新下载。
  headers: async () =>
    process.env.NODE_ENV === "development"
      ? [{ source: "/_next/static/:path*", headers: [{ key: "Cache-Control", value: "private, no-cache, must-revalidate" }] }]
      : [],
  allowedDevOrigins: ["*.trycloudflare.com", "replica.896324.xyz"],
  experimental: {
    // 请求都经过 src/proxy.ts；默认上限 10MB，超出会截断带附件的消息
    proxyClientMaxBodySize: "50mb",
    serverActions: {
      bodySizeLimit: "10mb",
    },
  },
};

export default nextConfig;
