/**
 * 斜杠技能：对话里打 / 唤出的命令，背后是 sandbox 技能库里的真脚本。
 * 输入 /名字 参数 会作为普通消息发给主 agent，由 agent 调 run_skill 执行
 * （技能是 agent 的工具），结果先回到 agent，由它用对话方式回应；
 * 原始输出收在工具调用详情里，正文不贴原始转储。
 */
export type SlashCommand = {
  name: string;
  desc: string;
  argHint?: string;
};

export const SLASH_COMMANDS: SlashCommand[] = [
  { name: "hf_info", desc: "查 Hugging Face 模型信息", argHint: "模型 id，如 gpt2" },
  { name: "hf_tokenize", desc: "用 GPT-2 分词器分词", argHint: "文本" },
  { name: "weather", desc: "查天气（wttr.in 实时）", argHint: "城市，如 Bellevue" },
  { name: "fx", desc: "查汇率（Frankfurter 实时）", argHint: "如 100 USD CNY" },
  { name: "fetch", desc: "抓取网页正文摘要", argHint: "URL" },
  { name: "uuid", desc: "生成一个 UUID" },
  { name: "sha256", desc: "算文本的 SHA-256", argHint: "文本" },
];

/** 输入是不是一条认得的斜杠命令 */
export function isKnownSlashCommand(text: string): boolean {
  const name = text.trim().match(/^\/(\S+)/)?.[1];
  return SLASH_COMMANDS.some((c) => c.name === name);
}
