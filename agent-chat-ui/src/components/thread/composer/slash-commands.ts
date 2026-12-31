/**
 * 斜杠技能：对话里打 / 唤出的命令，作为普通消息发给主 agent，结果由它用对话方式回应。两种：
 * - 不唤醒机器的：固定存储里的说明书，写了 machine: none。名单问后台要；那一轮后台只给它读存储的工具，
 *   所以菜单上的「不唤醒 VM」是真的（agent/nodes/quiet_turn.py）。
 * - 会唤醒机器的：技能库里的真脚本，由 agent 调 run_skill 在选中的那台机器里跑。
 */
export type SlashCommand = {
  name: string;
  desc: string;
  argHint?: string;
  /** 只读存储，不唤醒机器 */
  quiet?: boolean;
};

const SCRIPTS: SlashCommand[] = [
  { name: "hf_info", desc: "查 Hugging Face 模型信息", argHint: "模型 id，如 gpt2" },
  { name: "hf_tokenize", desc: "用 GPT-2 分词器分词", argHint: "文本" },
  { name: "weather", desc: "查天气（wttr.in 实时）", argHint: "城市，如 Bellevue" },
  { name: "fx", desc: "查汇率（Frankfurter 实时）", argHint: "如 100 USD CNY" },
  { name: "fetch", desc: "抓取网页正文摘要", argHint: "URL" },
  { name: "uuid", desc: "生成一个 UUID" },
  { name: "sha256", desc: "算文本的 SHA-256", argHint: "文本" },
];

/** 菜单里的全部命令，不唤醒机器的排前面。quiet 是 null：名单还没读到 */
export const allCommands = (
  quiet: { name: string; desc: string }[] | null,
): SlashCommand[] => [
  ...(quiet ?? []).map((s) => ({ ...s, quiet: true })),
  ...SCRIPTS.filter((c) => !quiet?.some((s) => s.name === c.name)),
];

/** 输入是不是一条认得的斜杠命令 */
export function isKnownSlashCommand(
  text: string,
  commands: SlashCommand[],
): boolean {
  const name = text.trim().match(/^\/(\S+)/)?.[1];
  return commands.some((c) => c.name === name);
}
