import { MoonIcon, ZapIcon } from "lucide-react";
import { cn } from "@/lib/utils";
import type { SlashCommand } from "./slash-commands";

/** 两组技能：唤不唤醒机器一眼看得出。名单和顺序由 slash-commands.ts 定，这里只在换组处加标题 */
export function SlashMenu({
  matches,
  selected,
  quietMissing,
  onPick,
}: {
  matches: SlashCommand[];
  selected: number;
  /** 不唤醒机器的那一组没读到 */
  quietMissing: boolean;
  onPick: (command: SlashCommand) => void;
}) {
  if (matches.length === 0) return null;
  return (
    <div
      data-testid="slash-menu"
      className="bg-menu shadow-float ring-ink/10 absolute right-0 bottom-full left-0 mb-2 flex max-h-[min(26rem,60dvh)] flex-col rounded-xl ring-[0.5px]"
    >
      <div className="min-h-0 overflow-y-auto p-1.5">
        {matches.map((c, i) => (
          <div key={c.name}>
            {(i === 0 || !!matches[i - 1].quiet !== !!c.quiet) && (
              <GroupTitle quiet={!!c.quiet} />
            )}
            <Item
              command={c}
              active={i === selected}
              onPick={onPick}
            />
          </div>
        ))}
      </div>
      <div className="text-ink-tertiary border-edge border-t-[0.5px] px-4 py-2 text-xs">
        {matches[selected].quiet
          ? "只从固定存储里读，睡着的机器继续睡；这一轮助手没有跑命令的工具"
          : "会把选中的那台机器唤醒，真的去跑，再把结果告诉你"}
        {quietMissing && "（不唤醒 VM 的技能暂时读不到）"}
      </div>
    </div>
  );
}

function GroupTitle({ quiet }: { quiet: boolean }) {
  const Icon = quiet ? MoonIcon : ZapIcon;
  return (
    <div
      data-testid={quiet ? "slash-quiet" : "slash-wakes"}
      className={cn(
        "flex items-center gap-1.5 px-2.5 pt-1.5 pb-1 text-xs font-medium",
        quiet ? "text-success" : "text-warning",
      )}
    >
      <Icon
        className="size-3.5"
        aria-hidden
      />
      {quiet ? "不唤醒 VM" : "会唤醒 VM"}
      <span className="text-ink-tertiary font-normal">
        {quiet ? "只读固定存储" : "要在机器里跑脚本"}
      </span>
    </div>
  );
}

function Item({
  command: c,
  active,
  onPick,
}: {
  command: SlashCommand;
  active: boolean;
  onPick: (command: SlashCommand) => void;
}) {
  return (
    <button
      type="button"
      // 上下键选到看不见的地方时跟过去
      ref={(el) => {
        if (active) el?.scrollIntoView({ block: "nearest" });
      }}
      className={cn(
        "flex w-full items-baseline gap-3 rounded-md px-2.5 py-1.5 text-left text-[14px]",
        active ? "bg-menu-active" : "hover:bg-menu-hover",
      )}
      // 用 mousedown 而不是 click：先于输入框失焦，光标留在输入框里
      onMouseDown={(e) => {
        e.preventDefault();
        onPick(c);
      }}
    >
      <span className="shrink-0 font-mono text-[13px] font-medium">
        /{c.name}
      </span>
      <span
        className="text-ink-tertiary min-w-0 truncate text-[13px]"
        title={c.desc}
      >
        {c.desc}
        {c.argHint ? ` · 参数：${c.argHint}` : ""}
      </span>
    </button>
  );
}
