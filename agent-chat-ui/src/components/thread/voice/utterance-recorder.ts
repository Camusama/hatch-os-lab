import { toWavBase64 } from "./wav";

/** 音量（0–1 的均方根）超过它算在说话 */
const SPEECH_LEVEL = 0.03;
/** 说过话之后安静这么久，算这一句说完了 */
const SILENCE_MS = 1400;
const LEVEL_CHECK_MS = 200;
/** 比这还小的录音里没有话 */
const MIN_RECORDING_BYTES = 3000;

/** 一次录一句话：开麦克风，听到安静就通知，停下后交出这一句的 WAV。麦克风在多句之间一直占着。 */
export class UtteranceRecorder {
  private mic: MediaStream | null = null;
  private context: AudioContext | null = null;
  private recorder: MediaRecorder | null = null;
  private levelTimer: ReturnType<typeof setInterval> | null = null;
  /** dispose 一次加一。等用户点授权的时候窗口可能已经关了，靠它认出来 */
  private opened = 0;

  /**
   * 没有麦克风权限时抛错。recorded 收到 WAV（base64），null = 太短，没录到话。
   * 返回 false = 还没录上就被 dispose 了，麦克风已放开。
   */
  async start(on: {
    silence: () => void;
    recorded: (wav: Promise<string> | null) => void;
  }): Promise<boolean> {
    const opened = this.opened;
    const mic =
      this.mic ?? (await navigator.mediaDevices.getUserMedia({ audio: true }));
    if (opened !== this.opened) {
      release(mic);
      return false;
    }
    this.mic = mic;
    const context = (this.context ??= new AudioContext());
    await context.resume();
    if (opened !== this.opened) return false;

    const chunks: Blob[] = [];
    const recorder = new MediaRecorder(mic);
    this.recorder = recorder;
    recorder.ondataavailable = (e) => {
      if (e.data.size) chunks.push(e.data);
    };
    recorder.onstop = () => {
      const recording = new Blob(chunks, {
        type: recorder.mimeType || "audio/webm",
      });
      const tooShort = recording.size < MIN_RECORDING_BYTES;
      on.recorded(tooShort ? null : toWavBase64(recording, context));
    };
    recorder.start(250);
    this.watchForSilence(mic, context, on.silence);
    return true;
  }

  /** 停下这一句，录音经 recorded 交出。没有在录就返回 false。 */
  finish(): boolean {
    this.stopWatching();
    if (!this.recorder || this.recorder.state === "inactive") return false;
    this.recorder.stop();
    return true;
  }

  /** 放开麦克风；正在录的那句丢掉，还在等授权的那次作废。之后可以再 start。 */
  dispose() {
    this.opened += 1;
    this.stopWatching();
    if (this.recorder && this.recorder.state !== "inactive") {
      this.recorder.onstop = null;
      this.recorder.stop();
    }
    if (this.mic) release(this.mic);
    void this.context?.close();
    this.mic = this.context = this.recorder = null;
  }

  private watchForSilence(
    mic: MediaStream,
    context: AudioContext,
    onSilence: () => void,
  ) {
    const analyser = context.createAnalyser();
    analyser.fftSize = 512;
    context.createMediaStreamSource(mic).connect(analyser);
    const wave = new Uint8Array(analyser.frequencyBinCount);
    let lastSpeechAt = Date.now();
    let hasSpoken = false;
    this.stopWatching();
    this.levelTimer = setInterval(() => {
      analyser.getByteTimeDomainData(wave);
      if (rootMeanSquare(wave) > SPEECH_LEVEL) {
        lastSpeechAt = Date.now();
        hasSpoken = true;
      }
      if (hasSpoken && Date.now() - lastSpeechAt > SILENCE_MS) onSilence();
    }, LEVEL_CHECK_MS);
  }

  private stopWatching() {
    if (this.levelTimer) clearInterval(this.levelTimer);
    this.levelTimer = null;
  }
}

const release = (mic: MediaStream) =>
  mic.getTracks().forEach((track) => track.stop());

/** 8 位波形以 128 为零点 */
function rootMeanSquare(wave: Uint8Array): number {
  let sum = 0;
  for (const sample of wave) sum += ((sample - 128) / 128) ** 2;
  return Math.sqrt(sum / wave.length);
}
