// 在 replica.896324.xyz 的控制台里跑（对话停在要测的侧聊）：审批卡一弹出立刻点「批准」，并记下每次续跑带的历史位置。
window.__req = []; window.__seen = [];
const realFetch = window.fetch;
window.fetch = async (url, init) => {
  const res = await realFetch(url, init);
  // 页面重读历史拖慢 2.5 秒（相当于网慢），让它必现；去掉这行就看时机
  if (String(url.url || url).includes("/history")) await new Promise((f) => setTimeout(f, 2500));
  if (String(url.url || url).includes("/runs/stream") && init?.method === "POST") {
    const body = JSON.parse(init.body);
    window.__req.push([res.status, Object.keys(body.command?.resume || {}).join(), body.checkpoint?.checkpoint_id || null]);
  }
  return res;
};
let last = null;
setInterval(() => {
  const card = document.querySelector("[data-testid=approval-card]");
  if (!card || card.innerText === last) return;
  const approve = [...card.querySelectorAll("button")].find((b) => b.innerText.trim() === "批准");
  if (!approve || approve.disabled) return;
  last = card.innerText;
  window.__seen.push([new Date().toISOString().slice(11, 23), card.innerText.replace(/\n/g, " ").slice(0, 110)]);
  approve.click();
}, 15);
