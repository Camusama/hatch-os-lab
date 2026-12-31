/**
 * 正在跑的命令到目前为止说了什么，按工具调用编号记着（后端 agent/compute/live.py 边跑边推）。
 * 刷新、换对话再回来会把这一轮从头重放，所以每段都带着它从第几个字开始，听过的不会接两遍。
 */
export type CommandOutput = {
  type: "command_output";
  call: string;
  at: number;
  text: string;
};

const KEEP = 30; // 只记最近这么多次调用
const heard = new Map<string, string>();
const listeners = new Set<() => void>();

export const isCommandOutput = (event: unknown): event is CommandOutput =>
  (event as Partial<CommandOutput> | null)?.type === "command_output";

export function hear({ call, at, text }: CommandOutput) {
  const before = heard.get(call) ?? "";
  if (at + text.length <= before.length) return;
  heard.set(call, before.slice(0, at) + text);
  if (heard.size > KEEP) heard.delete(heard.keys().next().value!);
  listeners.forEach((changed) => changed());
}

export const outputOf = (call: string) => heard.get(call) ?? "";

export function onOutput(changed: () => void) {
  listeners.add(changed);
  return () => {
    listeners.delete(changed);
  };
}
