import { PanelLeft, PanelRight, XIcon } from "lucide-react";
import type { Side } from "./side-drawer";

const SIDES = {
  left: { name: "左侧栏", icon: PanelLeft },
  right: { name: "右侧栏", icon: PanelRight },
};

/** 顶栏上开抽屉的按钮，1280 以上不显示 */
export function OpenDrawerButton({
  side,
  expanded,
  onOpen,
}: {
  side: Side;
  expanded: boolean;
  onOpen: (side: Side) => void;
}) {
  const { name, icon: Icon } = SIDES[side];
  return (
    <button
      type="button"
      data-testid={`open-${side}`}
      aria-label={`打开${name}`}
      title={`打开${name}`}
      aria-expanded={expanded}
      onClick={() => onOpen(side)}
      className="text-ink-secondary hover:text-ink hover:bg-menu-hover flex size-9 shrink-0 items-center justify-center rounded-lg xl:hidden"
    >
      <Icon className="size-[18px]" />
    </button>
  );
}

/** 抽屉里的叉。打开抽屉后焦点落在它上面，useSideDrawer 按 data-drawer-close 找它。 */
export function CloseDrawerButton({
  side,
  placement,
  onClose,
}: {
  side: Side;
  /** 摆在哪里的 class */
  placement: string;
  onClose: () => void;
}) {
  const { name } = SIDES[side];
  return (
    <button
      type="button"
      data-drawer-close={side}
      aria-label={`关闭${name}`}
      title={`关闭${name}`}
      onClick={onClose}
      className={`text-ink-secondary hover:bg-menu-hover hover:text-ink ${placement} flex size-9 items-center justify-center rounded-lg xl:hidden`}
    >
      <XIcon className="size-[18px]" />
    </button>
  );
}
