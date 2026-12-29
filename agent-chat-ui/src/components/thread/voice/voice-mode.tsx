"use client";

import { Mic, Square, XIcon } from "lucide-react";
import type { Message } from "@langchain/langgraph-sdk";
import { cn } from "@/lib/utils";
import {
  useVoiceConversation,
  type VoicePhase,
} from "./use-voice-conversation";

const PHASE_TEXT: Record<Exclude<VoicePhase, "error">, string> = {
  listening: "正在听你说话，说完停顿一下就会自动发送",
  recognizing: "正在识别你说的话…",
  thinking: "正在想…",
  speaking: "正在朗读回复，点麦克风可以打断",
};

/** 语音模式的弹层。怎么听、怎么读、什么时候轮到谁，见 useVoiceConversation。 */
export function VoiceMode({
  messages,
  isLoading,
  onSendText,
  onClose,
}: {
  messages: Message[];
  isLoading: boolean;
  onSendText: (text: string) => void;
  onClose: () => void;
}) {
  const { phase, heard, reply, errorText, pressMic, stop } =
    useVoiceConversation({ messages, isLoading, onSendText });
  const close = () => {
    stop();
    onClose();
  };

  return (
    <div className="fixed inset-0 z-50 flex items-end justify-center bg-black/50 sm:items-center">
      <div className="bg-background w-full max-w-lg space-y-5 rounded-t-2xl p-6 shadow-xl sm:rounded-2xl">
        <div className="flex items-center justify-between">
          <div className="text-base font-semibold">语音模式</div>
          <button
            onClick={close}
            className="cursor-pointer"
            aria-label="退出语音模式"
          >
            <XIcon className="size-5" />
          </button>
        </div>

        <div className="flex flex-col items-center gap-4 py-2">
          <MicButton
            phase={phase}
            onPress={pressMic}
          />
          <div className="text-muted-foreground text-center text-sm">
            {phase === "error" ? errorText : PHASE_TEXT[phase]}
          </div>
        </div>

        {(heard || reply) && (
          <div className="space-y-2 text-sm">
            {heard && (
              <div className="bg-muted rounded-lg p-3">
                <span className="text-muted-foreground">你说：</span>
                {heard}
              </div>
            )}
            {reply && (
              <div className="bg-muted rounded-lg p-3">
                <span className="text-muted-foreground">回复：</span>
                {reply}
              </div>
            )}
          </div>
        )}

        <button
          onClick={close}
          className="bg-secondary text-secondary-foreground w-full rounded-lg py-2 text-sm"
        >
          结束语音模式
        </button>
      </div>
    </div>
  );
}

function MicButton({
  phase,
  onPress,
}: {
  phase: VoicePhase;
  onPress: () => void;
}) {
  return (
    <button
      onClick={onPress}
      className={cn(
        "flex size-24 items-center justify-center rounded-full text-white shadow-lg transition-all",
        phase === "listening" && "bg-danger animate-pulse",
        phase === "speaking" && "bg-brand",
        (phase === "recognizing" || phase === "thinking") &&
          "bg-muted-foreground",
        phase === "error" && "bg-warning",
      )}
      aria-label="麦克风"
    >
      {phase === "listening" ? (
        <Square className="size-9" />
      ) : (
        <Mic className="size-9" />
      )}
    </button>
  );
}
