#!/usr/bin/env python3
"""执行间和出口门的离线测试：假 DNS、从连接里认名字、往外传的额度、装过的软件怎么记怎么装回来。
    cd agent-backend && env -i HOME=$HOME PATH=/usr/bin:/bin .venv/bin/python tests/cell_tests.py
"""
import json
import os
import pathlib
import socket
import ssl
import struct
import sys
import tempfile
import threading

SVC = pathlib.Path(__file__).resolve().parents[2] / "services"
sys.path[:0] = [str(SVC / "egressgate"), str(SVC / "sandbox")]
import budget
import names
import software

import importlib.util
spec = importlib.util.spec_from_file_location("gate", SVC / "egressgate/app.py")
gate = importlib.util.module_from_spec(spec)
spec.loader.exec_module(gate)
BAD = 0


def check(name, got, want=True):
    global BAD
    BAD += got != want
    print(("PASS  " if got == want else f"FAIL  {got!r} != {want!r}  ") + name, flush=True)


# ---- 假 DNS
def query(name, kind):
    labels = b"".join(bytes([len(p)]) + p.encode() for p in name.split("."))
    return b"\xab\xcd\x01\x00\x00\x01" + b"\0" * 6 + labels + b"\0" + struct.pack("!HH", kind, 1)


a = names.answer(query("pypi.org", 1), "198.18.0.2")
check("问什么名字都答出口门的地址，编号对得上", (a[:2], a[-4:], a[6:8]), (b"\xab\xcd", socket.inet_aton("198.18.0.2"), b"\0\x01"))
a = names.answer(query("pypi.org", 28), "198.18.0.2")
check("问 IPv6 答没有，不报错", (a[3] & 0xF, a[6:8]), (0, b"\0\0"))
check("看不懂的不答", (names.answer(b"x", "198.18.0.2"), names.answer(query("a.b", 1)[:-3], "198.18.0.2")), (None, None))

# ---- 从第一段话里认名字
client, wire = ssl.MemoryBIO(), ssl.MemoryBIO()
tls = ssl.create_default_context().wrap_bio(client, wire, server_hostname="files.PythonHosted.org")
try:
    tls.do_handshake()
except ssl.SSLWantReadError:
    pass
hello = wire.read()
check("TLS 握手里的域名", gate.server_name(hello), "files.pythonhosted.org")
check("握手没收全就接着等", (gate.server_name(hello[:4]), gate.server_name(hello[:60])), (None, None))
check("不是 TLS 的不给过", gate.server_name(b"GET / HTTP/1.1\r\n\r\n"), "")
check("HTTP 的 Host", gate.http_target(b"GET / HTTP/1.1\r\nhost: Deb.Debian.org:80\r\n\r\n"), (b"GET", "deb.debian.org"))
check("白名单：子域名、像但不是的", [gate.host_allowed(h) for h in ("cdn.huggingface.co", "evilhuggingface.co", "", "example.com")],
      [True, False, False, False])


def refused(host):
    try:
        gate.resolve_safe(host)
        return False
    except gate.Refused:
        return True


check("白名单域名被指到内网也不去", [refused(h) for h in ("127.0.0.1", "169.254.169.254", "198.18.0.2", "10.0.0.1")], [True] * 4)


def ask(port, sent):
    ours, theirs = socket.socketpair()
    threading.Thread(target=gate.handle, args=(theirs, "198.18.0.130", port), daemon=True).start()
    ours.sendall(sent)
    ours.settimeout(5)
    got = b""
    while chunk := ours.recv(4096):
        got += chunk
    return got


check("明文 HTTP 写请求被拒，说得出原因", "只许读" in ask(80, b"POST / HTTP/1.1\r\nHost: pypi.org\r\n\r\n").decode())
check("HTTPS 去不了的地方，对方看到的是拒绝访问", ask(443, hello.replace(b"files.pythonhosted.org", b"files.pythonhosted.xyz")
                                       if b"files.pythonhosted.org" in hello else hello.replace(b"files.PythonHosted.org", b"files.pythonhosted.xyz")),
      gate.ACCESS_DENIED)

# ---- 额度
now = [0.0]
b = budget.Budget(clock=lambda: now[0])
MB = 1024 * 1024
check("一个来源往一个域名两兆封顶", (b.spend("a", "x", 2 * MB), b.spend("a", "x", 1)), (True, False))
check("换个域名还能传，合计五兆封顶", (b.spend("a", "y", 2 * MB), b.spend("b", "x", MB), b.spend("b", "z", 1)), (True, True, False))
now[0] = 3601
check("过了一小时重新算", b.spend("a", "x", MB))

# ---- 装过的软件
box = pathlib.Path(tempfile.mkdtemp())
software.LEDGER, software.BASELINE = str(box / "w/.hatch/software.json"), str(box / "base.json")
machine = {"apt": {"curl"}, "pip": {"pip==1"}}
software.installed = lambda: {k: set(v) for k, v in machine.items()}
software._write(software.BASELINE, machine)
ran = []
software._install = lambda missing: ran.append(missing) or [machine[k].update(v) for k, v in missing.items()]


def ledger():
    return json.loads(pathlib.Path(software.LEDGER).read_text()) if os.path.exists(software.LEDGER) else None


machine["apt"].add("tree")
software.note("ls -la")
check("和装软件无关的命令不去查", ledger(), None)
software.note("apt-get install tree")
check("只记用户装的，镜像自带的不记", ledger(), {"apt": ["tree"], "pip": []})
machine = {"apt": {"curl"}, "pip": {"pip==1"}}
software.replay()
check("换了一台：照账本装回来", (ran, software.describe()), ([{"apt": {"tree"}, "pip": set()}], {"status": "ready", "missing": []}))
software.replay()
check("没缺就不装", len(ran), 1)
machine["apt"].discard("tree")
software.note("apt remove tree")
check("用户卸了的，账本里也去掉", ledger(), {"apt": [], "pip": []})

software._write(software.LEDGER, {"apt": {"tree", "-oAPT::x=1"}, "pip": {"a==1", "git+https://x"}})
check("账本里不像包名的不装", software.plan(software._read(software.LEDGER), {"apt": set(), "pip": set()}), {"apt": {"tree"}, "pip": {"a==1"}})


def broken(missing):
    raise RuntimeError("没网")


software._install = broken
software.replay()
check("装不回来照实说", (software.describe()["status"], "没能装回来" in software.remark()), ("failed", True))
machine["apt"].add("jq")
software.note("apt install jq")
check("没装回来的还留在账本里", ledger(), {"apt": ["jq", "tree"], "pip": ["a==1"]})

# ---- 挂载：整台睡醒之后都得还在
import yaml
ROOT = pathlib.Path(software.__file__).resolve().parents[2]


class Loose(yaml.SafeLoader):   # compose 自己的标签（!override）按普通内容读
    pass


Loose.add_multi_constructor("!", lambda loader, _tag, node: loader.construct_sequence(node, deep=True))
for name in ("docker-compose.yml", "storage/r2.yml", "storage/compute.yml"):
    mounts = yaml.load((ROOT / name).read_text(encoding="utf-8"), Loose)["services"]["sandbox"]["volumes"]
    check(f"{name}：不直接挂镜像（Docker 重启后不会重新挂上）", [m for m in mounts if isinstance(m, dict) and m["type"] == "image"], [])
    check(f"{name}：工具盘只读，家目录是真磁盘", ("tools:/opt/tools:ro" in mounts, "cell_home:/root" in mounts), (True, True))

sys.exit(bool(BAD))
