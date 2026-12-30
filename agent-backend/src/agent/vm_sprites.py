"""Sprites provider：用 fly CLI 消费云端整机。"""
import json
import logging
import os
import re
import shutil
import subprocess
import time

from agent.vm_base import VMProvider

_log = logging.getLogger(__name__)


def _failure(rc: int, stderr: str) -> str | None:
    """fly 命令的结果 → 失败原因，成功是 None。"""
    return None if rc == 0 else stderr.strip()[-300:] or f"exit {rc}"


class SpritesProvider(VMProvider):
    """Fly.io Sprites：整台云端 Linux 机器。检查点/恢复/fork/冷停都是
    Sprites 原生能力，本类只做接口翻译。fly CLI 的登录态（或
    FLY_API_TOKEN）由 CLI 自己认，本类不碰令牌。

    cell 名映射（provider 内部细节，不外漏）：
    - "sandbox" -> 主 Sprite（SPRITES_MAIN_CELL，默认 hatch-sbx-main）
    - "sprite:<name>" 或裸 <name> -> 该 Sprite
    """

    name = "sprites"

    def __init__(self):
        self._fly = self._find_fly()
        self._org = os.environ.get("SPRITES_ORG", "")
        self._main = os.environ.get("SPRITES_MAIN_CELL", "hatch-sbx-main")

    @staticmethod
    def _find_fly() -> str:
        cand = [os.environ.get("FLY_BIN", ""), shutil.which("fly") or "",
                os.path.expanduser("~/.fly/bin/fly"),
                "/opt/homebrew/bin/fly", os.path.expanduser("~/.local/bin/fly")]
        for c in cand:
            if c and os.path.isfile(c) and os.access(c, os.X_OK):
                return c
        raise RuntimeError("找不到 fly CLI（找过 FLY_BIN / PATH / ~/.fly/bin / "
                           "/opt/homebrew/bin / ~/.local/bin）")

    def manages(self, cell: str) -> bool:
        # 只管执行 VM 这一类 cell；peer/runtime 是本地基础设施，不归 Sprites
        return cell == "sandbox" or cell.startswith("sprite:")

    def resolve(self, cell: str) -> str:
        if cell == "sandbox":
            return self._main
        return cell.removeprefix("sprite:")

    # -- 内部：fly 调用 --
    def _run(self, args: list[str], timeout: int = 120) -> tuple[int, str, str]:
        try:
            p = subprocess.run([self._fly, "sprites", *args],
                               capture_output=True, text=True, timeout=timeout)
        except (OSError, subprocess.TimeoutExpired) as exc:
            raise RuntimeError(f"fly sprites {args[0]}：{exc}"[:300]) from exc
        return p.returncode, p.stdout, p.stderr

    def _org_args(self) -> list[str]:
        return ["-o", self._org] if self._org else []

    def info(self, cell: str) -> dict | None:
        rc, out, _ = self._run(["info", "-s", self.resolve(cell), "--json",
                                *self._org_args()], timeout=60)
        if rc != 0:
            return None
        try:
            return json.loads(out)
        except ValueError:
            return None

    def missing(self) -> str:
        try:
            rc, _, err = self._run(["info", "-s", self._main, "--json", *self._org_args()], timeout=10)
        except RuntimeError:
            return "未配置：云端没有响应"
        if rc == 0:
            return ""
        return "未配置：云端还没有建机器" if "not found" in err else "未配置：云端账号没有登录或没开通"

    def start(self, cell: str) -> str | None:
        info = self.info(cell)
        if info is None:
            return f"sprite {self.resolve(cell)} 不存在"
        if info.get("status") == "running":
            return None
        rc, _, err = self._run(["start", self.resolve(cell)], timeout=120)
        return _failure(rc, err)

    def stop(self, cell: str) -> str | None:
        info = self.info(cell)
        if info is None:
            return None  # 不存在 = 已停透，幂等
        if info.get("status") != "running":
            return None
        rc, _, err = self._run(["stop", "--cold", "--yes", self.resolve(cell)],
                               timeout=120)
        return _failure(rc, err)

    def is_up(self, cell: str) -> bool | None:
        try:
            info = self.info(cell)
        except RuntimeError:
            return None
        return None if info is None else info.get("status") == "running"

    def probe(self, cell: str) -> dict:
        info = self.info(cell)
        if info is None:
            return {"error": f"sprite {self.resolve(cell)} 不存在"}
        if info.get("status") == "running":
            return {"ok": True, "status": "running", "url": info.get("url")}
        return {"error": f"sprite 状态 {info.get('status')}", "status": info.get("status")}

    def create(self, cell: str) -> dict:
        info = self.info(cell)
        if info:
            return {"name": info["name"], "status": info.get("status"),
                    "url": info.get("url")}
        name = self.resolve(cell)
        rc, out, err = self._run(["create", "--skip-console", name,
                                  *self._org_args()], timeout=180)
        if rc != 0:
            raise RuntimeError(f"创建 sprite 失败：{err.strip()[-300:]}")
        m = re.search(r"https://\S+", out)
        info = self.info(cell) or {}
        return {"name": name, "status": info.get("status", "running"),
                "url": info.get("url") or (m.group(0) if m else None)}

    def destroy(self, cell: str) -> str | None:
        if self.info(cell) is None:
            return None
        rc, _, err = self._run(["destroy", "-s", self.resolve(cell),
                                "--yes", "--wait"], timeout=180)
        return _failure(rc, err)

    def list_cells(self) -> list[str]:
        rc, out, _ = self._run(["list", *self._org_args()], timeout=60)
        if rc != 0:
            return []
        return [ln.split()[0] for ln in out.splitlines() if ln.strip()]

    def exec(self, cell: str, cmd: str, session: str | None = None,
             timeout: int = 15) -> dict:
        # Sprites 的 exec 无状态：session 不生效（接口已明示），命令须自包含。
        # 它会自动唤醒冷停的 sprite。
        t0 = time.time()
        try:
            p = subprocess.run([self._fly, "sprites", "exec", "-s", self.resolve(cell),
                                "--", "bash", "-lc", cmd],
                               capture_output=True, text=True, timeout=timeout + 90)
        except subprocess.TimeoutExpired as exc:
            out = (exc.stdout or b"").decode(errors="replace") if isinstance(exc.stdout, bytes) else (exc.stdout or "")
            return {"error": f"timeout after {timeout}s", "exit": None, "output": out,
                    "stdout": out, "stderr": "", "truncated": False, "timed_out": True}
        except OSError as exc:
            return {"error": f"fly exec 起不来：{exc}", "exit": None, "output": ""}
        return {"exit": p.returncode, "output": p.stdout + p.stderr,
                "stdout": p.stdout, "stderr": p.stderr, "truncated": False, "timed_out": False,
                "ms": int((time.time() - t0) * 1000)}

    # -- 检查点：Sprites 原生版本（v1、v2…），整机 FS --
    def checkpoint(self, cell: str, name: str = "") -> dict:
        rc, out, err = self._run(["checkpoint", "create", "-s", self.resolve(cell),
                                  "--comment", name or "", "--json"], timeout=300)
        if rc != 0:
            raise RuntimeError(f"建检查点失败：{err.strip()[-300:]}")
        d = json.loads(out)
        return {"id": d["checkpoint"], "target": "sandbox", "name": name,
                "created_at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())}

    def list_checkpoints(self, cell: str) -> list[dict]:
        rc, out, err = self._run(["checkpoint", "list", "-s", self.resolve(cell),
                                  "--json"], timeout=60)
        if rc != 0:
            raise RuntimeError(f"列检查点失败：{err.strip()[-300:]}")
        return [{"id": c["id"], "target": "sandbox", "name": c.get("comment", ""),
                 "created_at": c.get("create_time")} for c in json.loads(out)]

    def restore(self, cell: str, checkpoint_id: str) -> dict:
        rc, _, err = self._run(["restore", "-s", self.resolve(cell),
                                "--yes", checkpoint_id], timeout=300)
        if rc != 0:
            raise RuntimeError(f"恢复失败：{err.strip()[-300:]}")
        files = None
        try:
            out = self._must_exec(cell, "find \"$HOME\" -type f 2>/dev/null | wc -l",
                                  timeout=60)
            files = int(out.strip())
        except Exception as exc:   # 只是报个数，恢复本身已经成功
            _log.info("恢复后数不出文件个数：%s", exc)
        return {"restored": checkpoint_id, "files": files}

    def fork_handle(self, fork_id: str) -> str:
        return "sprite:hatch-sandbox-" + fork_id.removeprefix("fork-")

    def owns_handle(self, handle: str) -> bool:
        return handle.startswith("sprite:")

    def parse_checkpoint(self, raw: str) -> str:
        cid = raw.strip()
        if cid and not re.fullmatch(r"v[0-9]+", cid):
            raise ValueError("from_checkpoint 格式不对：从 list_checkpoints 取版本号（如 v3），或留空。")
        return cid

    def fork(self, cell: str, handle: str, from_checkpoint: str = "") -> str:
        args = ["fork", self.resolve(cell), "--name", self.resolve(handle), *self._org_args()]
        cid = self.parse_checkpoint(from_checkpoint)
        if cid:
            args += ["--checkpoint", cid]
        rc, _, err = self._run(args, timeout=300)
        if rc != 0:
            raise RuntimeError(f"fork 失败：{err.strip()[-300:]}")
        if self.info(handle) is None:
            raise RuntimeError(f"fork 后看不到新 sprite {self.resolve(handle)}")
        return handle

    def destroy_fork(self, handle: str) -> None:
        err = self.destroy(handle)
        if err:
            raise RuntimeError(err)
