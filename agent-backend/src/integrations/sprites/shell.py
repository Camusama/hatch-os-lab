"""在一台 Sprites 机器里跑一条、放一个文件。只管这一下怎么调接口，不管机器建没建、文件挂没挂（那些在 vm.py）。"""
import hashlib
import urllib.parse

from integrations.heard import Cut
from integrations.sprites import sprites_client as api

WORKDIR = "/workspace"
_ERR_MAX = 8000
_ARG_MAX = 8000            # 接口每个参数最多 8192 字节，再长改用脚本文件
_NET_SLACK_S = 45          # 叫醒加往返的余量：让云端先报超时


def talk(name: str, argv: list[str], timeout: int, hear, user: str = "") -> tuple[int, str]:
    """跑一条，边跑边把 stdout 交给 hear → (退出码, stderr)。没等到退出码就抛 Cut：可能已经跑过了，这里不重跑。"""
    body = {"argv": argv, "dir": "/", "timeout_ms": timeout * 1000}
    if user:
        body["user"] = user
    err = ""
    try:
        for event in api.stream("POST", api.sprite(name, "/exec"), body, timeout=timeout + _NET_SLACK_S):
            if event.get("type") == "stdout":
                hear(event.get("data", ""))
            elif event.get("type") == "stderr":
                err = (err + event.get("data", ""))[-_ERR_MAX:]
            elif event.get("type") == "exec":
                return event.get("exit_status"), err
    except api.SpritesError as exc:
        if exc.code in ("exec_timeout", "exec_stream_lost"):
            raise Cut(f"timeout after {timeout}s" if exc.code == "exec_timeout" else "和 Sprites 的连接断了") from None
        raise
    except api.Unreachable as exc:
        raise Cut(str(exc)) from None
    raise Cut("Sprites 没有给出结果")


def ask(name: str, argv: list[str], user: str = "", timeout: int = 60) -> tuple[int, str, str]:
    """在机器里做的小活，不给用户看 → (退出码, stdout, stderr)。"""
    out: list[str] = []
    code, err = talk(name, argv, timeout, out.append, user)
    return code, "".join(out), err


def must(name: str, argv: list[str], user: str = "", timeout: int = 60) -> str:
    """同上，没成就抛 → 输出。"""
    code, out, err = ask(name, argv, user, timeout)
    if code != 0:
        raise RuntimeError(err.strip()[-300:] or f"exit {code}")
    return out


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
