"""出口门：执行间唯一的出网通道，是 Sentinel 管网络的那只手。

对应 Muse：容器里解析不到真地址，出站全被引到 Sentinel 的代理，改环境变量没有用。这里：
- 执行间的网是 internal，没有直接出去的路；域名一律解析到本门（names.py）；
- 本门在 80、443 上接，从请求自己带的名字（HTTP 的 Host、TLS 的 SNI）认出要去哪；
- 只放行白名单（EGRESS_ALLOW，逗号分隔，支持 *. 前缀）；
- 真地址由本门去查，逐个检查：私网、回环、链路本地（含云元数据 169.254.169.254）、保留段一律拒绝，
  防止白名单域名被指到内网；
- 明文 HTTP 只许读（GET、HEAD）；往外传的字节有预算（budget.py）；
- 每个连接记一行日志。
做不到的如实写：HTTPS 不拆开看，所以分不出读和写，只能靠白名单和预算；别的端口一律不通。
"""
import ipaddress
import os
import select
import socket
import struct
import threading

import budget
import names

ALLOW = [d.strip().lower() for d in os.environ.get(
    "EGRESS_ALLOW",
    "wttr.in,api.frankfurter.app,api.frankfurter.dev,huggingface.co,*.huggingface.co,"
    "pypi.org,files.pythonhosted.org,deb.debian.org,registry.npmjs.org").split(",") if d.strip()]
READS = (b"GET", b"HEAD")
HEAD_LIMIT, IDLE_S, HELLO_S = 65536, 60, 10
ACCESS_DENIED = b"\x15\x03\x03\x00\x02\x02\x31"   # TLS 警报：对方会看到 access denied，不是莫名断线

_budget = budget.Budget()


class Refused(Exception):
    pass


def host_allowed(host):
    return any(host == d or (d.startswith("*.") and host.endswith(d[1:])) for d in ALLOW)


def is_internal(ip):
    address = ipaddress.ip_address(ip)
    return (address.is_private or address.is_loopback or address.is_link_local
            or address.is_reserved or address.is_multicast or address.is_unspecified)


def resolve_safe(host):
    """解析并检查全部结果；有一个不安全就整个拒绝。"""
    try:
        infos = socket.getaddrinfo(host, None, proto=socket.IPPROTO_TCP)
    except OSError as exc:
        raise Refused(f"解析不了：{exc}") from None
    ips = {info[4][0] for info in infos}
    if not ips or any(is_internal(ip) for ip in ips):
        raise Refused("解析到了内网地址")
    # 优先 IPv4：容器网络默认没有 IPv6 出口，随手取到 AAAA 就是 Network unreachable
    return min(ips, key=lambda ip: (":" in ip, ip))


# ---------- 从第一段话里认出要去哪 ----------

def server_name(hello):
    """TLS ClientHello → 要去的域名。没写名字、看不懂的返回空串；还没收全返回 None。"""
    if len(hello) < 5:
        return None
    if hello[0] != 0x16:
        return ""
    if len(hello) < 5 + struct.unpack("!H", hello[3:5])[0]:
        return None
    try:
        at = 5 + 4 + 2 + 32
        at += 1 + hello[at]                                         # session id
        at += 2 + struct.unpack("!H", hello[at:at + 2])[0]          # cipher suites
        at += 1 + hello[at]                                         # compression
        end = at + 2 + struct.unpack("!H", hello[at:at + 2])[0]
        at += 2
        while at + 4 <= end:
            kind, size = struct.unpack("!HH", hello[at:at + 4])
            if kind == 0:
                length = struct.unpack("!H", hello[at + 7:at + 9])[0]
                return hello[at + 9:at + 9 + length].decode("ascii").lower()
            at += 4 + size
    except (IndexError, struct.error, UnicodeDecodeError):
        pass   # 不成样子的握手，当没写名字
    return ""


def http_target(head):
    """HTTP 请求头 → (方法, 域名)。还没收全返回 None。"""
    if b"\r\n\r\n" not in head:
        return None
    first, *fields = head.split(b"\r\n\r\n")[0].split(b"\r\n")
    host = next((f.split(b":", 1)[1].strip() for f in fields if f.lower().startswith(b"host:")), b"")
    return first.split(b" ")[0], host.decode("ascii", "replace").split(":")[0].lower()


def hear(client, parse):
    """一直收到 parse 看得懂为止，返回 (收到的, 看出来的)。"""
    client.settimeout(HELLO_S)
    heard = b""
    while True:
        found = parse(heard)
        if found is not None:
            return heard, found
        more = client.recv(8192)
        if not more or len(heard) > HEAD_LIMIT:
            raise Refused("没说清要去哪")
        heard += more


# ---------- 一个连接 ----------

def carry(client, upstream, source, host, first, more):
    """两头互相转发，直到一头关掉或一阵没动静。往外传的先过预算。more=False：第一段之后不再替它往外说。"""
    client.settimeout(IDLE_S)
    pending, ears = first, [client, upstream] if more else [upstream]
    while True:
        if pending and not _budget.spend(source, host, len(pending)):
            raise Refused("一小时内往外传得太多")
        if pending:
            upstream.sendall(pending)
        pending = b""
        readable, _, _ = select.select(ears, [], [], IDLE_S)
        if not readable:
            return
        if upstream in readable:
            data = upstream.recv(65536)
            if not data:
                return
            client.sendall(data)
        if client in readable:
            pending = client.recv(65536)
            if not pending:
                return


def plain_http(client):
    """一个连接上只走一个请求：后面的请求可能换了 Host 或方法。"""
    heard, (method, host) = hear(client, http_target)
    if method not in READS:
        raise Refused(f"明文 HTTP 只许读，不许 {method.decode('ascii', 'replace')[:10]}", host)
    head = heard.split(b"\r\n\r\n")[0].split(b"\r\n")
    kept = [line for line in head if not line.lower().startswith((b"connection:", b"proxy-connection:", b"content-length:",
                                                                  b"transfer-encoding:"))]
    return host, b"\r\n".join([*kept, b"Connection: close", b"", b""])


def tls(client):
    heard, host = hear(client, server_name)
    return host, heard


def refusal(port, why):
    if port == 443:
        return ACCESS_DENIED
    body = f"出口门没有放行：{why}\n".encode()
    return (b"HTTP/1.1 403 Forbidden\r\nContent-Type: text/plain; charset=utf-8\r\nConnection: close\r\n"
            b"Content-Length: " + str(len(body)).encode() + b"\r\n\r\n" + body)


def handle(client, source, port):
    host, upstream, talking = "", None, False
    try:
        host, first = (tls if port == 443 else plain_http)(client)
        if not host_allowed(host):
            raise Refused("不在白名单里")
        upstream = socket.create_connection((resolve_safe(host), port), timeout=15)
        print(f"[egress] ALLOW {source} {host}:{port}", flush=True)
        talking = True
        carry(client, upstream, source, host, first, more=port == 443)
    except Refused as exc:
        why = str(exc.args[0])
        print(f"[egress] DENY {source} {host or (exc.args[1] if exc.args[1:] else '?')}:{port} ({why})", flush=True)
        if not talking:
            _tell(client, refusal(port, why))
    except OSError as exc:
        if not talking:
            print(f"[egress] FAIL {source} {host or '?'}:{port} ({exc})", flush=True)
    finally:
        for sock in filter(None, (client, upstream)):
            sock.close()


def _tell(client, text):
    try:
        client.sendall(text)
    except OSError:
        pass   # 对方等不及先断了


def listen(ip, port):
    door = socket.create_server((ip, port), backlog=64)
    while True:
        client, (source, _) = door.accept()
        threading.Thread(target=handle, args=(client, source, port), daemon=True).start()


if __name__ == "__main__":
    inside = os.environ["EGRESS_IP"]   # 执行间那张网上的地址，只在这一面听
    names.serve(inside)
    print(f"[egress] up on {inside}, allowlist: {ALLOW}", flush=True)
    threading.Thread(target=listen, args=(inside, 80), daemon=True).start()
    listen(inside, 443)
