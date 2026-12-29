"""认出「请求是从沙箱区来的」，以及「这个 env 对应哪台沙箱」。

sandbox 里跑的是 agent 写的任意代码，它没有资格对 sentinel 说话：sentinel 只主动
调用它，永不接受它发起的请求（它伪造 caller 字段就能冒充别的 cell，这是本实验里
最真实的一条攻击面）。教学版按来源网段排除，主沙箱与所有 fork 一视同仁；
原图靠内核盖章的调用方身份。
"""
import ipaddress
import re
import socket

from storage import pg

MAIN_SANDBOX = "http://sandbox:8009"
FORK_ENV = re.compile(r"^fork-([0-9a-f]{8})$")

_zone = None   # 沙箱区网段，第一次用到时才认


def from_sandbox(client_ip):
    """网段还没认出来时一律当沙箱拒绝。"""
    global _zone
    if _zone is None:
        _zone = _find_zone()
        if _zone is None:
            print("[sandbox-zone] unknown, refusing (fail-closed)", flush=True)
            return True
    return ipaddress.ip_address(client_ip) in _zone


def sandbox_base(action, env):
    """env -> 目标沙箱的地址；不许去的返回 None。每次现查 forks 表，
    drop 之后的下一个请求就进不去。库连不上会抛出，由调用方 fail-closed。"""
    if env == "main":
        return MAIN_SANDBOX
    fork = FORK_ENV.match(env) if isinstance(env, str) else None
    # 检查点只属于主沙箱，fork 不挂检查点卷
    if not fork or "_checkpoint_" in action:
        return None
    with pg() as c:
        running = c.execute("select 1 from forks where id = %s and status = 'running'",
                            (env,)).fetchone()
    return f"http://sandbox-{fork[1]}:8009" if running else None


def _find_zone():
    """本机直连网段里包含出口门（或主沙箱）的那一个。
    沙箱会休眠，出口门常驻，所以先问出口门。"""
    networks = _direct_networks()
    for name in ("egress-gate", "sandbox"):
        try:
            ip = ipaddress.ip_address(socket.gethostbyname(name))
        except OSError:
            continue
        for network in networks:
            if ip in network:
                return network
    return None


def _direct_networks():
    """路由表里除默认路由外的网段。/proc/net/route 的地址是小端十六进制。"""
    networks = []
    with open("/proc/net/route") as f:
        for line in f.readlines()[1:]:
            fields = line.split()
            dest, mask = (socket.inet_ntoa(bytes.fromhex(x)[::-1])
                          for x in (fields[1], fields[7]))
            if mask != "0.0.0.0":
                networks.append(ipaddress.ip_network(f"{dest}/{mask}"))
    return networks
