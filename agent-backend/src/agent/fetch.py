"""编排层的轻量取数：后端进程自己发一个 HTTPS GET，把文本 / JSON 原样拿回来。

不经过 VM，也就不会叫醒它。后端进程跑在宿主机上，够得着局域网、本机各服务，
手里还有用户的文件，所以不能什么网址都取。规矩与沙箱的出口门（services/egressgate）一致：
  - 只放行白名单域名（FETCH_ALLOW，逗号分隔，支持 *. 前缀）；
  - 域名解析出的 IP 必须全是公网地址，且就连检查过的那个 IP（防解析结果中途换成内网）；
  - 只有 GET、只有 HTTPS 443；不带任何凭证；不跟跳转（跳转目标没过白名单）；
  - 有超时、有大小上限，超限算失败，不返回半截数据。
"""
from __future__ import annotations

import http.client
import ipaddress
import os
import socket
import ssl
import time
import urllib.parse

ALLOW = [d.strip().lower() for d in os.environ.get(
    "FETCH_ALLOW", "api.open-meteo.com,geocoding-api.open-meteo.com").split(",") if d.strip()]
TIMEOUT_S = 15
MAX_BYTES = 20_000   # 原文整段进模型上下文，不宜大


class FetchError(Exception):
    """没有取到。文字直接给模型看，要说清原因。"""


def host_allowed(host: str) -> bool:
    return any(host == d or (d.startswith("*.") and host.endswith(d[1:])) for d in ALLOW)


def resolve_public(host: str) -> str:
    try:
        ips = {i[4][0] for i in socket.getaddrinfo(host, 443, type=socket.SOCK_STREAM)}
    except OSError as e:
        raise FetchError(f"域名解析失败（{e}）")
    if not ips or not all(ipaddress.ip_address(ip).is_global for ip in ips):
        raise FetchError("域名解析到了非公网地址，不取")
    return min(ips, key=lambda ip: (":" in ip, ip))   # 优先 IPv4


class _PinnedHTTPS(http.client.HTTPSConnection):
    """连指定 IP，证书仍按域名校验。"""

    def __init__(self, host: str, ip: str):
        self._ctx = ssl.create_default_context()
        super().__init__(host, 443, timeout=TIMEOUT_S, context=self._ctx)
        self._ip = ip

    def connect(self):
        raw = socket.create_connection((self._ip, 443), TIMEOUT_S)
        self.sock = self._ctx.wrap_socket(raw, server_hostname=self.host)


def check_url(url: str) -> urllib.parse.SplitResult:
    try:
        u = urllib.parse.urlsplit(url.strip())
        port = u.port
    except ValueError:
        raise FetchError("网址格式不对")
    if u.scheme != "https" or port not in (None, 443) or u.username or u.password:
        raise FetchError("只能取普通的 https 网址（默认端口、不带账号）")
    if not host_allowed((u.hostname or "").lower()):
        raise FetchError(f"{u.hostname} 不在允许取数的网站名单里，现在只有：{'、'.join(ALLOW)}")
    return u


def fetch(url: str) -> dict:
    """返回 {status, body, ip, ms}；任何没取到的情况抛 FetchError。"""
    u = check_url(url)
    host = u.hostname.lower()
    ip = resolve_public(host)
    target = urllib.parse.quote(u.path or "/", safe="/%:@!$&'()*+,;=-._~")
    if u.query:
        target += "?" + urllib.parse.quote(u.query, safe="/?%:@!$&'()*+,;=-._~")
    t0 = time.monotonic()
    conn = _PinnedHTTPS(host, ip)
    try:
        conn.request("GET", target, headers={
            "User-Agent": "hatch-fetch/1.0", "Accept": "application/json, text/*",
            "Accept-Encoding": "identity"})
        resp = conn.getresponse()
        raw = resp.read(MAX_BYTES + 1)
        status = resp.status
        ctype = (resp.getheader("Content-Type") or "").lower()
    except (OSError, http.client.HTTPException) as e:
        raise FetchError(f"连接出错（{type(e).__name__}: {e}）")
    finally:
        conn.close()
    body = raw[:MAX_BYTES].decode("utf-8", "replace")
    if status != 200:
        raise FetchError(f"对方返回 HTTP {status}：{body[:300]}")
    if len(raw) > MAX_BYTES:
        raise FetchError(f"内容超过 {MAX_BYTES} 字节，没有采用；请缩小要取的范围")
    if ctype and not ("json" in ctype or ctype.startswith("text/")):
        raise FetchError(f"内容不是文本或 JSON（{ctype}）")
    return {"status": status, "body": body, "ip": ip, "ms": round((time.monotonic() - t0) * 1000)}
