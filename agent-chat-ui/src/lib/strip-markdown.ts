/** 预览用纯文本：剥掉常见 markdown 标记符号（不做富文本渲染）。 */
export function stripMarkdown(s: string): string {
  return s
    .replace(/```[a-zA-Z0-9_-]*\n?/g, "")
    .replace(/^\s{0,3}#{1,6}\s+/gm, "")
    .replace(/^\s{0,3}>\s?/gm, "")
    .replace(/^\s*[-*+]\s+/gm, "• ")
    .replace(/!?\[([^\]]*)\]\(([^)]*)\)/g, "$1")
    .replace(/(\*\*|__)(.*?)\1/g, "$2")
    .replace(/(\*|_)(?=\S)(.*?\S)\1/g, "$2")
    .replace(/~~(.*?)~~/g, "$1")
    .replace(/`([^`]*)`/g, "$1")
    .replace(/^\s*([-*_]){3,}\s*$/gm, "")
    .replace(/\n{3,}/g, "\n\n")
    .trim();
}
