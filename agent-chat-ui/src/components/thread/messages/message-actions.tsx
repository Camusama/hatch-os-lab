import {
  ChevronLeft,
  ChevronRight,
  Pencil,
  RefreshCcw,
  SendHorizontal,
  XIcon,
} from "lucide-react";
import { Button } from "@/components/ui/button";
import { CopyButton } from "../copy-button";
import { DebugButton } from "../debug/debug-button";
import { TooltipIconButton } from "../tooltip-icon-button";

/** 改过旧消息、重新回答过的地方有好几个版本，左右切换。 */
export function BranchSwitcher({
  branch,
  branchOptions,
  onSelect,
  isLoading,
}: {
  branch: string | undefined;
  branchOptions: string[] | undefined;
  onSelect: (branch: string) => void;
  isLoading: boolean;
}) {
  if (!branchOptions || !branch) return null;
  const index = branchOptions.indexOf(branch);
  const go = (to: number) => {
    const target = branchOptions[to];
    if (target) onSelect(target);
  };

  return (
    <div className="flex items-center gap-2">
      <Button
        variant="ghost"
        size="icon"
        className="size-6 p-1"
        onClick={() => go(index - 1)}
        disabled={isLoading}
      >
        <ChevronLeft />
      </Button>
      <span className="text-sm">
        {index + 1} / {branchOptions.length}
      </span>
      <Button
        variant="ghost"
        size="icon"
        className="size-6 p-1"
        onClick={() => go(index + 1)}
        disabled={isLoading}
      >
        <ChevronRight />
      </Button>
    </div>
  );
}

type EditControls = {
  editing: boolean;
  start: () => void;
  cancel: () => void;
  submit: () => void;
};

/** 消息下面的一排按钮。给了 edit 才能编辑（用户消息），给了 onRegenerate 才能重新回答（助手消息）。 */
export function MessageActions({
  content,
  messageId,
  isLoading,
  edit,
  onRegenerate,
}: {
  content: string;
  messageId?: string;
  isLoading: boolean;
  edit?: EditControls;
  onRegenerate?: () => void;
}) {
  if (edit?.editing) {
    return (
      <div className="flex items-center gap-2">
        <TooltipIconButton
          disabled={isLoading}
          tooltip="取消编辑"
          variant="ghost"
          onClick={edit.cancel}
        >
          <XIcon />
        </TooltipIconButton>
        <TooltipIconButton
          disabled={isLoading}
          tooltip="提交"
          variant="secondary"
          onClick={edit.submit}
        >
          <SendHorizontal />
        </TooltipIconButton>
      </div>
    );
  }

  return (
    <div className="flex items-center gap-2">
      <CopyButton
        content={content}
        disabled={isLoading}
      />
      {onRegenerate && (
        <TooltipIconButton
          disabled={isLoading}
          tooltip="重新回答"
          variant="ghost"
          onClick={onRegenerate}
        >
          <RefreshCcw />
        </TooltipIconButton>
      )}
      {edit && (
        <TooltipIconButton
          disabled={isLoading}
          tooltip="编辑"
          variant="ghost"
          onClick={edit.start}
        >
          <Pencil />
        </TooltipIconButton>
      )}
      <DebugButton messageId={messageId} />
    </div>
  );
}
