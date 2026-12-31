import { useCallback, useEffect, useRef, useState } from "react";
import type { Message } from "@langchain/langgraph-sdk";
import { speechToText } from "@/lib/api/voice";
import { getContentString } from "@/components/thread/messages/message-content";
import { ReplySpeaker } from "./reply-speaker";
import { useUnreadReply } from "./use-unread-reply";
import { UtteranceRecorder } from "./utterance-recorder";

export type VoicePhase =
  "listening" | "recognizing" | "thinking" | "speaking" | "error";

/** 发出去之后没有新回复（比如被拦下），等这么久就接着听 */
const NO_REPLY_MS = 800;
/** 太长的回复只读开头 */
const SPOKEN_CHARS = 480;

/** 总是拿得到最新值的 ref，给隔了很久才执行的回调用 */
function useLatest<T>(value: T) {
  const ref = useRef(value);
  ref.current = value;
  return ref;
}

/** 去掉 markdown 记号，读出来才自然 */
const speakable = (text: string) =>
  text
    .replace(/\[([^\]]*)\]\([^)]*\)/g, "$1")
    .replace(/[#>*`_~|]/g, "")
    .replace(/\s+/g, " ")
    .trim()
    .slice(0, SPOKEN_CHARS);

/**
 * 听和认这一半：开麦克风 → 听到一句说完 → 本机 Whisper 识别 → onHeard。
 * 没录到话就接着听；出错停在 error，由用户点麦克风重试。
 */
function useListening(
  setPhase: (phase: VoicePhase) => void,
  onHeard: (text: string) => void,
) {
  const [recorder] = useState(() => new UtteranceRecorder());
  const [errorText, setErrorText] = useState("");
  const stopped = useRef(false);
  const latestOnHeard = useLatest(onHeard);

  const finishUtterance = useCallback(() => {
    if (recorder.finish()) setPhase("recognizing");
  }, [recorder, setPhase]);

  const listen = useCallback(
    async function listenAgain(): Promise<void> {
      if (stopped.current) return;
      const fail = (text: string) => {
        setErrorText(text);
        setPhase("error");
      };
      const recognize = async (wav: Promise<string> | null) => {
        try {
          const text = wav && (await speechToText(await wav));
          if (text) latestOnHeard.current(text);
          else void listenAgain();
        } catch {
          fail("这一句没识别成功，再说一次试试。");
        }
      };
      try {
        const recording = await recorder.start({
          silence: finishUtterance,
          recorded: recognize,
        });
        if (recording) setPhase("listening");
      } catch {
        fail("无法访问麦克风，请在浏览器里允许麦克风权限后重试。");
      }
    },
    [recorder, finishUtterance, setPhase, latestOnHeard],
  );

  /** 之后 listen 不再起作用，直到重新挂载；麦克风在卸载时放开 */
  const stop = useCallback(() => {
    stopped.current = true;
  }, []);

  useEffect(() => {
    stopped.current = false; // 开发模式会先卸载再挂载一次
    void listen();
    return () => {
      stop();
      recorder.dispose();
    };
  }, [listen, stop, recorder]);

  return { listen, finishUtterance, stop, errorText };
}

/**
 * 语音对话的循环，和打字用的是同一条线程、同一个助手：
 * 听（useListening）→ 作为普通消息发出 → 助手回复 → 读出来 → 继续听，直到用户退出。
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
  const [speaker] = useState(() => new ReplySpeaker());
  const latestPhase = useLatest(phase);
  const takeUnreadReply = useUnreadReply(messages);
  const { listen, finishUtterance, stop, errorText } = useListening(
    setPhase,
    (text) => {
      setHeard(text);
      setPhase("thinking");
      onSendText(text);
    },
  );

  // 助手回复完成后，朗读最新一条没读过的回复
  useEffect(() => {
    if (phase !== "thinking" || isLoading) return;
    const unread = takeUnreadReply(messages);
    if (!unread) {
      const timer = setTimeout(() => {
        if (latestPhase.current === "thinking") void listen();
      }, NO_REPLY_MS);
      return () => clearTimeout(timer);
    }
    const text = speakable(getContentString(unread.content, ""));
    if (!text) {
      void listen();
      return;
    }
    setReply(text);
    setPhase("speaking");
    // 读不出来不算错：文字已经在屏幕上，照样接着听
    speaker.speak(text).then(listen, listen);
  }, [
    phase,
    isLoading,
    messages,
    listen,
    takeUnreadReply,
    speaker,
    latestPhase,
  ]);

  useEffect(() => () => speaker.stop(), [speaker]);

  /** 听着时按 = 说完了；读着时按 = 打断；出错时按 = 重试 */
  const pressMic = () => {
    if (phase === "listening") finishUtterance();
    if (phase === "speaking") speaker.stop();
    if (phase === "speaking" || phase === "error") void listen();
  };

  return { phase, heard, reply, errorText, pressMic, stop };
}
