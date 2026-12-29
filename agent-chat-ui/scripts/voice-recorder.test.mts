/**
 * 语音模式的麦克风一定会放开。假的浏览器接口，不碰真麦克风：
 *   node --experimental-strip-types scripts/voice-recorder.test.mts
 */
import { registerHooks } from "node:module";

// 源码里的相对引用不带后缀，node 自己找不到
registerHooks({
  resolve: (specifier, context, next) =>
    next(/^\.\/[\w-]+$/.test(specifier) ? `${specifier}.ts` : specifier, context),
});

const tracks: { live: boolean; stop: () => void }[] = [];
const waiting: (() => void)[] = []; // 还没点「允许」的授权弹窗
const getUserMedia = () =>
  new Promise((resolve) =>
    waiting.push(() => {
      const track = { live: true, stop: () => void (track.live = false) };
      tracks.push(track);
      resolve({ getTracks: () => [track] });
    }),
  );
Object.defineProperty(globalThis, "navigator", { value: { mediaDevices: { getUserMedia } } });

let running = 0;
class FakeRecorder {
  state = "inactive";
  mimeType = "";
  ondataavailable: unknown = null;
  onstop: (() => void) | null = null;
  start() {
    this.state = "recording";
    running++;
  }
  stop() {
    this.state = "inactive";
    running--;
    this.onstop?.();
  }
}
class FakeContext {
  resume = async () => {};
  close = async () => {};
  createAnalyser = () => ({ frequencyBinCount: 1, getByteTimeDomainData: () => {} });
  createMediaStreamSource = () => ({ connect: () => {} });
}
Object.assign(globalThis, { MediaRecorder: FakeRecorder, AudioContext: FakeContext });

const path = process.env.RECORDER ?? "../src/components/thread/voice/utterance-recorder.ts";
const { UtteranceRecorder } = await import(path);

let bad = 0;
const check = (name: string, got: unknown, want: unknown) => {
  const ok = JSON.stringify(got) === JSON.stringify(want);
  if (!ok) bad++;
  console.log(ok ? "过  " : `不过 ${JSON.stringify(got)} ≠ ${JSON.stringify(want)} `, name);
};
const on = { silence: () => {}, recorded: () => {} };
const live = () => tracks.filter((t) => t.live).length;
const settle = () => new Promise((resolve) => setTimeout(resolve, 5));

const closedWhileAsking = new UtteranceRecorder();
void closedWhileAsking.start(on);
closedWhileAsking.dispose();
waiting.shift()!();
await settle();
check("授权弹窗期间关掉窗口，之后点允许：麦克风不留、没有在录", [live(), running], [0, 0]);

const normal = new UtteranceRecorder();
void normal.start(on);
waiting.shift()!();
await settle();
check("正常打开：占着一个麦克风，正在录", [live(), running], [1, 1]);
normal.dispose();
check("关掉后全部放开", [live(), running], [0, 0]);

const remounted = new UtteranceRecorder(); // 开发模式：挂载 → 卸载 → 再挂载
void remounted.start(on);
remounted.dispose();
void remounted.start(on);
waiting.splice(0).forEach((allow) => allow());
await settle();
check("卸载后重新挂载：只占一个麦克风，正在录", [live(), running], [1, 1]);
remounted.dispose();
check("再关掉也全部放开", [live(), running], [0, 0]);

console.log(bad ? `${bad} 条不过` : "全过");
process.exit(bad ? 1 : 0);
