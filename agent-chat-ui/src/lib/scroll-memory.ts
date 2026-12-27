/**
 * 滚动位置记忆：每个对话（主对话、每条侧聊）各自一份，右侧任务面板按对话各一份。
 * 内存 Map + sessionStorage（刷新/换页回来也能恢复）。
 *  - top：离开时的 scrollTop
 *  - atBottom：离开时是否在底部（只有这种情况回来才贴底）
 */
export type ScrollMem = { top: number; atBottom: boolean };

const KEY = "scroll-memory:v1";
let mem: Record<string, ScrollMem> | null = null;

function load(): Record<string, ScrollMem> {
  if (mem) return mem;
  try {
    mem = JSON.parse(sessionStorage.getItem(KEY) ?? "{}") as Record<string, ScrollMem>;
  } catch {
    mem = {};
  }
  return mem;
}

let timer: ReturnType<typeof setTimeout> | undefined;
export function saveScroll(key: string, v: ScrollMem) {
  load()[key] = v;
  if (timer) return;
  timer = setTimeout(() => {
    timer = undefined;
    try {
      sessionStorage.setItem(KEY, JSON.stringify(mem));
    } catch {
      /* 配额满等：只保留内存版 */
    }
  }, 200);
}

export function getScroll(key: string): ScrollMem | undefined {
  return load()[key];
}

export function forgetScroll(key: string) {
  delete load()[key];
}

/** 把 scrollTop 设到 top；内容还在加载（scrollHeight 不够）时重试，最多 ~1.2s。 */
export function restoreTop(el: HTMLElement, top: number, done: () => void) {
  const t0 = performance.now();
  const tick = () => {
    const max = el.scrollHeight - el.clientHeight;
    if (max >= top - 1 || performance.now() - t0 > 1200) {
      el.scrollTop = Math.min(top, Math.max(0, max));
      done();
      return;
    }
    requestAnimationFrame(tick);
  };
  tick();
}

export const AT_BOTTOM_PX = 48;
export const isAtBottomEl = (el: HTMLElement) =>
  el.scrollHeight - el.scrollTop - el.clientHeight <= AT_BOTTOM_PX;
