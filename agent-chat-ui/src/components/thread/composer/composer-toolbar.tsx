import type { ChangeEvent } from "react";
import { ArrowUp, LoaderCircle, Mic, Plus, Square } from "lucide-react";
import { parseAsBoolean, useQueryState } from "nuqs";
import { Label } from "@/components/ui/label";
import { Switch } from "@/components/ui/switch";
import { useStreamContext } from "@/providers/stream";

/** 输入框下面那排：上传、隐藏操作记录、语音、停止、发送。 */
export function ComposerToolbar({
  empty,
  onPickFiles,
  onOpenVoice,
}: {
  /** 没有文字也没有附件，不能发 */
  empty: boolean;
  onPickFiles: (e: ChangeEvent<HTMLInputElement>) => void;
  onOpenVoice: () => void;
}) {
  const stream = useStreamContext();
  return (
    <div className="flex items-center gap-1.5 pt-1">
      <Label
        htmlFor="file-input"
        title="上传 PDF 或图片"
        aria-label="上传 PDF 或图片"
        className="bg-ink/[0.06] text-ink-tertiary hover:bg-ink/[0.09] hover:text-ink inset-ring-ink/[0.08] flex size-8 cursor-pointer items-center justify-center rounded-full inset-ring-[0.5px] transition-colors"
      >
        <Plus className="size-[18px]" />
      </Label>
      <input
        id="file-input"
        type="file"
        onChange={onPickFiles}
        multiple
        accept="image/jpeg,image/png,image/gif,image/webp,application/pdf"
        className="hidden"
      />
      <HideToolCallsSwitch />
      <button
        type="button"
        aria-label="语音模式"
        title="语音模式"
        onClick={onOpenVoice}
        className="bg-ink/[0.06] text-ink-tertiary hover:bg-ink/[0.09] hover:text-ink inset-ring-ink/[0.08] ml-auto flex size-8 items-center justify-center rounded-full inset-ring-[0.5px] transition-colors"
      >
        <Mic className="size-[17px]" />
      </button>
      {(stream.isLoading || stream.stopping) && (
        <button
          key="stop"
          type="button"
          aria-label={stream.stopping ? "正在停止" : "停止"}
          title={stream.stopping ? "正在停止…" : "停止"}
          disabled={stream.stopping}
          onClick={() => void stream.stop()}
          className="bg-ink text-app flex size-8 items-center justify-center rounded-full disabled:opacity-60"
        >
          {stream.stopping ? (
            <LoaderCircle className="size-4 animate-spin" />
          ) : (
            <Square className="size-3 fill-current" />
          )}
        </button>
      )}
      {(!stream.isLoading || !empty) && (
        <button
          type="submit"
          aria-label="发送"
          title={stream.isLoading ? "发送（排队）" : "发送"}
          className="bg-ink text-app flex size-8 items-center justify-center rounded-full transition-opacity disabled:opacity-25"
          disabled={empty}
        >
          <ArrowUp className="size-[18px]" />
        </button>
      )}
    </div>
  );
}

function HideToolCallsSwitch() {
  const [hideToolCalls, setHideToolCalls] = useQueryState(
    "hideToolCalls",
    parseAsBoolean.withDefault(false),
  );
  return (
    <div className="text-ink-tertiary ml-1 flex items-center gap-2">
      <Switch
        id="render-tool-calls"
        aria-label="隐藏操作记录"
        checked={hideToolCalls ?? false}
        onCheckedChange={setHideToolCalls}
      />
      <Label
        htmlFor="render-tool-calls"
        className="text-ink-tertiary text-[13px] font-normal"
      >
        隐藏操作记录
      </Label>
    </div>
  );
}
