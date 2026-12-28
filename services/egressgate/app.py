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
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

ALLOW = [d.strip().lower() for d in os.environ.get(
    "EGRESS_ALLOW",
    "wttr.in,api.frankfurter.app,api.frankfurter.dev,huggingface.co,*.huggingface.co,"
    "pypi.org,files.pythonhosted.org").split(",") if d.strip()]


def host_allowed(host):
    host = host.lower()
    return any(host == d or (d.startswith("*.") and host.endswith(d[1:]))
               for d in ALLOW)


def resolve_safe(host):
    """解析并检查全部结果 IP；任一不安全则整体拒绝。返回首个 IP。"""
    try:
        infos = socket.getaddrinfo(host, None, proto=socket.IPPROTO_TCP)
    except Exception:
        return None
    ips = {i[4][0] for i in infos}
    if not ips:
        return None
    for ip in ips:
        a = ipaddress.ip_address(ip)
        if (a.is_private or a.is_loopback or a.is_link_local
                or a.is_reserved or a.is_multicast or a.is_unspecified):
            return None
    # 优先 IPv4：容器网络默认没有 IPv6 出口，随手取到 AAAA 就是 Network unreachable
    return min(ips, key=lambda ip: (":" in ip, ip))


def pipe(a, b):
    try:
        while True:
            r, _, _ = select.select([a, b], [], [], 60)
            if not r:
                break
            for s in r:
                data = s.recv(65536)
                if not data:
                    return
                (b if s is a else a).sendall(data)
    except Exception:
        pass
    finally:
        for s in (a, b):
            try:
                s.close()
            except Exception:
                pass


class H(BaseHTTPRequestHandler):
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
            pass

    def do_CONNECT(self):
        host, _, port = self.path.partition(":")
        if not host_allowed(host):
            return self._deny("host not in allowlist")
        ip = resolve_safe(host)
        if not ip:
            return self._deny("resolution unsafe or failed")
        try:
            up = socket.create_connection((ip, int(port or 443)), timeout=15)
        except Exception as e:
            return self._deny(f"upstream failed: {e}")
        print(f"[egress] ALLOW CONNECT {host}:{port}", flush=True)
        self.send_response(200, "Connection Established")
        self.end_headers()
        self.close_connection = True
        pipe(self.connection, up)

    def do_GET(self):
        self._proxy_http()

    def do_POST(self):
        self._proxy_http()

    def _proxy_http(self):
        from urllib.parse import urlparse
        u = urlparse(self.path)
        host = u.hostname or ""
        if not host_allowed(host):
            return self._deny("host not in allowlist")
        ip = resolve_safe(host)
        if not ip:
            return self._deny("resolution unsafe or failed")
        port = u.port or 80
        try:
            up = socket.create_connection((ip, port), timeout=15)
        except Exception as e:
            return self._deny(f"upstream failed: {e}")
        print(f"[egress] ALLOW {self.command} {host}", flush=True)
        path = u.path or "/"
        if u.query:
            path += "?" + u.query
        lines = [f"{self.command} {path} HTTP/1.1", f"Host: {host}"]
        length = 0
        for k, v in self.headers.items():
            if k.lower() in ("proxy-connection", "connection", "host"):
                continue
            if k.lower() == "content-length":
                length = int(v)
            lines.append(f"{k}: {v}")
        lines.append("Connection: close")
        up.sendall(("\r\n".join(lines) + "\r\n\r\n").encode())
        if length:
            up.sendall(self.rfile.read(length))
        self.close_connection = True
        pipe(self.connection, up)


if __name__ == "__main__":
    print(f"[egress] up, allowlist: {ALLOW}", flush=True)
    ThreadingHTTPServer(("0.0.0.0", 3128), H).serve_forever()
