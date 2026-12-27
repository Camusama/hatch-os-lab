/**
 * 斜杠技能：对话里打 / 唤出的命令，背后是 sandbox 技能库里的真脚本。
 * 输入 /名字 参数 会作为普通消息发给主 agent，由 agent 调 run_skill 执行
 * （技能是 agent 的工具），结果先回到 agent，由它用对话方式回应；
 * 原始输出收在工具调用详情里，正文不贴原始转储。
 * runSlashSkill 保留给调试/直连，对话主路径不再使用。
 */
export type SlashCommand = {
  name: string;
  skill: string;
  desc: string;
  argHint?: string;
};

export const SLASH_COMMANDS: SlashCommand[] = [
  { name: "hf_info", skill: "hf_info.py", desc: "查 Hugging Face 模型信息", argHint: "模型 id，如 gpt2" },
  { name: "hf_tokenize", skill: "hf_tokenize.py", desc: "用 GPT-2 分词器分词", argHint: "文本" },
  { name: "weather", skill: "weather.py", desc: "查天气（wttr.in 实时）", argHint: "城市，如 Bellevue" },
  { name: "fx", skill: "fx.py", desc: "查汇率（Frankfurter 实时）", argHint: "如 100 USD CNY" },
  { name: "fetch", skill: "fetch.py", desc: "抓取网页正文摘要", argHint: "URL" },
  { name: "uuid", skill: "uuid.py", desc: "生成一个 UUID" },
  { name: "sha256", skill: "sha256.py", desc: "算文本的 SHA-256", argHint: "文本" },
];

export function parseSlash(
  text: string,
): { cmd: SlashCommand; args: string } | null {
  const m = text.trim().match(/^\/(\S+)\s*([\s\S]*)$/);
  if (!m) return null;
  const cmd = SLASH_COMMANDS.find((c) => c.name === m[1]);
  return cmd ? { cmd, args: m[2] ?? "" } : null;
}

export async function runSlashSkill(
  skill: string,
  args: string,
): Promise<{ exit: number | null; output: string }> {
  const r = await fetch("/api/skills", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ skill, args }),
  });
  const d = await r.json();
  if (!r.ok) throw new Error(d.error ?? `技能执行失败（${r.status}）`);
  return d;
}
