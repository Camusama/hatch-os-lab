"""「架构状态」面板 info 弹窗的内容：按服务、状态、计算三类讲，一句话怎么走，有哪些容器、端口、路径。

镜像名、容器名、开着还是停着、端口、路径每次都现查容器，查不到就报 error，不留写死的备用值。
说明文字是固定文案，改了实现要跟着改：
- 睡与醒分两层：里层是计算（主沙箱）和同伴的隔离环境，cells.py、warden.cell_sleep_round；外层是整台 VM，machine.py 和 platform-layer/
- 后端跑在宿主机上，多副本，对话记录在托管数据库：cluster/run-cluster.sh、db.py
- 命令通路：policy/gate.py 先问主人 → cells.ensure_awake 叫醒 → services/edge → services/sentinel 再核对 → services/sandbox
- 三个算力端：computes.py、vm_connector.py；本地电脑每条新命令都要批：policy/approval.py 的 host
- 文件服务在另一台一直开着的 VM 里，写入按到达顺序落盘：storage/、services/fileserver/staging.py
"""
import logging
import os
import urllib.parse

from agent.clients import containers, edge_client, platform_client
from agent.compute import cells, computes, lifecycle, machine, vmprovider

_log = logging.getLogger(__name__)

# 一次读出：挂载表、监听端口、/run 下的套接字。全部只读。
LIVE = ("cat /proc/mounts; echo @@; cat /proc/net/tcp /proc/net/tcp6 2>/dev/null; echo @@; "
         "find /run -maxdepth 1 -type s 2>/dev/null; true")


def parse_live(text: str) -> dict:
    """纯函数：LIVE 的输出 → {mounts: [(设备, 路径, 类型)], ports: [端口], sockets: [路径]}。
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


# 每个容器一句大白话；compose 里新加的服务没写在这里，照样会列在「服务」里，只是没有说明
_ROLES = {
    "edge": "入口，接后端发来的命令",
    "sentinel": "检查每条命令，合规矩才放行",
    "authd": "保管密码和连接密钥",
    "loginagent": "要登录网站时，由它取用密码",
    "hostsvc": "审查要发给同伴的消息",
    "egress-gate": "跑命令时上网的唯一出口，按白名单放行",
    "fileserver": "文件服务，读写家目录都找它",
    "runtime-cell": "挂着家目录的那一头；家目录本身在另一台 VM 里",
    "postgres": "本地备用数据库，平时不用",
    cells.VM: "命令在这里面跑；面板上的「HatchOS VM」那一行指的就是它",
}
_STATE = ("postgres",)


def _box(service: str, c: dict) -> dict:
    role = _ROLES.get(service, "")
    if service.startswith("peer-"):
        role = f"和 {service.removeprefix('peer-')} 往来的消息在这里处理"
    return {"name": c["name"], "image": c["image"], "running": c["running"], "role": role}


def _group(title: str, cs: dict, services: list[str], lines: list[str] | None = None) -> dict:
    return {"title": title, "lines": lines or [], "containers": [_box(s, cs[s]) for s in services]}


def _groups(cs: dict) -> list[dict]:
    order = list(_ROLES)
    peers = sorted(s for s in cs if s.startswith("peer-"))
    services = sorted((s for s in cs if s not in (cells.VM, *_STATE, *peers)),
                      key=lambda s: (order.index(s) if s in order else len(order), s))
    vm = cs[cells.VM]["name"]
    out = [
        _group("服务：整台醒着就一直开着", cs, services, [
            "接话、检查、保管密钥，都是普通的常驻服务。沙箱睡不睡，它们都照常开着；整台 VM 睡下时才跟着一起停，醒来自己恢复。",
            "文件服务不在这台里：它住在另一台一直开着的小 VM，见「文件（FS）」那行的说明。",
            "后端也是服务：听懂你的话、安排每一步。它直接跑在这台 Mac 上，不在下面的容器里，同时开着好几份，坏一份别的接着干。",
            "对话记录这类要紧的东西不留在服务里，放在下面的「状态」里；密钥由 hatch-authd 单独存一份。"]),
        _group("状态：睡着也不会丢", cs, [s for s in _STATE if s in cs], [
            "家目录：你的备忘、技能和文件，数据存在 Cloudflare R2。",
            "数据库：对话记录、任务、审批，用的是云上托管的数据库。",
            "两样都不在这台 VM 里：沙箱睡着、整台睡着，都照样能读能写，也不会把它叫醒。"]),
        _group("计算：用到才开", cs, [cells.VM], [
            f"只有 {vm} 一个。它可以单独睡、单独醒：点「HatchOS VM」那行的「休眠」或闲置满 {cells.idle_minutes():g} 分钟就停，有命令要跑再自动醒。",
            "为什么它能单独睡：没有命令要跑时，它开着也是白占内存，而记备忘、读技能用不着它。",
            "睡了不丢文件：它的工作区另外存着。睡前还开着的程序会停掉。",
            "正式的做法是给它一台用完就放的小虚拟机，这里用一个容器顶替。"])]
    if peers:
        out.append(_group("同伴的隔离环境", cs, peers, [
            f"和别人的助手往来时，每个同伴单独一间，互相看不见，也碰不到 {vm}。闲久了也会停，有消息再开，不归「HatchOS VM」那行的「休眠」按钮管。"]))
    return out


def _mapped(p: dict, front: int | None = None) -> str:
    """front：后端实际连的口，由平台层守着，再转给容器映射出来的那个口。"""
    gate = f"{p['host_ip']}:{front}（平台层守着）→ " if front and front != p["host_port"] else ""
    return f"宿主机 {gate}{p['host_ip']}:{p['host_port']} → 容器 {p['container_port']}"


def _ends() -> list[dict]:
    """命令能在哪几端跑。照实写：沙箱就是本机的容器，不是真的云。"""
    ready = {o["id"]: "已配置，可以选。" if o["ready"] else o["reason"].replace("：", "，") + "，所以不能选。" for o in computes.options()}
    return [
        {"label": "E2B", "value": "外部服务上的一台微型虚拟机，用到才开，闲两分钟就停。它的 /workspace 直接存在 Cloudflare R2，机器不开也能在设置的「文件和技能」里看和改；"
                                      "机器坏了、删了，再开一台，文件还在。" + ready["microvm"]},
        {"label": "HatchOS VM（默认）", "value": "就是上面「计算」里的 hatch-sandbox，一台完整的 Linux。它顶的是「云端电脑」的位置，但其实就在这台 Mac 上，不是真的云。"},
        {"label": "本地电脑", "value": "经你 Mac 上的连接器跑，不在沙箱里，从 /Users/Shared/hatch-workspace 开始。用的是单独的低权限账号，看不到你的个人文件夹；"
                                   "但它毕竟在你的电脑上，所以不管审批等级多松，每条新命令都要你先批准；选了「一律拒绝」就一条都不跑。"},
        {"label": "Sprites", "value": "云端的一台机器。" + ready["cloud"]},
        {"label": "文件", "value": "几端是各自独立的环境，文件互相看不见，也不做同步。切换只决定以后的命令在哪跑，不搬文件。"},
        {"label": "本地电脑没有", "value": "脚本型技能、留底和恢复、复制一台。其余三端各做各的，只是 E2B 不能复制一台。"},
        {"label": "怎么切", "value": "每条对话各选各的，新对话从 HatchOS VM开始；在哪条对话里切，就只换那一条，别的对话不变。在面板上点，或直接在对话里说。已经派出去的任务不受影响，还在派它时的那一端。"}]


def vm_info() -> dict:
    if vmprovider.provider_for(cells.VM) is not vmprovider.local_provider():
        raise LookupError("VM 不在本栈的容器里")
    cs = containers.inspect_all()
    box, sentinel = cs[cells.VM], cs["sentinel"]
    front = _port_of("EDGE_URL", edge_client.DEFAULT_URL)
    edge, edge_port = _publisher(cs, platform_client.behind(front))
    # 睡着时容器里没有进程可查，端口由 sentinel 报：就是它转发命令时真正用的地址
    port = edge_client.request("/status", None, main_agent=True, method="GET", look=True)["sandbox"]["port"]
    if box["running"]:
        now = "正在监听" if port in parse_live(containers.read_live(box["name"], LIVE))["ports"] else "没有在监听"
    else:
        now = "睡着，暂时没在监听"
    ports = [{"label": "命令入口", "value": _mapped(edge_port, front)},
             {"label": f"{box['name']} 的端口", "value": f"容器内 {port}（{now}）"},
             {"label": f"{box['name']} 对外", "value": "、".join(map(_mapped, box["ports"])) or "没有映射宿主机端口"}]
    name, gate = box["name"], None
    proxy = urllib.parse.urlparse(box["env"].get("HTTP_PROXY", ""))
    if proxy.hostname in cs:
        gate = cs[proxy.hostname]
        ports.append({"label": "上网出口", "value": f"{gate['name']} 容器内 {proxy.port}"})
    direct = ["你说的话先到后端，由它判断要做什么。大多数事不用计算：",
              "只聊天：后端直接回答。",
              "读写、改文件：后端直接找文件服务，不会叫醒沙箱。",
              f"给同伴发消息：审查过了，进同伴自己的隔离环境，不进 {name}。"]
    road = ["后端先看你定的审批等级：该问你的先弹卡，你点了同意才往下走。",
            f"{name} 要是睡着，这时才叫醒它，通常几秒，电脑忙的时候会久一点。",
            f"命令经入口 {edge['name']} 到 {sentinel['name']}，再对一遍审批规矩，没批过的在这里拦下。",
            f"放行后，在 {name} 里执行。" + (f"要上网的话，只能从 {gate['name']} 出去。" if gate else ""),
            "结果原路回到后端，再出现在对话里。"]
    parts = [{"title": "先说结论", "lines": [
                 f"整套东西分三类：服务、状态、计算。面板上的「HatchOS VM」指的只是计算这一块，也就是 {name}；它那行的「休眠」停的只有它。",
                 f"「整台 VM」是装着这些容器的那台虚拟机。它也会睡：里面都睡了、又闲满 {machine.idle_minutes():g} 分钟，或你点了那行的「休眠」。文件服务不在里面，它睡下时文件照样能读写。",
                 "有活要找它时，守在外面的平台层先接住，叫醒整台再送进去，要等一会儿，不会丢，也不会送两遍。",
                 "容器面板（localhost:5002）也住在里面。整台睡着时打开它，会先叫醒整台，等十几秒自动进入。"]},
             {"title": "一句话进来，走哪条路", "lines": direct},
             {"title": "要跑命令时，走这几步（默认在沙箱里跑）", "ordered": True, "lines": road}]
    trust = {"title": "架构图上那个虚线框", "lines": [
        "它画的是「归谁管」，不是一台机器：框里这一整套都归你自己。平台后端看不到消息内容，也拿不到连接密钥，所以保管密钥的 hatch-authd 画在框里。"]}
    paths = [{"label": "卷", "value": f"{m['path']} ← {m['source']}"} for m in box["mounts"]]
    paths.append({"label": "启停用的套接字", "value": containers.host()})
    return {"parts": parts, "groups": _groups(cs), "after": [trust], "ports": ports, "paths": paths, "ends": _ends()}


def _runtime_mounts(awake: bool) -> list[dict]:
    """装沙箱的那台开着时，它里面的 runtime 挂的也是这一份。睡着时没得看，也不为此叫醒它。"""
    rt = containers.inspect_all().get("runtime-cell") if awake else None
    if not rt or not rt["running"]:
        return []
    live = parse_live(containers.read_live(rt["name"], LIVE))
    return [{"label": f"{rt['name']} 的挂载", "value": f"{m[1]} ← {m[0]}"} for m in live["mounts"] if m[2].startswith("nfs")]


def fs_info(awake: bool = True) -> dict:
    cs, at = containers.storage(), containers.storage_host()
    srv = cs["fileserver"]
    live = parse_live(containers.read_live(srv["name"], LIVE, at))
    disk = next((m for m in live["mounts"] if m[0] == srv["env"].get("DEV")), None)
    if not disk:
        raise LookupError("家目录的盘没有挂上")
    ports = [{"label": "读写接口", "value": f"宿主机 {srv['env'].get('HOME_API_LISTEN', '')} → 存储 VM 同一个口"},
             {"label": "NFS", "value": "2049，只在两台 VM 之间通，不对这台 Mac 和局域网开放"}]
    paths = [{"label": "家目录", "value": f"{disk[1]}（{disk[2]}，{disk[0]}，卷 {srv['env'].get('VOL')}）"}]
    paths += _runtime_mounts(awake)
    paths += [{"label": "卷", "value": f"{m['path']} ← {m['source']}"} for m in srv["mounts"]]
    paths += [{"label": "活盘套接字", "value": s} for s in live["sockets"]]
    paths.append({"label": "启停用的套接字", "value": at})
    parts = [
        {"title": "先说结论", "lines": [
            "文件和算力是分开的：文件服务住在另一台小 VM 里，那台一直开着。装沙箱的「整台 VM」关了，文件照样能读能写，也不会因此把它叫醒。",
            "装沙箱的那台再醒来时，重新挂上的还是这同一份文件。"]},
        {"title": "读写一个文件的路", "lines": [
            f"读：你在对话里说 → 后端 → {srv['name']} 读出来 → 原路回到对话。",
            f"写：后端把内容交给 {srv['name']}，按先后写进家目录，写完马上就能读到。",
            "两样都不经过沙箱，也不经过装沙箱的那台 VM。"]},
        {"title": "谁看得到它", "lines": [
            "不管对话选了在哪里跑命令，后台都读写这同一份家目录。",
            "命令本身看不到它：E2B、HatchOS VM、本地电脑和 Sprites 各用各的工作文件夹。",
            "HatchOS VM的工作文件夹和脚本技能也存在这台小 VM 里，但和家目录分开放。沙箱醒着时才挂上，睡下就放掉；它睡着时，照样能在设置的「文件和技能」里看和改。"]},
        {"title": "人设和记忆", "lines": [
            "家目录里的 PERSONA.md 和 MEMORY.md：每次说话前现读、现带给助手。换到哪一端、机器断没断，它都还是同一个助手。",
            "在面板上点那两张卡片就能看和改，不会唤醒机器；机器里的命令看不到它们。"]},
        {"title": "除了存文件，它还有什么用", "lines": [
            "不唤醒机器的技能直接读它：输入框打「/」，上面那一组就是。",
            "每轮对话第一次动文件之前自动记一版，改坏了能退回。",
            "长任务中途机器断了能接着做：这一条靠的是工作文件夹，看「工作文件夹」那行的说明。"]},
        {"title": "文件存在哪", "lines": ["家目录是一块网络盘，数据存在 Cloudflare R2。小 VM 只是读写它的门，坏了重建一台，文件还在。"]}]
    took = lifecycle.recent()
    if took:
        parts.append({"title": "开关机要多久", "lines": [*took, "看文件、改文件不用开机，不花这些时间。"]})
    return {"parts": parts, "groups": [_group("管家目录的服务", cs, ["fileserver"])], "ports": ports, "paths": paths}


def info() -> dict:
    awake = machine.state() not in ("asleep", "waking", "going_to_sleep")
    out = {}
    for key, fn in (("vm", vm_info), ("fs", lambda: fs_info(awake))):
        if key == "vm" and not awake:   # 看说明不值得叫醒整台
            out[key] = {"error": "整台 VM 没醒着，里面的容器现在查不到，等它醒来再看。想现在看，可以打开容器面板（localhost:5002），会顺便叫醒它。"}
            continue
        try:
            out[key] = fn()
        except Exception as exc:
            _log.warning("查 %s 的容器信息失败：%s: %s", key, type(exc).__name__, exc)
            out[key] = {"error": "暂时查不到容器信息"}
    return out
