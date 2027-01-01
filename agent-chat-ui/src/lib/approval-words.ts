/** 审批卡和批准清单上的说法。规矩与 plain-words.ts 开头写的一样：只在显示时换，命令和正文一字不少。 */

/** 审批卡上的内容：命令和正文必须一字不少，只换掉后台加的前缀 */
export function approvalContent(action: unknown, content: unknown): string {
  const s = String(content ?? "");
  let m: RegExpExecArray | null;
  if (action === "fork_sandbox" && (m = /^fork_sandbox ([\s\S]*?)\s*$/.exec(s))) return m[1];
  if (action === "drop_fork" && (m = /^drop_fork (\S+)$/.exec(s))) return `编号 ${m[1]}`;
  if ((action === "sandbox_exec" || action === "run_skill") && (m = /^\[env=([^\]\s]*)[^\]]*\] ([\s\S]*)$/.exec(s))) {
    const body = action === "run_skill" ? m[2].replace(/^skill /, "") : m[2];
    // 「本地电脑」已经去掉，只有以前的卡片还会写它
    if (m[1] === "host") return `（直接在你的 Mac 上跑）${body}`;
    if (m[1] === "microvm") return `（在 E2B 里）${body}`;
    if (m[1] === "cloud") return `（在 Sprites 上）${body}`;
    if (m[1] === "hatch_cloud") return `（在 HatchOS（Sprites）里）${body}`;
    return m[1] === "main" ? body : `（在复制出来的那台上，编号 ${m[1]}）${body}`;
  }
  return s;
}

export const approvalReason = (reason: unknown) =>
  /^当前审批等级 ask：/.test(String(reason ?? ""))
    ? "审批等级是「动手前都先问你」。"
    : String(reason ?? "").replace(/（批过一次后[^）]*）$/, "");

const PLACE_LABEL: Record<string, string> = {
  microvm: "E2B",
  sandbox: "HatchOS VM（它那边的电脑）",
  host: "本地电脑（直接在你的 Mac 上）",
  cloud: "Sprites",
  hatch_cloud: "HatchOS（Sprites）",
};
/** 审批卡、批准清单上的「在哪跑」；空 = 写你的文件、发消息这类，不是在哪台电脑上跑命令 */
export const placeLabel = (place?: string | null) =>
  place ? (PLACE_LABEL[place] ?? place) : "不在电脑上跑命令，由助手后台直接办";
