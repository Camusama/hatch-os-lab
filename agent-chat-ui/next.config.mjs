/** @type {import('next').NextConfig} */
const nextConfig = {
  devIndicators: false,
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
