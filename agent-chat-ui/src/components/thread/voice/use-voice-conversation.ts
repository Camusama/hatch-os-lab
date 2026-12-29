import { useCallback, useEffect, useRef, useState } from "react";
import type { Message } from "@langchain/langgraph-sdk";
import { speechToText, textToSpeech } from "@/lib/api/voice";
import { getContentString } from "../message-content";
import { UtteranceRecorder } from "./utterance-recorder";

export type VoicePhase =
  "listening" | "recognizing" | "thinking" | "speaking" | "error";

/** 发出去之后没有新回复（比如被拦下），等这么久就接着听 */
const NO_REPLY_MS = 800;
/** 太长的回复只读开头 */
const SPOKEN_CHARS = 480;

/** 去掉 markdown 记号，读出来才自然 */
const speakable = (text: string) =>
  text
    .replace(/\[([^\]]*)\]\([^)]*\)/g, "$1")
    .replace(/[#>*`_~|]/g, "")
    .replace(/\s+/g, " ")
    .trim()
    .slice(0, SPOKEN_CHARS);

/**
 * 语音对话的循环，和打字用的是同一条线程、同一个助手：
 * 说话 → 本机 Whisper 识别成文字 → 作为普通消息发出 → 助手回复 → 本机 Piper 合成语音读出来 → 继续听。
 * 循环到用户手动退出。
 */
export function useVoiceConversation({
  messages,
  isLoading,
  onSendText,
}: {
  messages: Message[];
  isLoading: boolean;
  onSendText: (text: string) => void;
}) {
  const [phase, setPhase] = useState<VoicePhase>("listening");
  const [heard, setHeard] = useState("");
  const [reply, setReply] = useState("");
  const [errorText, setErrorText] = useState("");
  const [recorder] = useState(() => new UtteranceRecorder());
  const player = useRef<HTMLAudioElement | null>(null);
  const spokenIds = useRef(new Set<string>());
  // 下面几个在异步回调里读，要读到当时最新的值
  const stopped = useRef(false);
  const phaseRef = useRef(phase);
  phaseRef.current = phase;
  const sendRef = useRef(onSendText);
  sendRef.current = onSendText;

  const fail = useCallback((text: string) => {
    setErrorText(text);
    setPhase("error");
  }, []);

  const finishUtterance = useCallback(() => {
    if (recorder.finish()) setPhase("recognizing");
  }, [recorder]);

  const listen = useCallback(
    async function listenAgain(): Promise<void> {
      if (stopped.current) return;
      const recognize = async (wav: Promise<string> | null) => {
        try {
          const text = wav && (await speechToText(await wav));
          if (!text) {
            void listenAgain();
            return;
          }
          setHeard(text);
          setPhase("thinking");
          sendRef.current(text);
        } catch {
          fail("这一句没识别成功，再说一次试试。");
        }
      };
      try {
        await recorder.start({ silence: finishUtterance, recorded: recognize });
        setPhase("listening");
      } catch {
        fail("无法访问麦克风，请在浏览器里允许麦克风权限后重试。");
      }
    },
    [recorder, finishUtterance, fail],
  );

  const speak = useCallback(
    async (text: string) => {
      const resume = () => {
        if (!stopped.current) void listen();
      };
      try {
        setPhase("speaking");
        const audio = await textToSpeech(text);
        if (!audio) throw new Error("no audio");
        const bytes = Uint8Array.from(atob(audio), (c) => c.charCodeAt(0));
        const url = URL.createObjectURL(
          new Blob([bytes], { type: "audio/wav" }),
        );
        player.current = new Audio(url);
        player.current.onended = () => {
          URL.revokeObjectURL(url);
          resume();
        };
        await player.current.play();
      } catch {
        resume(); // 读不出来不算错：文字已经在屏幕上，接着听
      }
    },
    [listen],
  );

  // 进入语音模式时，已有的回复都算已读，不朗读
  useEffect(() => {
    messages.forEach((m) => {
      if (m.type === "ai" && m.id) spokenIds.current.add(m.id);
    });
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);

  // 助手回复完成后，朗读最新一条没读过的回复
  useEffect(() => {
    if (phase !== "thinking" || isLoading) return;
    const unread = messages.findLast(
      (m) => m.type === "ai" && !!m.id && !spokenIds.current.has(m.id),
    );
    if (!unread) {
      const timer = setTimeout(() => {
        if (phaseRef.current === "thinking") void listen();
      }, NO_REPLY_MS);
      return () => clearTimeout(timer);
    }
    spokenIds.current.add(unread.id!);
    const text = speakable(getContentString(unread.content, ""));
    if (!text) {
      void listen();
      return;
    }
    setReply(text);
    void speak(text);
  }, [phase, isLoading, messages, listen, speak]);

  useEffect(() => {
    void listen();
    return () => {
      stopped.current = true;
      recorder.dispose();
      player.current?.pause();
    };
  }, [listen, recorder]);

  /** 听着时按 = 说完了；读着时按 = 打断；出错时按 = 重试 */
  const pressMic = () => {
    if (phase === "listening") finishUtterance();
    if (phase === "speaking") player.current?.pause();
    if (phase === "speaking" || phase === "error") void listen();
  };

  return {
    phase,
    heard,
    reply,
    errorText,
    pressMic,
    stop: () => {
      stopped.current = true;
    },
  };
}
