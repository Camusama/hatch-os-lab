/** 秒 → 本地时间，给文件列表和编辑器用 */
export const when = (seconds: number) =>
  new Date(seconds * 1000).toLocaleString("zh-CN", { hour12: false });

/** 秒 → 12.30.26 这样的短日期 */
export const shortDate = (seconds: number) => {
  const d = new Date(seconds * 1000);
  return [d.getMonth() + 1, d.getDate(), d.getFullYear() % 100]
    .map((n) => String(n).padStart(2, "0"))
    .join(".");
};
