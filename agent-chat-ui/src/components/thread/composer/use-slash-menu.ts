import { type KeyboardEvent, useEffect, useMemo, useState } from "react";
import { loadQuietSkills } from "@/lib/api/system";
import { allCommands, type SlashCommand } from "./slash-commands";

/** 输入框里正在打「/名字」时的候选菜单：哪些匹配、选中哪一个、上下键和回车怎么响应。 */
export function useSlashMenu(input: string, onPick: (command: SlashCommand) => void) {
  const [cursor, setCursor] = useState(0);
  const [quiet, setQuiet] = useState<{ name: string; desc: string }[] | null>(
    null,
  );
  const typing = input.match(/^\/(\S*)$/);
  const opened = !!typing;
  // 每次打出「/」都现问：说明书是能随时增删改的
  useEffect(() => {
    if (!opened) return;
    // 菜单收起后名单才到也要留着：打得快的人发送时还要靠它认命令
    loadQuietSkills()
      .then(setQuiet)
      .catch(() => setQuiet(null)); // 读不到就如实说读不到，脚本那一组照常
  }, [opened]);
  const commands = useMemo(() => allCommands(quiet), [quiet]);
  const matches = typing
    ? commands.filter((c) => c.name.startsWith(typing[1]))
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

  return { commands, quietMissing: !quiet, matches, selected, handleKey, resetCursor: () => setCursor(0) };
}
