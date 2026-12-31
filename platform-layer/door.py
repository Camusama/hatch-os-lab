"""容器面板（Dockge）的门：VM 醒着就原样搬字节；睡着时自己答一张「正在叫醒」的网页。

和 relay.py 的差别：睡着时要看请求头，才分得出「人打开了网页」和「忘关的旧标签页在重连」。
只有前者叫醒 VM，否则一个忘关的标签页会让它永远睡不下。请求头看完就扔，不记日志。
"""
import asyncio
import time

from relay import Service
from vm import VMError

HEAD_WAIT_S = 5
SAYS = {"asleep": "计算 VM 睡着了。刷新这个页面就会叫醒它。",
        "going_to_sleep": "计算 VM 正在睡下，停稳后会马上叫醒。",
        "waking": "正在叫醒计算 VM，一般要十几秒，好了会自动进入。",
        "awake": "计算 VM 醒了，正在进入。"}
PAGE = """<!doctype html><html lang="zh-CN"><meta charset="utf-8"><title>正在叫醒计算 VM</title>
<meta name="viewport" content="width=device-width"><meta name="color-scheme" content="light dark">
<style>body{font:16px/1.7 system-ui;max-width:30em;margin:22vh auto 0;padding:0 1.5em}h1{font-size:1.3em}
small{opacity:.7}</style>
<h1>容器面板在计算 VM 里</h1><p id="say" role="status">__SAY__</p>
<p><small>它没人用时会自动休眠。文件存在 Cloudflare R2，不受影响。</small></p>
<script>
const say = document.getElementById("say");
async function look() {
  try {
    const r = await fetch("/", {cache: "no-store"});
    if (r.ok) return location.reload();
    if (r.headers.has("x-vm-state")) say.textContent = await r.text();
  } catch { /* 刚醒时可能连不上，下一轮再看 */ }
  setTimeout(look, 1500);
}
setTimeout(look, 1500);
</script></html>"""


def opened_by_person(head):
    """浏览器给「在标签页里打开网页」的请求带这个头；脚本、重连、内嵌框和 curl 都没有。"""
    lines = head.lower().split(b"\r\n")
    return lines[0].startswith(b"get ") and b"sec-fetch-dest: document" in lines


class PageDoor(Service):
    """不算「还有连接在用」：开着的标签页不拦着 VM 休眠。新来的连接只刷新一下活动时间。"""

    def __init__(self, name, listen, upstream, gate, log):
        super().__init__(name, listen, upstream, False, gate, log)

    async def _accept(self, reader, writer):
        if self.gate.is_awake():
            self.gate.last_traffic = time.time()
            await super()._accept(reader, writer)
            return
        try:
            head = await asyncio.wait_for(reader.readuntil(b"\r\n\r\n"), HEAD_WAIT_S)
            person = opened_by_person(head)
            if person:
                self._wake_soon()
                await asyncio.sleep(0)   # 让状态先变成「正在叫醒」，网页上写的才对
            writer.write(self._answer(person))
            await writer.drain()
        except (OSError, EOFError, asyncio.TimeoutError, asyncio.LimitOverrunError) as exc:
            self.log("door", service=self.name, end=type(exc).__name__)
        finally:
            writer.close()

    def _wake_soon(self):
        async def wake():
            try:
                await self.gate.ensure_awake(f"opened:{self.name}", retry=True)
            except VMError as exc:   # 原因留在 gate.error，网页下一次来问时会看到
                self.log("door", service=self.name, end=f"wake failed: {exc}")
        self._waking = asyncio.ensure_future(wake())   # 留住引用，免得半路被回收

    def _answer(self, person):
        state = self.gate.state
        failed = state == "asleep" and self.gate.error
        text = "没能叫醒计算 VM，刷新页面可以再试一次。原因在平台层日志里。" if failed else SAYS[state]
        if person and state == "asleep":   # 叫醒的动作已经排上了，还没轮到它跑
            text = SAYS["waking"]
        kind, body = ("text/html", PAGE.replace("__SAY__", text)) if person else ("text/plain", text)
        data = body.encode()
        return (f"HTTP/1.1 503 Service Unavailable\r\nContent-Type: {kind}; charset=utf-8\r\n"
                f"Content-Length: {len(data)}\r\nCache-Control: no-store\r\nX-Vm-State: {state}\r\n"
                f"Connection: close\r\n\r\n").encode() + data
