"""平台层（platform-layer/，住在 VM 外面）的控制口客户端：整台 VM 睡着还是醒着，叫醒它，请它睡下。

两种用法，调用方自己挑：
- 要办事的：先 ensure_awake / before(url)，等整台醒了再发请求，不拿自己的短超时去赌冷启动。
- 只看一眼的（面板、设置页、协调器探活）：走 look(url) 换成观察口，睡着时直接连不上，绝不叫醒它。
平台层只守本机 hatch 那台 VM 的三个口；文件服务直接跑在这台 Mac 上（docs/storage-layer.md），直接连。别的地址（VPS 隧道、测试里的假服务）不归它管，一律当醒着。
"""
import http.client
import json
import logging
import os
import pathlib
import socket
import urllib.parse

_log = logging.getLogger(__name__)
SOCK = os.environ.get("PLATFORM_SOCK") or str(pathlib.Path.home() / ".hatch-platform/control.sock")
LOOK_TIMEOUT_S = 2
SWITCH_TIMEOUT_S = 600     # 开关一次最久等多久；平台层自己有更短的时限，会先说清楚哪里不对
# 守着的口 → (观察口, 容器真正映射的口)，与 platform-layer/hatch.json 同一份
PORTS = {18088: (19188, 17088), 18081: (19181, 17081), 18082: (None, 17082)}


class _Unix(http.client.HTTPConnection):
    def connect(self):
        self.sock = socket.socket(socket.AF_UNIX)
        self.sock.settimeout(self.timeout)
        self.sock.connect(SOCK)


def _call(method: str, path: str, timeout: float) -> tuple[int, dict]:
    c = _Unix("platform", timeout=timeout)
    try:
        c.request(method, path)
        r = c.getresponse()
        return r.status, json.loads(r.read())
    finally:
        c.close()


def _port(url: str) -> int | None:
    u = urllib.parse.urlsplit(url)
    return u.port if u.hostname in ("localhost", "127.0.0.1") and u.port in PORTS else None


def guards(url: str) -> bool:
    return _port(url) is not None


def status() -> dict:
    """state：awake / asleep / waking / going_to_sleep；问不到平台层是 unknown。"""
    try:
        return _call("GET", "/status", LOOK_TIMEOUT_S)[1]
    except (OSError, ValueError, http.client.HTTPException) as exc:
        _log.debug("问不到平台层：%s", exc)
        return {"state": "unknown"}


def state(url: str) -> str:
    """这个地址背后那台机器的状态。不归平台层管的，一律 awake。"""
    return status()["state"] if guards(url) else "awake"


def ensure_awake() -> bool:
    """等整台 VM 醒着才返回；返回刚才是不是真的睡着。叫不醒抛 RuntimeError，这时什么都还没发出去。"""
    if status()["state"] == "awake":
        return False
    try:
        code, body = _call("POST", "/wake?auto=1", SWITCH_TIMEOUT_S)
    except (OSError, ValueError, http.client.HTTPException) as exc:
        raise RuntimeError(f"整台 VM 叫不醒：平台层没有应答（{exc}）") from exc
    if code != 200:
        raise RuntimeError(f"整台 VM 没有叫醒：{body.get('error')}")
    return True


def before(url: str) -> bool:
    """往这个地址发请求之前先过这里。"""
    return guards(url) and ensure_awake()


def look(url: str) -> str:
    """同一个服务的观察口：不叫醒 VM，也不算有人在用。"""
    port = _port(url)
    seen = port and PORTS[port][0]
    return url.replace(f":{port}", f":{seen}", 1) if seen else url


def behind(port: int) -> int:
    """容器在宿主机上真正映射的口。"""
    return PORTS[port][1] if port in PORTS else port


def wake() -> str | None:
    """主人手动点的唤醒：刚失败过也马上再试。成功是 None，否则是原因。"""
    code, body = _call("POST", "/wake", SWITCH_TIMEOUT_S)
    return None if code == 200 else str(body.get("error"))


def sleep(idle_s: float) -> str | None:
    """请平台层停整台 VM，停好才返回。idle_s=0 是主人手动点的。成功是 None，否则是没停的原因。"""
    code, body = _call("POST", f"/sleep?idle_s={idle_s:g}", SWITCH_TIMEOUT_S)
    return None if code == 200 else str(body.get("error"))


def renew() -> str | None:
    """请平台层换一台新机器：关机、删掉旧的、留下数据盘、起新的，都好了才返回。成功是 None，否则是原因。"""
    code, body = _call("POST", "/renew", SWITCH_TIMEOUT_S)
    return None if code == 200 else str(body.get("error"))
