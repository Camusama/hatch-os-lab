"use client";

import { useEffect, useState } from "react";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { usePreference } from "@/hooks/use-preference";
import {
  ASSISTANT_NAME_CHANGED,
  DEFAULT_ASSISTANT_NAME,
  PREFERENCE,
  speechLanguage,
} from "@/lib/preferences";
import { Label } from "@/components/ui/label";
import { Card } from "./parts";

export function VoiceAvatarSection() {
  const [name, saveName] = usePreference(
    PREFERENCE.assistantName,
    DEFAULT_ASSISTANT_NAME,
  );
  const rename = (next: string) => {
    saveName(next);
    window.dispatchEvent(new Event(ASSISTANT_NAME_CHANGED));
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
    const sample = new SpeechSynthesisUtterance(
      "你好，我是你的助手，这是一段试听。",
    );
    const voice = voices.find((v) => v.name === voiceName);
    if (voice) sample.voice = voice;
    sample.lang = voice?.lang ?? speechLanguage();
    window.speechSynthesis?.speak(sample);
  };
  return (
    <div>
      <Card title="虚拟形象">
        <Label>助手显示名</Label>
        <Input
          value={name}
          onChange={(e) => rename(e.target.value)}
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
