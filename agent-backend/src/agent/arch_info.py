"""「架构状态」面板 info 弹窗的内容：一条命令怎么走、休眠停的是什么、有哪些容器、端口、路径。

镜像名、容器名、开着还是停着、端口、路径每次都现查容器，查不到就报 error，不留写死的备用值。
说明文字是固定文案，改了实现要跟着改：
- 睡与醒：cells.py；会睡的只有主沙箱和同伴（warden.cell_sleep_round）
- 命令通路：policy/gate.py 先问主人 → cells.ensure_awake 叫醒 → services/edge → services/sentinel 再核对 → services/sandbox
- 三个算力端：computes.py、vm_connector.py；本地电脑每条新命令都要批：policy/approval.py 的 host
- 写入先暂存再落盘、要看 runtime-cell 心跳：services/fileserver/staging.py 的 apply_pending
"""
import logging
import os
import urllib.parse

from agent import cells, computes, containers, edge_client, home_client, vmprovider

_log = logging.getLogger(__name__)

# 一次读出：挂载表、监听端口、/run 下的套接字。全部只读。
_LIVE = ("cat /proc/mounts; echo @@; cat /proc/net/tcp /proc/net/tcp6 2>/dev/null; echo @@; "
         "find /run -maxdepth 1 -type s 2>/dev/null; true")


def parse_live(text: str) -> dict:
    """纯函数：_LIVE 的输出 → {mounts: [(设备, 路径, 类型)], ports: [端口], sockets: [路径]}。
    只在容器自己回环上听的端口（含 Docker 内置 DNS）不算服务端口。"""
    mounts, net, socks = text.split("@@")
    ports = set()
    for ln in net.splitlines():
        f = ln.split()
        if len(f) > 3 and f[3] == "0A":
            addr, port = f[1].rsplit(":", 1)
            if not addr.endswith("7F") and addr != "0" * 24 + "01000000":
                ports.add(int(port, 16))
    return {"mounts": [tuple(ln.split()[:3]) for ln in mounts.splitlines() if ln.strip()],
            "ports": sorted(ports), "sockets": socks.split()}


def _port_of(env: str, default: str) -> int:
    u = urllib.parse.urlparse(os.environ.get(env, default))
    return u.port or (443 if u.scheme == "https" else 80)


def _publisher(cs: dict, host_port: int) -> tuple[dict, dict]:
    """后端实际在连的宿主机端口 → 是哪个容器映射出来的。"""
    for c in cs.values():
        for p in c["ports"]:
            if p["host_port"] == host_port:
                return c, p
    raise LookupError(f"没有容器映射宿主机端口 {host_port}")


# 每个容器一句大白话；compose 里新加的服务没写在这里，照样会列出来，只是没有说明
_ROLES = {
    cells.VM: "命令在这里面跑；面板上的「休眠」停的就是它",
    "edge": "入口，接后端发来的命令",
    "sentinel": "检查每条命令，合规矩才放行",
    "egress-gate": "跑命令时上网的唯一出口，按白名单放行",
    "fileserver": "文件服务，家目录在这里",
    "runtime-cell": "挂着同一份家目录；它在，写入才会落盘",
    "authd": "保管密码和密钥",
    "loginagent": "要登录网站时，由它取用密码",
    "hostsvc": "审查要发给同伴的消息",
    "postgres": "本地备用数据库，平时不用",
}


def _sleeps(service: str) -> bool:
    return service == cells.VM or service.startswith("peer-")


def _box(service: str, c: dict) -> dict:
    role = _ROLES.get(service, "")
    if service.startswith("peer-"):
        role = f"同伴 {service.removeprefix('peer-')}；闲久了也会自己停，有它的消息再叫醒，不归「休眠」按钮管"
    return {"name": c["name"], "image": c["image"], "running": c["running"], "role": role}


def _group(title: str, cs: dict, services: list[str]) -> dict:
    return {"title": title, "containers": [_box(s, cs[s]) for s in services]}


def _machine() -> str:
    return "这台 Mac 上的同一台 Colima 虚拟机" if "colima" in containers.host() else "同一台服务器"


def _now(cs: dict) -> str:
    """此刻谁停着，照容器实况说。"""
    off = [c["name"] for c in cs.values() if not c["running"]]
    if not off:
        return f"现在 {len(cs)} 个容器都开着。"
    return f"现在停着的是 {'、'.join(sorted(off))}，其余 {len(cs) - len(off)} 个开着。"


def _mapped(p: dict) -> str:
    return f"宿主机 {p['host_ip']}:{p['host_port']} → 容器 {p['container_port']}"


def _ends() -> list[dict]:
    """命令能在哪几端跑。照实写：沙箱就是本机的容器，不是真的云。"""
    cloud = next(o for o in computes.options() if o["id"] == "cloud")
    return [
        {"label": "沙箱（默认）", "value": "就是上面说的 hatch-sandbox。它顶的是「云端沙箱」的位置，但其实就在这台 Mac 上，不是真的云。"},
        {"label": "本地电脑", "value": "经你 Mac 上的连接器跑，不在沙箱里，从 /Users/Shared/hatch-workspace 开始。用的是单独的低权限账号，看不到你的个人文件夹；"
                                   "但它毕竟在你的电脑上，所以不管审批等级多松，每条新命令都要你先批准；选了「一律拒绝」就一条都不跑。"},
        {"label": "云端", "value": "已配置，可以选。" if cloud["ready"] else cloud["reason"].replace("：", "，") + "，所以不能选。"},
        {"label": "文件", "value": "几端是各自独立的环境，文件互相看不见，也不做同步。切换只决定以后的命令在哪跑，不搬文件。"},
        {"label": "只在沙箱里有", "value": "脚本型技能、留底和恢复、复制一台。"},
        {"label": "怎么切", "value": "每条对话各选各的，新对话从沙箱开始；在哪条对话里切，就只换那一条，别的对话不变。在面板上点，或直接在对话里说。已经派出去的任务不受影响，还在派它时的那一端。"}]


def vm_info() -> dict:
    if vmprovider.provider_for(cells.VM) is not vmprovider.local_provider():
        raise LookupError("VM 不在本栈的容器里")
    cs = containers.inspect_all()
    box, sentinel = cs[cells.VM], cs["sentinel"]
    edge, edge_port = _publisher(cs, _port_of("EDGE_URL", edge_client.DEFAULT_URL))
    # 睡着时容器里没有进程可查，端口由 sentinel 报：就是它转发命令时真正用的地址
    port = edge_client.request("/status", None, main_agent=True, method="GET")["sandbox"]["port"]
    if box["running"]:
        now = "正在监听" if port in parse_live(containers.read_live(box["name"], _LIVE))["ports"] else "没有在监听"
    else:
        now = "VM 睡着，暂时没在监听"
    ports = [{"label": "命令入口", "value": _mapped(edge_port)},
             {"label": "VM 服务", "value": f"容器内 {port}（{now}）"},
             {"label": "VM 对外", "value": "、".join(map(_mapped, box["ports"])) or "没有映射宿主机端口"}]
    name, gate = box["name"], None
    proxy = urllib.parse.urlparse(box["env"].get("HTTP_PROXY", ""))
    if proxy.hostname in cs:
        gate = cs[proxy.hostname]
        ports.append({"label": "上网出口", "value": f"{gate['name']} 容器内 {proxy.port}"})
    road = ["你在对话里说一句话。",
            "后端判断要不要跑命令。不用跑的，直接回答你，下面几步都不走。",
            "要跑，就先看你定的审批等级：该问你的，先弹卡，你点了同意才往下走。",
            f"{name} 要是睡着，先叫醒它，通常几秒，电脑忙的时候会久一点。",
            f"命令送到入口 {edge['name']}。",
            f"{sentinel['name']} 再对一遍审批规矩，没批过的在这里拦下。",
            f"放行后，命令进 {name} 里执行。" + (f"要上网的话，只能从 {gate['name']} 出去。" if gate else ""),
            "结果原路回到后端，再出现在对话里。"]
    parts = [{"title": "一条命令的路（默认在沙箱里跑）", "ordered": True, "lines": road}]
    if not any(m["path"].startswith(("/home", "/export")) for m in box["mounts"]):
        parts.append({"title": "另一条路：读写文件", "lines": [
            f"记备忘、查技能这类事只读写家目录里的文件，不经过 {name}：后端直接找文件服务。",
            "所以 VM 睡着时照样能记、能查，也不会把它叫醒。"]})
    parts.append({"title": "「休眠」停的是什么", "lines": [
        f"下面这些都是 Docker 容器，都在{_machine()}里。",
        f"面板上的「VM」指的只是其中的 {name}，不是那台虚拟机。",
        f"点「休眠」，或闲置满 {cells.idle_minutes():g} 分钟，停的只有 {name} 这一个容器，让出它占的内存。虚拟机本身不关。",
        "其余的要开着：入口和检查得随时等着接下一条命令，文件服务得随时能读写。",
        f"来了要跑的命令，{name} 会自动醒，不用你管。工作区存在卷里，文件不会丢；睡前还开着的程序会停掉。",
        _now(cs)]})
    groups = [_group("会休眠的", cs, sorted(filter(_sleeps, cs), key=lambda s: (s != cells.VM, s))),
              _group("一直开着的", cs, sorted((s for s in cs if not _sleeps(s)),
                                         key=lambda s: (list(_ROLES).index(s) if s in _ROLES else len(_ROLES), s)))]
    paths = [{"label": "卷", "value": f"{m['path']} ← {m['source']}"} for m in box["mounts"]]
    paths.append({"label": "启停用的套接字", "value": containers.host()})
    return {"parts": parts, "groups": groups, "ports": ports, "paths": paths, "ends": _ends()}


def fs_info() -> dict:
    cs = containers.inspect_all()
    srv, api = _publisher(cs, _port_of("HOME_API_URL", home_client.DEFAULT_URL))
    live = parse_live(containers.read_live(srv["name"], _LIVE))
    disk = next((m for m in live["mounts"] if m[0] == srv["env"].get("DEV")), None)
    if not disk:
        raise LookupError("家目录的盘没有挂上")
    srv_service = next(k for k, c in cs.items() if c is srv)
    services = [srv_service]
    ports = [{"label": "读写接口", "value": _mapped(api)}]
    ports += [{"label": "NFS", "value": f"容器内 {n}，不对宿主机开放"}
              for n in live["ports"] if n != api["container_port"]]
    paths = [{"label": "家目录", "value": f"{disk[1]}（{disk[2]}，{disk[0]}，卷 {srv['env'].get('VOL')}）"}]
    rt = cs.get("runtime-cell")
    if rt:
        services.append("runtime-cell")
        if rt["running"]:
            paths += [{"label": f"{rt['name']} 的挂载", "value": f"{m[1]} ← {m[0]}"}
                      for m in parse_live(containers.read_live(rt["name"], _LIVE))["mounts"] if m[2].startswith("nfs")]
    paths += [{"label": "卷", "value": f"{m['path']} ← {m['source']}"} for m in srv["mounts"]]
    paths += [{"label": "活盘套接字", "value": s} for s in live["sockets"]]
    vm = cs[cells.VM]["name"]
    write = f"写：后端把内容交给 {srv['name']}，先排队，再写进家目录，通常几秒。"
    if rt:
        write += f"{rt['name']} 没开着时先排着，不会写进去。"
    parts = [
        {"title": "读写一个文件的路", "lines": [
            f"读：你在对话里说 → 后端 → {srv['name']} 读出来 → 原路回到对话。",
            write,
            f"两样都不经过 {vm}，也不走跑命令的入口。"]},
        {"title": "和 VM「休眠」的关系", "lines": [
            f"这里的容器和 {vm} 都在{_machine()}里，但各是各的容器。",
            f"「休眠」只停 {vm}，这里的一直开着。所以 VM 睡着时照样能记备忘、查技能，也不会把它叫醒。",
            "不管对话选了在哪里跑命令，后台都读写这同一份家目录；沙箱和本地电脑里跑的命令看不到它。"]},
        {"title": "文件存在哪", "lines": ["家目录是一块网络盘，数据存在 Cloudflare R2。"]}]
    return {"parts": parts, "groups": [_group("一直开着的", cs, services)], "ports": ports, "paths": paths}


def info() -> dict:
    out = {}
    for key, fn in (("vm", vm_info), ("fs", fs_info)):
        try:
            out[key] = fn()
        except Exception as exc:
            _log.warning("查 %s 的容器信息失败：%s: %s", key, type(exc).__name__, exc)
            out[key] = {"error": "暂时查不到容器信息"}
    return out
