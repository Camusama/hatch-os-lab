import { type KeyboardEvent, useState } from "react";
import { SLASH_COMMANDS, type SlashCommand } from "./slash-commands";

/** 输入框里正在打「/名字」时的候选菜单：哪些匹配、选中哪一个、上下键和回车怎么响应。 */
export function useSlashMenu(input: string, onPick: (command: SlashCommand) => void) {
  const [cursor, setCursor] = useState(0);
  const typing = input.match(/^\/(\S*)$/);
  const matches = typing
    ? SLASH_COMMANDS.filter((c) => c.name.startsWith(typing[1]))
    : [];
  const selected = Math.min(cursor, matches.length - 1);

  /** 菜单用掉了这个按键就返回 true，输入框不再处理它 */
  const handleKey = (e: KeyboardEvent): boolean => {
    if (matches.length === 0) return false;
    if (e.key === "ArrowDown" || e.key === "ArrowUp") {
      e.preventDefault();
      const step = e.key === "ArrowDown" ? 1 : -1;
      setCursor((i) => (i + step + matches.length) % matches.length);
      return true;
    }
    if (e.key === "Enter" && !e.shiftKey) {
      e.preventDefault();
      onPick(matches[selected]);
      return true;
    }
    return false;
  };

  return { matches, selected, handleKey, resetCursor: () => setCursor(0) };
}
