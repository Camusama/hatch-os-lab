import { api } from "./client";

export const speechToText = async (audioB64: string) =>
  (
    (
      await api<{ text?: string }>("voice", {
        method: "POST",
        body: { action: "stt", audio_b64: audioB64 },
      })
    ).text ?? ""
  ).trim();
export const textToSpeech = async (text: string) =>
  (
    await api<{ audio_b64?: string }>("voice", {
      method: "POST",
      body: { action: "tts", text },
    })
  ).audio_b64;
