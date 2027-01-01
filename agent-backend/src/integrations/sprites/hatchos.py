"""HatchOS 整套装在一台 Sprites 里（deploy/sprites/，说明见 docs/muse-in-hatchos.md 第六节）。

外面这台机器由平台管：睡、醒、整块盘的留底，和 vm.py 一样。里面是一组容器，所以和那一端有两处不同：
- 命令不直接跑，交给里面的入口 edge，过了审批那一关 sentinel 才进沙箱。入口的口令留在机器里，由送信的小程序（services/runner/hatch_ask.py）现读。
- 看和改文件在沙箱那间里做，它的 ~ 在这台机器的盘上。
机器不在这里建，也不在这里删。"""
import json
import os
import time

from integrations.heard import Cut
from integrations.hatchos import listening, rules
from integrations.hatchos.memory_client import Unavailable
from integrations.r2 import files_client
from integrations.rented import FILES_TOOL, SERVICES, plain
from integrations.sprites import shell
from integrations.sprites.vm import SpritesVM

BOX = "hatch-sandbox"
LOGIN_AGENT = ":17082"
LENT = "/opt/hatch-notes/credential.json"   # 只有旁边的 notes 那间看得到，沙箱看不到
_RENEW_BEFORE_S = 2 * 3600
_INLINE_MAX = 5000      # 再长就先放成文件
_WAIT_UP = "n=0; until docker exec %s true 2>/dev/null || [ $n -ge 120 ]; do n=$((n+1)); sleep 0.5; done; " % BOX
_ASK = (SERVICES / "runner/hatch_ask.py").read_text()   # 每次整个递进去，不留在机器里


class HatchOSInSprites(SpritesVM):
    """cell 名只有 "sandbox"，就是里面那间沙箱。"""

    name = "sprites-hatchos"
    USER = "root"
    FILES_WHERE = "Sprites 那台机器自己的盘，挂成里面那间沙箱的 ~"
    TOOLS = (FILES_TOOL,)
    whole_hatchos = True

    def __init__(self):
        super().__init__()
        self._main = os.environ.get("SPRITES_HATCHOS_CELL", "hatch-muse-try")
        self._lent_until = 0.0

    def missing(self) -> str:
        why = super().missing()
        if why:
            return why
        try:
            return "" if self.info("sandbox", timeout=5) else "未配置：还没有装好整套 HatchOS 的那台机器"
        except RuntimeError as exc:
            return str(exc)

    # -- 机器：不建、不删、不复制 --
    def create(self, cell: str) -> dict:
        raise RuntimeError("装着整套 HatchOS 的那台 Sprites 机器不在了，要重新装一遍（deploy/sprites/up.sh）")

    def destroy(self, cell: str) -> str | None:
        return "这台机器装着整套 HatchOS 和它的数据，不能在这里删"

    def parse_checkpoint(self, raw: str) -> str:
        raise ValueError("HatchOS（Sprites）这一端不能复制一台。")

    def owns_handle(self, handle: str) -> bool:
        return False

    # -- 接上 rented.py：看和改文件用的那几样，全在里面那间沙箱里做 --
    def _open(self, cell: str, timeout: int) -> str:
        return self.resolve(cell)   # 睡着的不用叫，下一个请求会叫醒它

    def _talk(self, box: str, argv: list[str], timeout: int, hear) -> tuple[int, str]:
        return shell.talk(box, ["sh", "-c", f'{_WAIT_UP}exec docker exec {BOX} "$@"', "hatch", *argv], timeout, hear, "root")

    def _root(self, box: str, command: str, timeout: int = 90) -> str:
        said: list[str] = []
        code, err = self._talk(box, ["sh", "-c", command], timeout, said.append)
        if code:
            raise RuntimeError(err.strip()[-300:] or f"exit {code}")
        return "".join(said)

    def _put(self, box: str, path: str, text: str) -> None:
        """/tmp 在那间里是内存盘，docker cp 放不进去，所以从标准输入送。"""
        draft = self._on_host(box, text)
        shell.must(box, ["sh", "-c", f'{_WAIT_UP}docker exec -i {BOX} sh -c "umask 077; cat > {path}" < {draft}; r=$?; rm -f {draft}; exit $r'], "root", 90)

    @staticmethod
    def _on_host(box: str, text: str) -> str:
        draft = "/tmp/hatch-" + os.urandom(6).hex()
        shell.put(box, draft, text.encode())
        return draft

    # -- 命令：交给里面的入口 --
    def _edge(self, cell: str, path: str, obj: dict | None, timeout: int = 0, by_rules: bool = False) -> dict:
        """by_rules：要过审批的事，把主人定的规矩一起带去。"""
        box, given = self.resolve(cell), "GET" if obj is None else json.dumps(obj, ensure_ascii=False)
        try:
            if len(given.encode()) > _INLINE_MAX:
                given = "@" + self._on_host(box, given)
            carried = [json.dumps(rules.carried.get())] if by_rules and rules.carried.get() else []
            out = shell.must(box, ["python3", "-I", "-c", _ASK, path, str(timeout + 15), given, *carried], "root", timeout + 80)
            return json.loads(out)
        except (Cut, ValueError) as exc:
            return {"error": f"和那台机器的连接断了：{plain(exc)}", "status": listening.UNREACHED}
        except RuntimeError as exc:   # 平台明确说了不行：没额度、机器没了
            return {"error": plain(exc), "status": 503}

    def _run(self, cell: str, path: str, body: dict, run_id: str, tell) -> dict:
        return listening.run(lambda p, b, s: self._edge(cell, p, b, s, by_rules=p == path), lambda: self.is_up(cell) is not False, path, body, run_id, tell)

    def exec(self, cell: str, cmd: str, session: str | None = None, timeout: int = 15,
             run_id: str = "", tell=None) -> dict:
        """和 HatchOS VM 一样：同一个 session 里 cwd 和变量跨命令保留。"""
        return self._run(cell, "/sandbox/exec", {"cmd": cmd, "session": session, "timeout": timeout}, run_id, tell)

    def run_skill(self, cell: str, name: str, args: str = "", timeout: int = 15,
                  run_id: str = "", tell=None) -> dict:
        self._check_skill_name(name)
        return self._run(cell, "/sandbox/skills/run", {"name": name, "args": args, "timeout": timeout}, run_id, tell)

    def stop_command(self, cell: str, run_id: str) -> bool:
        if not self.is_up(cell):
            return False
        r = self._edge(cell, "/sandbox/stop", {"run_id": run_id}, 5)
        if "error" in r:
            raise RuntimeError(r["error"])
        return r.get("stopped", False)

    # -- 同伴、代登录：里面的另外几间 --
    def ask_edge(self, path: str, body: dict | None, timeout: int = 15) -> dict:
        return self._edge("sandbox", path, body, timeout, by_rules=body is not None)

    def fill_login(self, site: str) -> dict:
        return self._edge("sandbox", LOGIN_AGENT + "/fill", {"label": site})

    # -- 记忆索引：在里面，按意思找 --
    def search_memory(self, query: str, limit: int, among: str, timeout: float) -> list[dict]:
        """→ 和 memory_client.search 一样。睡着会叫醒它。"""
        try:
            self._lend_notes(self.resolve("sandbox"))
        except (RuntimeError, files_client.FilesError) as exc:
            raise Unavailable(f"只读你笔记的临时凭证没有给到那台机器：{plain(exc)}") from exc
        found = self._edge("sandbox", "/memory/search", {"query": query, "limit": limit, "among": among}, int(timeout))
        if "results" not in found:
            raise Unavailable(found.get("error") or "索引的回答认不出来")
        return found["results"]

    def _lend_notes(self, box: str) -> None:
        """机器要读笔记，给它一份只能读、过几个小时就作废的凭证；快到期了换一份。主密钥不出文件服务。"""
        if self._lent_until - time.time() > _RENEW_BEFORE_S:
            return
        lent = files_client.home.lend()
        draft = self._on_host(box, json.dumps(lent))
        folder = os.path.dirname(LENT)
        shell.must(box, ["sh", "-c", f"umask 077; mkdir -p {folder} && chown root:root {draft} && chmod 600 {draft} && mv {draft} {LENT}"], "root", 60)
        self._lent_until = lent["expires_at"]
