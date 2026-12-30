"""「架构状态」面板 info 弹窗的内容：VM 和文件层各由哪几个容器组成、端口、路径。

镜像名、容器名、端口、路径每次都现查容器，查不到就报 error，不留写死的备用值。
只有「怎么提供服务」是固定文案，改了实现要跟着改：
- 睡与醒：cells.py；命令通路：services/edge → services/sentinel → services/sandbox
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


def _box(c: dict, role: str) -> dict:
    return {"name": c["name"], "image": c["image"], "running": c["running"], "role": role}


def _mapped(p: dict) -> str:
    return f"宿主机 {p['host_ip']}:{p['host_port']} → 容器 {p['container_port']}"


def _ends() -> list[dict]:
    """命令能在哪几端跑。照实写：沙箱就是本机的容器，不是真的云。"""
    cloud = next(o for o in computes.options() if o["id"] == "cloud")
    return [
        {"label": "沙箱（默认）", "value": "下面列的那几个容器。它顶的是「云端沙箱」的位置，但其实就在这台 Mac 上，不是真的云。"},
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
    boxes = [_box(box, "命令在这里面跑"), _box(edge, "入口，接后端发来的命令"),
             _box(sentinel, "检查命令后转给 VM")]
    ports = [{"label": "命令入口", "value": _mapped(edge_port)},
             {"label": "VM 服务", "value": f"容器内 {port}（{now}）"},
             {"label": "VM 对外", "value": "、".join(map(_mapped, box["ports"])) or "没有映射宿主机端口"}]
    how = [f"要跑命令时自动启动，闲置 {cells.idle_minutes():g} 分钟后停掉；工作区在卷里，睡着也不会丢。",
           "命令先到入口，由 sentinel 检查后转进来执行。",
           "它是一个 Docker 容器，不是整台虚拟机。"]
    proxy = urllib.parse.urlparse(box["env"].get("HTTP_PROXY", ""))
    if proxy.hostname in cs:
        gate = cs[proxy.hostname]
        boxes.append(_box(gate, "VM 上网的唯一出口，按白名单放行"))
        ports.append({"label": "上网出口", "value": f"{gate['name']} 容器内 {proxy.port}"})
    if not any(m["path"].startswith(("/home", "/export")) for m in box["mounts"]):
        how.append("它没有挂家目录，家目录由文件层读写。")
    paths = [{"label": "卷", "value": f"{m['path']} ← {m['source']}"} for m in box["mounts"]]
    paths.append({"label": "启停用的套接字", "value": containers.host()})
    return {"containers": boxes, "how": how, "ports": ports, "paths": paths, "ends": _ends()}


def fs_info() -> dict:
    cs = containers.inspect_all()
    srv, api = _publisher(cs, _port_of("HOME_API_URL", home_client.DEFAULT_URL))
    live = parse_live(containers.read_live(srv["name"], _LIVE))
    disk = next((m for m in live["mounts"] if m[0] == srv["env"].get("DEV")), None)
    if not disk:
        raise LookupError("家目录的盘没有挂上")
    boxes = [_box(srv, "文件服务，家目录在这里")]
    ports = [{"label": "读写接口", "value": _mapped(api)}]
    ports += [{"label": "NFS", "value": f"容器内 {n}，不对宿主机开放"}
              for n in live["ports"] if n != api["container_port"]]
    paths = [{"label": "家目录", "value": f"{disk[1]}（{disk[2]}，{disk[0]}，卷 {srv['env'].get('VOL')}）"}]
    rt = cs.get("runtime-cell")
    if rt:
        boxes.append(_box(rt, "常驻，挂着同一份家目录并报心跳"))
        if rt["running"]:
            paths += [{"label": f"{rt['name']} 的挂载", "value": f"{m[1]} ← {m[0]}"}
                      for m in parse_live(containers.read_live(rt["name"], _LIVE))["mounts"] if m[2].startswith("nfs")]
    paths += [{"label": "卷", "value": f"{m['path']} ← {m['source']}"} for m in srv["mounts"]]
    paths += [{"label": "活盘套接字", "value": s} for s in live["sockets"]]
    return {"containers": boxes, "ports": ports, "paths": paths, "how": [
        "独立于 VM：VM 睡着也能读写，读写文件不会叫醒它。",
        "不属于任何一个算力端：对话切到哪一端，后台都照样读写这里；而沙箱和本地电脑里跑的命令都看不到它。",
        "读：后端经接口直接读家目录。",
        "写：先进暂存队列，再由文件服务写进家目录，通常几秒；要 runtime-cell 的心跳在才会写入。",
        "家目录是一块活盘，数据存在 Cloudflare R2。"]}


def info() -> dict:
    out = {}
    for key, fn in (("vm", vm_info), ("fs", fs_info)):
        try:
            out[key] = fn()
        except Exception as exc:
            _log.warning("查 %s 的容器信息失败：%s: %s", key, type(exc).__name__, exc)
            out[key] = {"error": "暂时查不到容器信息"}
    return out
