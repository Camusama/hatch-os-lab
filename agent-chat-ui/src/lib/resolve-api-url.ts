/** 接口地址可以写成同源路径（如 /api）：SDK 要完整 URL，这里按当前站点补全。 */
export function resolveApiUrl(queryApiUrl: string, envApiUrl?: string): string {
  const url = envApiUrl || queryApiUrl;
  if (!url.startsWith("/")) return url;
  return (typeof window === "undefined" ? "http://localhost:3080" : window.location.origin) + url;
}
