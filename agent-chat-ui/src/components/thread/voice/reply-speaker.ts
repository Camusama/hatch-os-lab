import { textToSpeech } from "@/lib/api/voice";

/** 把一段文字读出来（本机 Piper 合成）。同一时间只读一段。 */
export class ReplySpeaker {
  private player: HTMLAudioElement | null = null;

  /** 读完才返回；合成或播放失败就抛错。中途被 stop 打断的，不会返回。 */
  async speak(text: string): Promise<void> {
    const audio = await textToSpeech(text);
    if (!audio) throw new Error("no audio");
    const bytes = Uint8Array.from(atob(audio), (c) => c.charCodeAt(0));
    const url = URL.createObjectURL(new Blob([bytes], { type: "audio/wav" }));
    const player = new Audio(url);
    this.player = player;
    const finished = new Promise<void>((resolve) => {
      player.onended = () => {
        URL.revokeObjectURL(url);
        resolve();
      };
    });
    await player.play();
    await finished;
  }

  stop() {
    this.player?.pause();
  }
}
