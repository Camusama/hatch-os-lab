"""出口门（egress gate）：沙箱/peer 区唯一的出网通道。

形态对应 OpenMausBot 的 egress gate、按云形态实现为独立服务：
- 所在区网络设为 internal（无 NAT 直出），一切外网流量只能经本门；
- 只放行白名单域名（EGRESS_ALLOW，逗号分隔，支持 *. 前缀）；
- 域名解析后逐个 IP 检查：私网/回环/链路本地（含云元数据
  169.254.169.254）/保留地址一律拒绝——防 DNS rebinding 把白名单
  域名指到内网；
- 每笔请求记一行日志（目标、放行/拒绝），可审计。

支持 HTTP 绝对 URI 代理与 HTTPS CONNECT 隧道。
"""
import ipaddress
import os
import select
import socket
import urllib.parse
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

ALLOW = [d.strip().lower() for d in os.environ.get(
    "EGRESS_ALLOW",
    "wttr.in,api.frankfurter.app,api.frankfurter.dev,huggingface.co,*.huggingface.co,"
    "pypi.org,files.pythonhosted.org").split(",") if d.strip()]


def host_allowed(host):
    host = host.lower()
    return any(host == d or (d.startswith("*.") and host.endswith(d[1:]))
               for d in ALLOW)


def is_internal(ip):
    address = ipaddress.ip_address(ip)
    return (address.is_private or address.is_loopback or address.is_link_local
            or address.is_reserved or address.is_multicast or address.is_unspecified)


def resolve_safe(host):
    """解析并检查全部结果 IP；任一不安全则整体拒绝。返回首个 IP。"""
    try:
        infos = socket.getaddrinfo(host, None, proto=socket.IPPROTO_TCP)
    except Exception:
        return None
    ips = {info[4][0] for info in infos}
    if not ips or any(is_internal(ip) for ip in ips):
        return None
    # 优先 IPv4：容器网络默认没有 IPv6 出口，随手取到 AAAA 就是 Network unreachable
    return min(ips, key=lambda ip: (":" in ip, ip))


def pipe(client, upstream):
    """两头互相转发，直到一头关掉或 60 秒没动静；最后两头都关。"""
    try:
        while True:
            readable, _, _ = select.select([client, upstream], [], [], 60)
            if not readable:
                break
            for source in readable:
                data = source.recv(65536)
                if not data:
                    return
                (upstream if source is client else client).sendall(data)
    except Exception:
        pass   # 任何一头断开都算正常结束
    finally:
        for sock in (client, upstream):
            try:
                sock.close()
            except Exception:
                pass   # 已经关了


class Handler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"

    def log_message(self, *a):
        pass

    def _deny(self, why):
        print(f"[egress] DENY {self.path} ({why})", flush=True)
        body = b"egress denied"
        self.send_response(403)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        try:
            self.wfile.write(body)
        except Exception:
            pass   # 对方等不及先断了

    def do_CONNECT(self):
        host, _, port = self.path.partition(":")
        ip = self._allowed_ip(host)
        upstream = ip and self._connect(ip, port or 443)
        if not upstream:
            return
        print(f"[egress] ALLOW CONNECT {host}:{port}", flush=True)
        self.send_response(200, "Connection Established")
        self.end_headers()
        self.close_connection = True
        pipe(self.connection, upstream)

    def do_GET(self):
        self._proxy_http()

    def do_POST(self):
        self._proxy_http()

    def _proxy_http(self):
        url = urllib.parse.urlparse(self.path)
        host = url.hostname or ""
        ip = self._allowed_ip(host)
        upstream = ip and self._connect(ip, url.port or 80)
        if not upstream:
            return
        print(f"[egress] ALLOW {self.command} {host}", flush=True)
        path = url.path or "/"
        if url.query:
            path += "?" + url.query
        lines = [f"{self.command} {path} HTTP/1.1", f"Host: {host}"]
        length = 0
        for name, value in self.headers.items():
            if name.lower() in ("proxy-connection", "connection", "host"):
                continue
            if name.lower() == "content-length":
                length = int(value)
            lines.append(f"{name}: {value}")
        lines.append("Connection: close")
        upstream.sendall(("\r\n".join(lines) + "\r\n\r\n").encode())
        if length:
            upstream.sendall(self.rfile.read(length))
        self.close_connection = True
        pipe(self.connection, upstream)

    def _allowed_ip(self, host):
        """能去就返回要连的 IP；不能去就已经回了拒绝，返回 None。"""
        if not host_allowed(host):
            return self._deny("host not in allowlist")
        return resolve_safe(host) or self._deny("resolution unsafe or failed")

    def _connect(self, ip, port):
        """连上就返回 socket；连不上就已经回了拒绝，返回 None。"""
        try:
            return socket.create_connection((ip, int(port)), timeout=15)
        except Exception as e:
            return self._deny(f"upstream failed: {e}")


if __name__ == "__main__":
    print(f"[egress] up, allowlist: {ALLOW}", flush=True)
    ThreadingHTTPServer(("0.0.0.0", 3128), Handler).serve_forever()
