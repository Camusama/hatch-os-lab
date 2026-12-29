import { SquarePen } from "lucide-react";
import { useHub } from "@/providers/hub";
import { HEADER_H, type Side } from "../side-drawer";
import { OpenDrawerButton } from "../side-drawer-buttons";
import { TooltipIconButton } from "../tooltip-icon-button";

export function ChatHeader({
  title,
  drawer,
  onOpenDrawer,
  onGoToMain,
}: {
  title: string;
  drawer: Side | null;
  onOpenDrawer: (side: Side) => void;
  onGoToMain: () => void;
}) {
  const hub = useHub();
  return (
    <header
      data-testid="chat-header"
      style={{ height: HEADER_H }}
      className="relative z-10 flex shrink-0 items-center justify-between gap-3 px-3 xl:px-4"
    >
      <div className="flex min-w-0 items-center gap-1">
        <span
          data-testid="header-avatar"
          role="img"
          aria-label="Muse 头像"
          className="bg-ink text-app mr-1 flex size-8 shrink-0 items-center justify-center rounded-full text-[15px] leading-none font-semibold select-none xl:hidden"
        >
          M
        </span>
        <OpenDrawerButton
          side="left"
          expanded={drawer === "left"}
          onOpen={onOpenDrawer}
        />
        <button
          className="flex min-w-0 cursor-pointer items-center gap-2 rounded-lg px-2 py-1 text-[15px] font-medium hover:bg-menu-hover"
          onClick={onGoToMain}
          title="回到主对话"
        >
          <span className="truncate">{title}</span>
        </button>
      </div>
      <div className="flex shrink-0 items-center gap-1">
        <TooltipIconButton
          tooltip="新建空白侧聊"
          variant="ghost"
          className="text-ink-secondary hover:text-ink size-8 rounded-lg"
          onClick={() => void hub.createSide()}
        >
          <SquarePen className="size-[18px]" />
        </TooltipIconButton>
        <OpenDrawerButton
          side="right"
          expanded={drawer === "right"}
          onOpen={onOpenDrawer}
        />
      </div>
    </header>
  );
}
