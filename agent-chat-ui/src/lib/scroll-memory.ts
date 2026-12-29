/**
 * 滚动位置记忆：每个 key 一份，存内存和 sessionStorage，刷新、换页回来也能恢复。
 * 现在只有右侧任务面板用（按对话各一份）；聊天区打开时一律贴底，不记。
 */
const STORAGE_KEY = "scroll-memory:v1";
const WRITE_EVERY_MS = 200;
const RESTORE_TIMEOUT_MS = 1200;

let positions: Record<string, { top: number }> | null = null;

function load() {
  if (positions) return positions;
  try {
    positions = JSON.parse(sessionStorage.getItem(STORAGE_KEY) ?? "{}");
  } catch {
    positions = {}; // 存坏了就当没记过
  }
  return positions!;
}

let writeTimer: ReturnType<typeof setTimeout> | undefined;
export function saveScroll(key: string, top: number) {
  load()[key] = { top };
  if (writeTimer) return;
  writeTimer = setTimeout(() => {
    writeTimer = undefined;
    try {
      sessionStorage.setItem(STORAGE_KEY, JSON.stringify(positions));
    } catch {
      /* 配额满等：只保留内存版 */
    }
  }, WRITE_EVERY_MS);
}

export const savedScroll = (key: string): number | undefined =>
  load()[key]?.top;

/** 把 scrollTop 设到 top；内容还在加载、高度不够时逐帧重试，超时就放到能到的最低处。 */
export function restoreScroll(el: HTMLElement, top: number, done: () => void) {
  const startedAt = performance.now();
  const tryNow = () => {
    const max = el.scrollHeight - el.clientHeight;
    const timedOut = performance.now() - startedAt > RESTORE_TIMEOUT_MS;
    if (max >= top - 1 || timedOut) {
      el.scrollTop = Math.min(top, Math.max(0, max));
      done();
      return;
    }
    requestAnimationFrame(tryNow);
  };
  tryNow();
}
