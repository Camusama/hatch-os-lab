"use client";

import { useEffect, useRef, useState } from "react";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { Label } from "@/components/ui/label";
import { toast } from "sonner";
import { Card, Row, usePref } from "./shared";

export function VoiceInputSection() {
  const [text, setText] = useState("");
  const [listening, setListening] = useState(false);
  const recRef = useRef<any>(null);
  const toggle = () => {
    const SR =
      (window as any).SpeechRecognition ||
      (window as any).webkitSpeechRecognition;
    if (!SR) {
      toast.error("当前浏览器不支持语音识别");
      return;
    }
    if (listening) {
      recRef.current?.stop();
      setListening(false);
      return;
    }
    const rec = new SR();
    rec.lang =
      localStorage.getItem("replica-lang") === "English" ? "en-US" : "zh-CN";
    rec.interimResults = true;
    rec.onresult = (e: any) => {
      const s = Array.from(e.results)
        .map((r: any) => r[0].transcript)
        .join("");
      setText(s);
    };
    rec.onend = () => setListening(false);
    recRef.current = rec;
    rec.start();
    setListening(true);
  };
  return (
    <div>
      <Card title="语音输入">
        <Row
          k="识别语言"
          v="中文（zh-CN）"
        />
        <Row
          k="识别方式"
          v="浏览器自带的语音识别"
        />
        <div className="mt-3 flex gap-2">
          <Button
            size="sm"
            onClick={toggle}
          >
            {listening ? "停止聆听" : "开始说话"}
          </Button>
        </div>
        <textarea
          className="bg-background mt-3 h-24 w-full rounded-md border p-2 text-sm"
          value={text}
          onChange={(e) => setText(e.target.value)}
          placeholder="识别结果会出现在这里"
        />
      </Card>
    </div>
  );
}

export function VoiceAvatarSection() {
  const [name, setNameRaw] = usePref("replica-assistant-name", "主助手");
  const setName = (v: string) => {
    setNameRaw(v);
    window.dispatchEvent(new Event("replica-name-changed"));
  };
  const [voices, setVoices] = useState<SpeechSynthesisVoice[]>([]);
  const [voiceName, setVoiceName] = useState("");
  useEffect(() => {
    const load = () => setVoices(window.speechSynthesis?.getVoices() ?? []);
    load();
    window.speechSynthesis?.addEventListener("voiceschanged", load);
    return () =>
      window.speechSynthesis?.removeEventListener("voiceschanged", load);
  }, []);
  const speak = () => {
    const u = new SpeechSynthesisUtterance(
      "你好，我是你的助手，这是一段试听。",
    );
    const v = voices.find((x) => x.name === voiceName);
    if (v) u.voice = v;
    u.lang =
      v?.lang ??
      (localStorage.getItem("replica-lang") === "English" ? "en-US" : "zh-CN");
    window.speechSynthesis?.speak(u);
  };
  return (
    <div>
      <Card title="虚拟形象">
        <Label>助手显示名</Label>
        <Input
          value={name}
          onChange={(e) => setName(e.target.value)}
          className="mt-1"
        />
        <p className="text-muted-foreground mt-2 text-xs">
          只保存在这个浏览器里。
        </p>
      </Card>
      <Card title="声音（浏览器自带）">
        <div className="flex flex-wrap gap-2">
          {voices.slice(0, 12).map((v) => (
            <Button
              key={v.name}
              size="sm"
              variant={voiceName === v.name ? "default" : "outline"}
              onClick={() => setVoiceName(v.name)}
            >
              {v.name}（{v.lang}）
            </Button>
          ))}
        </div>
        <Button
          size="sm"
          className="mt-3"
          onClick={speak}
        >
          试听
        </Button>
      </Card>
    </div>
  );
}
