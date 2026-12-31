"""在一台 Sprites 机器里跑一条、放一个文件。只管这一下怎么调接口，不管机器建没建、文件挂没挂（那些在 vm.py）。"""
import hashlib
import time
import urllib.parse

from integrations.sprites import sprites_client as api

WORKDIR = "/workspace"
MAX_OUTPUT = 8000          # 每路最多给回多少字，与另外几端一致
_KEEP = 256 * 1024         # 收输出时每路最多留多少，免得刷屏的命令撑爆内存
_ARG_MAX = 8000            # 接口每个参数最多 8192 字节，再长改用脚本文件
_NET_SLACK_S = 45          # 叫醒加往返的余量：让云端先报超时


def run(name: str, argv: list[str], timeout: int, user: str = "", dir_: str = "") -> dict:
    """跑一条，收输出。连接断了不重跑：可能已经跑过了。raw 是没截断的 stdout。"""
    body = {"argv": argv, "dir": dir_ or WORKDIR, "timeout_ms": timeout * 1000}
    if user:
        body["user"] = user
    got, full = {"stdout": "", "stderr": ""}, False
    t0 = time.monotonic()

    def result(exit_=None, **more) -> dict:
        out, err = got["stdout"][:MAX_OUTPUT], got["stderr"][:MAX_OUTPUT]
        return {"exit": exit_, "stdout": out, "stderr": err, "output": out + err,
                "truncated": full or any(len(text) > MAX_OUTPUT for text in got.values()),
                "timed_out": False, "ms": int((time.monotonic() - t0) * 1000), "raw": got["stdout"], **more}
    try:
        for event in api.stream("POST", api.sprite(name, "/exec"), body, timeout=timeout + _NET_SLACK_S):
            kind = event.get("type")
            if kind in got:
                room = _KEEP - len(got[kind])
                full = full or len(event.get("data", "")) > room
                got[kind] += event.get("data", "")[:max(room, 0)]
            elif kind == "exec":
                return result(event.get("exit_status"))
    except api.SpritesError as exc:
        if exc.code == "exec_timeout":
            return result(error=f"timeout after {timeout}s", timed_out=True)
        if exc.code == "exec_stream_lost":
            return result(error="和 Sprites 的连接断了，命令可能跑完了也可能没有，没有重跑", lost=True)
        raise
    except api.Unreachable as exc:
        return result(error=f"{exc}。命令可能跑过也可能没有，没有重跑", lost=True)
    return result(error="Sprites 没有给出结果，命令可能跑过也可能没有，没有重跑")


def must(name: str, argv: list[str], user: str = "", timeout: int = 60) -> str:
    """在机器里做的小活：不给用户看，出错就抛 → 输出。"""
    r = run(name, argv, timeout, user=user, dir_="/")
    if r.get("error") or r["exit"] != 0:
        raise RuntimeError(r.get("error") or r["stderr"].strip()[-300:] or f"exit {r['exit']}")
    return r["raw"]


def put(name: str, path: str, data: bytes) -> None:
    """经文件接口写，逐字节原样。写出来的归 root；写不进挂载的目录和 /run 这类另挂的目录。"""
    api.call("PUT", api.sprite(name, "/fs/write") + "?path=" + urllib.parse.quote(path), data, timeout=60)


def bash(name: str, cmd: str) -> list[str]:
    """用户的命令 → argv。太长的先写成脚本文件。"""
    if len(cmd.encode()) <= _ARG_MAX:
        return ["bash", "-lc", cmd]
    path = _draft(cmd) + ".sh"
    put(name, path, cmd.encode())
    return ["bash", "-l", path]


def write_as_user(name: str, path: str, data: bytes) -> None:
    """用跑命令的那个账号写：先放 /tmp，再抄过去。path 开头的 ~ 是它的家目录。"""
    draft = _draft(path)
    put(name, draft, data)
    must(name, ["sh", "-c", 'to=$(echo "$2" | sed "s|^~|$HOME|"); mkdir -p "$(dirname "$to")" && cat "$1" > "$to"', "hatch", draft, path])
    must(name, ["rm", "-f", draft], user="root")


def _draft(of: str) -> str:
    return f"/tmp/hatch-{hashlib.sha256(of.encode()).hexdigest()[:16]}"
