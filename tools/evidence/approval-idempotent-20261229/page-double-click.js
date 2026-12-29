// 在 replica.896324.xyz 的控制台里跑：等审批卡出来后，同一瞬间点两下「批准」，并记下两次请求的结果。
// 用「动手前都先问你」档的临时侧聊，让它先后运行两条 echo … >> 文件；最后看文件里每行出现几次。
window.__log = [];
const realFetch = window.fetch;
window.fetch = async (url, init) => {
  const res = await realFetch(url, init);
  if (String(url.url || url).includes("/runs/stream") && init?.method === "POST") {
    const body = JSON.parse(init.body);
    window.__log.push([res.status, JSON.stringify(body.command), body.checkpoint?.checkpoint_id,
      res.status >= 400 ? await res.clone().text() : ""]);
  }
  return res;
};
const approve = [...document.querySelector("[data-testid=approval-card]").querySelectorAll("button")]
  .find((b) => b.innerText === "批准");
approve.click();
approve.click(); // 几秒后看 window.__log
