"use client";

import { useRef, useState } from "react";
import { Button } from "@/components/ui/button";
import { speechLanguage } from "@/lib/preferences";
import { toast } from "sonner";
import { Card, Row } from "./parts";

export function VoiceInputSection() {
  const [text, setText] = useState("");
  const [listening, setListening] = useState(false);
  const recognitionRef = useRef<any>(null);
  const toggle = () => {
    const Recognition =
      (window as any).SpeechRecognition ||
      (window as any).webkitSpeechRecognition;
    if (!Recognition) {
      toast.error("当前浏览器不支持语音识别");
      return;
    }
    if (listening) {
      recognitionRef.current?.stop();
      setListening(false);
      return;
    }
    const recognition = new Recognition();
    recognition.lang = speechLanguage();
    recognition.interimResults = true;
    recognition.onresult = (e: any) => {
      setText(
        Array.from(e.results)
          .map((r: any) => r[0].transcript)
          .join(""),
      );
    };
    recognition.onend = () => setListening(false);
    recognitionRef.current = recognition;
    recognition.start();
    setListening(true);
  };
  return (
    <div>
      <Card title="语音输入">
        <Row
          label="识别语言"
          value="中文（zh-CN）"
        />
        <Row
          label="识别方式"
          value="浏览器自带的语音识别"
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
