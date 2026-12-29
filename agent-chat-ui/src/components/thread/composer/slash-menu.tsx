import { cn } from "@/lib/utils";
import type { SlashCommand } from "./slash-commands";

export function SlashMenu({
  matches,
  selected,
  onPick,
}: {
  matches: SlashCommand[];
  selected: number;
  onPick: (command: SlashCommand) => void;
}) {
  if (matches.length === 0) return null;
  return (
    <div
      data-testid="slash-menu"
      className="bg-menu shadow-float absolute right-0 bottom-full left-0 mb-2 max-h-80 overflow-y-auto rounded-xl p-1.5 ring-[0.5px] ring-ink/10"
    >
      {matches.map((c, i) => (
        <button
          key={c.name}
          type="button"
          className={cn(
            "flex w-full items-baseline gap-3 rounded-md px-2.5 py-1.5 text-left text-[14px]",
            i === selected ? "bg-menu-active" : "hover:bg-menu-hover",
          )}
          // 用 mousedown 而不是 click：先于输入框失焦，光标留在输入框里
          onMouseDown={(e) => {
            e.preventDefault();
            onPick(c);
          }}
        >
          <span className="font-mono text-[13px] font-medium">/{c.name}</span>
          <span className="text-ink-tertiary min-w-0 truncate text-[13px]">
            {c.desc}
            {c.argHint ? ` · 参数：${c.argHint}` : ""}
          </span>
        </button>
      ))}
      <div className="text-ink-tertiary border-t-[0.5px] border-edge mt-1 px-2.5 pt-1.5 pb-0.5 text-xs">
        选一个技能，助手会真的去跑，再把结果告诉你
      </div>
    </div>
  );
}
