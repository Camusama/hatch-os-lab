"""本地电脑端：命令交给用户 Mac 上的连接器跑（connector/，docs/local-connector.md），后端自己不起子进程。

这里只把 provider 接口翻成 link.* 命令。排队、状态、配对在 links.py；拦命令的是上层的审批（性质 host），
连接器动手前会再核对一次。命令以 Mac 上单独的低权限账号跑，从 /Users/Shared/hatch-workspace 开始，各条互相独立。
"""
import base64
import hashlib
import time

from agent.common import db, runctx
from agent.compute.vm_base import VMProvider
from agent.connector import link_rules as rules, links
from agent.policy import approval

MAX_OUTPUT = 8000    # 与沙箱守护进程一致，超过就截断
LOOK_S = 0.4
CHUNK = 64 * 1024
_CHECK_S = 3         # 面板每秒都来问能不能用，结果记几秒


class ConnectorProvider(VMProvider):
    """检查点、复制、脚本型技能都是沙箱那一端的能力，这里没有。"""

    name = "host"

    def __init__(self):
        self._checked = (0.0, "")

    def manages(self, cell: str) -> bool:
        return cell == "host"

    def missing(self) -> str:
        at, why = self._checked
        if not at or time.monotonic() - at > _CHECK_S:
            why = rules.not_ready(links.node())
            self._checked = (time.monotonic(), why)
        return why

    def refusal(self, cmd: str, timeout: int) -> str:
        """还没去问用户就知道跑不了的原因，免得他批了才说没连上。这次调用已经发出去过的不算：那条可能已经跑了，要去取它的结果。"""
        why = self.missing()
        if not why:
            return ""
        return "" if links.sent_before(runctx.ask_key(approval.digest(approval.action_content(
            "host_exec", {"cmd": cmd, "timeout": timeout}, "host")))) else why

    def is_up(self, cell: str) -> bool | None:
        return not self.missing()

    def invoke(self, command: str, params: dict, timeout: float) -> dict:
        """发一条命令，等到有结论。返回 links.look 的样子。"""
        sha = rules.digest(rules.content_of(command, params))
        invoke_id = links.send(command, params, int(timeout * 1000), grant_id=runctx.approval_id(),
                               thread_id=runctx.thread_id(), call_key=runctx.ask_key(sha))
        with db.connect(autocommit=True) as c:
            while True:
                seen = links.look(c, invoke_id)
                if seen["status"] in ("done", "unknown"):
                    return seen
                time.sleep(LOOK_S)

    def _must(self, command: str, params: dict) -> dict:
        seen = self.invoke(command, params, rules.DEFAULT_TIMEOUT_MS / 1000)
        if not seen["ok"]:
            raise RuntimeError(seen["error"] or "没有执行成")
        return seen["payload"]

    def exec(self, cell: str, cmd: str, session: str | None = None,
             timeout: int = approval.COMMAND_DEFAULT_S) -> dict:
        params = {"command": cmd} if timeout == approval.COMMAND_DEFAULT_S else {"command": cmd, "timeout_ms": timeout * 1000}
        try:
            seen = self.invoke("system.run", params, timeout)
        except links.Refused as exc:
            return {"error": f"没有执行：{exc}"}
        if not seen["ok"]:
            return {"error": seen["error"] or "没有执行成"}
        p = seen["payload"]
        texts = {"stdout": p["stdout"], "stderr": p["stderr"], "output": p["stdout"] + p["stderr"]}
        cut = {k: v[:MAX_OUTPUT] + "\n…（输出过长，已截断）" if len(v) > MAX_OUTPUT else v for k, v in texts.items()}
        out = {"exit": p["exit_code"], **cut, "truncated": p["truncated"] or cut != texts, "timed_out": p["timed_out"],
               "ms": p["duration_ms"]}
        return {**out, "error": f"timed out after {timeout:g}s"} if p["timed_out"] else out

    def probe(self, cell: str) -> dict:
        return self._must("device.health", {})

    def read_file(self, cell: str, path: str) -> bytes:
        data, eof = b"", False
        while not eof:
            r = self._must("file.read", {"path": path, "offset": len(data), "limit": CHUNK})
            data, eof = data + base64.b64decode(r["data_b64"]), r["eof"]
        return data

    def write_file(self, cell: str, path: str, data: bytes) -> None:
        sha = hashlib.sha256(data).hexdigest()
        for at in range(0, max(len(data), 1), CHUNK):
            chunk, final = data[at:at + CHUNK], at + CHUNK >= len(data)
            self._must("file.write", {"path": path, "data_b64": base64.b64encode(chunk).decode(), "offset": at,
                                      "final": final, **({"sha256": sha} if final else {})})
