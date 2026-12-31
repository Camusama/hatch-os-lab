"""整套栈的容器现状，只读，也不会叫醒整台 VM：界面的架构弹窗、设置页的设备 / 存储 / 日志用。

与 vmprovider 分开：那边是「怎么用一台 VM」的通用接口，这里只回答「本机（或 VPS）上
这一份 compose 现在长什么样」，换成云端 VM 时没有对应物。
"""
import json

from agent.clients import docker_cli

_LABEL = "com.docker.compose."
# 容器环境变量里有口令，只有这几个允许带出去
_ENV_SHOWN = ("DEV", "VOL", "HTTP_PROXY", "HOME_API_LISTEN")


def inspect_all(at: str = "", anchor: str = "hatch-sandbox") -> dict[str, dict]:
    """按服务名索引。项目名取 anchor 那个容器所在的，别的 compose 项目不混进来。at：换一个 docker 落点看。"""
    ids = docker_cli.run("ps", "-aq", "--filter", f"label={_LABEL}service", timeout=8, look=True, host=at).split()
    raw = json.loads(docker_cli.run("inspect", *ids, timeout=8, look=True, host=at)) if ids else []
    project = next((c["Config"]["Labels"][_LABEL + "project"] for c in raw
                    if c["Name"] == f"/{anchor}"), None)
    out = {}
    for c in raw:
        labels = c["Config"]["Labels"]
        if labels[_LABEL + "project"] != project:
            continue
        env = dict(e.split("=", 1) for e in c["Config"]["Env"] or [] if "=" in e)
        # 停着的容器 NetworkSettings 里没有端口，用配置里的映射
        binds = c["HostConfig"]["PortBindings"] or {}
        out[labels[_LABEL + "service"]] = {
            "name": c["Name"].lstrip("/"), "image": c["Config"]["Image"],
            "running": c["State"]["Running"],
            "ports": [{"host_ip": b["HostIp"] or "0.0.0.0", "host_port": int(b["HostPort"]),
                       "container_port": int(k.split("/")[0])}
                      for k, bs in binds.items() for b in bs or [] if b["HostPort"]],
            "mounts": [{"path": m["Destination"], "source": m.get("Name") or m["Source"]}
                       for m in sorted(c["Mounts"], key=lambda m: m["Destination"])],
            "env": {k: env[k] for k in _ENV_SHOWN if k in env}}
    return out


def _rows(*args: str) -> list[dict]:
    out = docker_cli.run(*args, "--format", "{{json .}}", timeout=8, look=True)
    return [json.loads(ln) for ln in out.splitlines() if ln.strip()]


def listing() -> list[dict]:
    """每个容器一行，停着的也列。"""
    rows = _rows("ps", "-a", "--filter", f"label={_LABEL}service")
    label = lambda r, k: dict(x.split("=", 1) for x in r["Labels"].split(",") if "=" in x).get(_LABEL + k)  # noqa: E731
    project = next((label(r, "project") for r in rows if r["Names"] == "hatch-sandbox"), None)
    return sorted(({"name": r["Names"], "service": label(r, "service"), "state": r["State"], "status": r["Status"]}
                   for r in rows if label(r, "project") == project), key=lambda r: r["name"])


def volumes() -> list[str]:
    return [r["Name"] for r in _rows("volume", "ls")]


def logs(name: str, lines: int) -> list[str]:
    """只认本栈里真实存在的容器名，杜绝任意参数。"""
    if name not in {c["name"] for c in listing()}:
        raise LookupError(name)
    return docker_cli.run("logs", "--tail", str(lines), name, timeout=8, merge=True, look=True).splitlines()


def storage() -> dict[str, dict]:
    """存储那台 VM 里的容器；它和沙箱那台各开各的。"""
    return inspect_all(docker_cli.STORAGE_HOST, "hatch-fileserver")


def read_live(name: str, sh: str, at: str = "") -> str:
    """在运行中的容器里跑一条只读命令。"""
    return docker_cli.run("exec", name, "sh", "-c", sh, timeout=8, look=True, host=at)


def storage_host() -> str:
    return docker_cli.STORAGE_HOST


def host() -> str:
    return docker_cli.env()["DOCKER_HOST"]
