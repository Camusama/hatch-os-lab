"use client";

import { useCallback, useEffect, useRef, useState } from "react";
import { Mic, Square, XIcon } from "lucide-react";
import type { Message } from "@langchain/langgraph-sdk";
import { cn } from "@/lib/utils";

// 原 Agent 的语音模式：同一个线程、同一个 agent。
// 说话 → 本机 Whisper 识别成文字 → 作为普通消息发进本线程 →
// agent 回复 → 本机 Piper 合成语音读出来 → 继续听。循环到手动退出。

type Phase =
  | "listening"
  | "recognizing"
  | "thinking"
  | "speaking"
  | "error";

function messageText(m: Message): string {
  const c = m.content as unknown;
  if (typeof c === "string") return c;
  if (Array.isArray(c)) {
    return c
      .filter(
        (b): b is { type: string; text: string } =>
          !!b && typeof b === "object" && (b as { type?: string }).type === "text",
      )
      .map((b) => b.text ?? "")
      .join("");
  }
  return "";
}

function speakable(text: string): string {
  return text
    .replace(/\[([^\]]*)\]\([^)]*\)/g, "$1")
    .replace(/[#>*`_~|]/g, "")
    .replace(/\s+/g, " ")
    .trim()
    .slice(0, 480);
}

function encodeWav(samples: Float32Array, sampleRate: number): ArrayBuffer {
  const buffer = new ArrayBuffer(44 + samples.length * 2);
  const view = new DataView(buffer);
  const writeStr = (off: number, s: string) => {
    for (let i = 0; i < s.length; i++) view.setUint8(off + i, s.charCodeAt(i));
  };
  writeStr(0, "RIFF");
  view.setUint32(4, 36 + samples.length * 2, true);
  writeStr(8, "WAVE");
  writeStr(12, "fmt ");
  view.setUint32(16, 16, true);
  view.setUint16(20, 1, true);
  view.setUint16(22, 1, true);
  view.setUint32(24, sampleRate, true);
  view.setUint32(28, sampleRate * 2, true);
  view.setUint16(32, 2, true);
  view.setUint16(34, 16, true);
  writeStr(36, "data");
  view.setUint32(40, samples.length * 2, true);
  for (let i = 0; i < samples.length; i++) {
    const s = Math.max(-1, Math.min(1, samples[i]));
    view.setInt16(44 + i * 2, s * 0x7fff, true);
  }
  return buffer;
}

function bufToB64(buf: ArrayBuffer): string {
  const bytes = new Uint8Array(buf);
  let bin = "";
  const chunk = 0x8000;
  for (let i = 0; i < bytes.length; i += chunk) {
    bin += String.fromCharCode(...bytes.subarray(i, i + chunk));
  }
  return btoa(bin);
}

const PHASE_TEXT: Record<Phase, string> = {
  listening: "正在听你说话，说完停顿一下就会自动发送",
  recognizing: "正在识别你说的话…",
  thinking: "Agent 思考中…",
  speaking: "正在朗读回复，点麦克风可以打断",
  error: "出了点问题，点麦克风重试",
};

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
  const [phase, setPhase] = useState<Phase>("listening");
  const [heard, setHeard] = useState("");
  const [reply, setReply] = useState("");
  const [errMsg, setErrMsg] = useState("");
  const phaseRef = useRef(phase);
  phaseRef.current = phase;
  const closedRef = useRef(false);
  const streamRef = useRef<MediaStream | null>(null);
  const ctxRef = useRef<AudioContext | null>(null);
  const recRef = useRef<MediaRecorder | null>(null);
  const chunksRef = useRef<Blob[]>([]);
  const vadTimerRef = useRef<ReturnType<typeof setInterval> | null>(null);
  const spokenRef = useRef<Set<string>>(new Set());
  const audioRef = useRef<HTMLAudioElement | null>(null);
  const onSendRef = useRef(onSendText);
  onSendRef.current = onSendText;

  // 进入语音模式时，已有的回复都算已读，不朗读
  useEffect(() => {
    messages.forEach((m) => {
      if (m.type === "ai" && m.id) spokenRef.current.add(m.id);
    });
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);

  const stopVad = useCallback(() => {
    if (vadTimerRef.current) {
      clearInterval(vadTimerRef.current);
      vadTimerRef.current = null;
    }
  }, []);

  const startListening = useCallback(async () => {
    if (closedRef.current) return;
    try {
      if (!streamRef.current) {
        streamRef.current = await navigator.mediaDevices.getUserMedia({
          audio: true,
        });
      }
      if (!ctxRef.current) ctxRef.current = new AudioContext();
      const ctx = ctxRef.current;
      await ctx.resume();
      chunksRef.current = [];
      const rec = new MediaRecorder(streamRef.current);
      recRef.current = rec;
      rec.ondataavailable = (e) => {
        if (e.data.size) chunksRef.current.push(e.data);
      };
      rec.onstop = () => {
        void processAudio();
      };
      rec.start(250);

      const src = ctx.createMediaStreamSource(streamRef.current);
      const analyser = ctx.createAnalyser();
      analyser.fftSize = 512;
      src.connect(analyser);
      const data = new Uint8Array(analyser.frequencyBinCount);
      let lastSound = Date.now();
      let hasSpoken = false;
      stopVad();
      vadTimerRef.current = setInterval(() => {
        analyser.getByteTimeDomainData(data);
        let sum = 0;
        for (let i = 0; i < data.length; i++) {
          const v = (data[i] - 128) / 128;
          sum += v * v;
        }
        if (Math.sqrt(sum / data.length) > 0.03) {
          lastSound = Date.now();
          hasSpoken = true;
        }
        if (hasSpoken && Date.now() - lastSound > 1400) {
          stopRecording();
        }
      }, 200);
      setPhase("listening");
    } catch {
      setErrMsg("无法访问麦克风，请在浏览器里允许麦克风权限后重试。");
      setPhase("error");
    }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [stopVad]);

  const stopRecording = useCallback(() => {
    stopVad();
    if (recRef.current && recRef.current.state !== "inactive") {
      setPhase("recognizing");
      recRef.current.stop();
    }
  }, [stopVad]);

  const processAudio = useCallback(async () => {
    try {
      const blob = new Blob(chunksRef.current, {
        type: recRef.current?.mimeType || "audio/webm",
      });
      if (blob.size < 3000 || !ctxRef.current) {
        void startListening();
        return;
      }
      const ab = await blob.arrayBuffer();
      const decoded = await ctxRef.current.decodeAudioData(ab.slice(0));
      const off = new OfflineAudioContext(
        1,
        Math.max(1, Math.ceil(decoded.duration * 16000)),
        16000,
      );
      const src = off.createBufferSource();
      src.buffer = decoded;
      src.connect(off.destination);
      src.start();
      const rendered = await off.startRendering();
      const wav = encodeWav(rendered.getChannelData(0), 16000);
      const r = await fetch("/api/voice", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ action: "stt", audio_b64: bufToB64(wav) }),
      });
      const d = (await r.json()) as { text?: string };
      const text = (d.text ?? "").trim();
      if (!text) {
        void startListening();
        return;
      }
      setHeard(text);
      setPhase("thinking");
      onSendRef.current(text);
    } catch {
      setErrMsg("这一句没识别成功，再说一次试试。");
      setPhase("error");
    }
  }, [startListening]);

  // agent 回复完成后，朗读最新一条没读过的回复
  useEffect(() => {
    if (phase !== "thinking" || isLoading) return;
    const ai = [...messages]
      .reverse()
      .find((m) => m.type === "ai" && m.id && !spokenRef.current.has(m.id));
    if (!ai) {
      const t = setTimeout(() => {
        if (phaseRef.current === "thinking") void startListening();
      }, 800);
      return () => clearTimeout(t);
    }
    spokenRef.current.add(ai.id as string);
    const text = speakable(messageText(ai));
    if (!text) {
      void startListening();
      return;
    }
    setReply(text);
    void (async () => {
      try {
        setPhase("speaking");
        const r = await fetch("/api/voice", {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({ action: "tts", text }),
        });
        const d = (await r.json()) as { audio_b64?: string };
        if (!d.audio_b64) throw new Error("no audio");
        const bin = Uint8Array.from(atob(d.audio_b64), (c) => c.charCodeAt(0));
        const url = URL.createObjectURL(
          new Blob([bin.buffer as ArrayBuffer], { type: "audio/wav" }),
        );
        const el = new Audio(url);
        audioRef.current = el;
        el.onended = () => {
          URL.revokeObjectURL(url);
          if (!closedRef.current) void startListening();
        };
        await el.play();
      } catch {
        if (!closedRef.current) void startListening();
      }
    })();
  }, [phase, isLoading, messages, startListening]);

  useEffect(() => {
    void startListening();
    return () => {
      closedRef.current = true;
      stopVad();
      if (recRef.current && recRef.current.state !== "inactive") {
        recRef.current.onstop = null;
        recRef.current.stop();
      }
      streamRef.current?.getTracks().forEach((t) => t.stop());
      audioRef.current?.pause();
      void ctxRef.current?.close();
    };
  }, [startListening, stopVad]);

  const handleMainButton = () => {
    if (phase === "listening") stopRecording();
    else if (phase === "speaking") {
      audioRef.current?.pause();
      void startListening();
    } else if (phase === "error") void startListening();
  };

  const handleClose = () => {
    closedRef.current = true;
    onClose();
  };

  return (
    <div className="fixed inset-0 z-50 flex items-end justify-center bg-black/50 sm:items-center">
      <div className="bg-background w-full max-w-lg space-y-5 rounded-t-2xl p-6 shadow-xl sm:rounded-2xl">
        <div className="flex items-center justify-between">
          <div className="text-base font-semibold">语音模式</div>
          <button
            onClick={handleClose}
            className="cursor-pointer"
            aria-label="退出语音模式"
          >
            <XIcon className="size-5" />
          </button>
        </div>

        <div className="flex flex-col items-center gap-4 py-2">
          <button
            onClick={handleMainButton}
            className={cn(
              "flex size-24 items-center justify-center rounded-full text-white shadow-lg transition-all",
              phase === "listening" && "animate-pulse bg-red-500",
              phase === "speaking" && "bg-blue-500",
              (phase === "recognizing" || phase === "thinking") &&
                "bg-muted-foreground",
              phase === "error" && "bg-amber-500",
            )}
            aria-label="麦克风"
          >
            {phase === "listening" ? (
              <Square className="size-9" />
            ) : (
              <Mic className="size-9" />
            )}
          </button>
          <div className="text-muted-foreground text-center text-sm">
            {phase === "error" ? errMsg : PHASE_TEXT[phase]}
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
          onClick={handleClose}
          className="bg-secondary text-secondary-foreground w-full rounded-lg py-2 text-sm"
        >
          结束语音模式
        </button>
      </div>
    </div>
  );
}
