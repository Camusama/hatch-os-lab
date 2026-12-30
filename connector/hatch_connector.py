#!/usr/bin/env python3
"""Hatch 本机连接器：跑在用户 Mac 上的独立进程，主动连出去找后台，收命令、核对、交给低权限账号跑、回结果。

    hatch_connector.py pair --server http://127.0.0.1:2024   配对（配对码从标准输入读，不留在命令历史里）
    hatch_connector.py run                                   常驻
    hatch_connector.py status                                看配对、执行器和开机自动上线
    hatch_connector.py autostart on|off                      登录这台 Mac 后自动上线（只写你自己的 LaunchAgents）

消息形状照 meta/muse-gadget-sdk 的 link.*，说明见 docs/local-connector.md。只用标准库。
它自己不解释命令：跑命令的是 /usr/local/libexec/hatch-connector/hatch-run，以另一个低权限账号执行。
执行器没装好就一条都不跑，绝不改用你的账号跑。
"""
import argparse
import fcntl
import hashlib
import json
import logging
import os
import pathlib
import platform
import plistlib
import pwd
import socket
import subprocess
import sys
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
import uuid

VERSION = "1"
ACCOUNT = "_hatchrun"
# -H：用那个账号自己的家目录。这台 Mac 的 sudo 默认把你的 HOME 带过去，命令里的 ~ 和临时文件夹会指到读不了的地方
RUNNER = ["/usr/bin/sudo", "-n", "-H", "-u", ACCOUNT, "/usr/local/libexec/hatch-connector/hatch-run"]
CONFIG = pathlib.Path.home() / ".hatch-connector" / "pairing.json"
LABEL = "com.marcus.hatch-connector"
AGENT = pathlib.Path.home() / "Library" / "LaunchAgents" / (LABEL + ".plist")
MAX_MESSAGE_BYTES = 256 * 1024
MAX_CONCURRENT = 4
DEFAULT_TIMEOUT_MS = 120_000
MAX_TIMEOUT_MS = 600_000
RUN_DEFAULT_S, RUN_MAX_S = 15, 120   # 跑命令的时限，和审批卡同一套
KILL_GRACE_S = 5          # 执行器自己会按时限停；它没停就由这边断开，它随之整组停掉
RESULT_TRIES = 3          # 结果送不出去就算了：后台会如实记成结果不明，不补发、不重跑
RETRY_S = (1, 2, 5, 10)
TEXT = {"type": "string"}
COMMANDS = {
    "system.run": {"description": "用 bash 跑一条命令，返回 stdout、stderr 和退出码。每路输出超过 96 KiB 会截断。",
                   "required": {"command": {**TEXT, "description": "要跑的命令"}},
                   "optional": {"cwd": {**TEXT, "description": "从哪个文件夹开始，默认是专用工作文件夹"},
                                "timeout_ms": {"type": "integer", "description": "多久没跑完就停，默认 15000，最长 120000"}},
                   "timeout_ms": RUN_MAX_S * 1000 + 5000},
    "file.read": {"description": "读文件，一次最多 64 KiB，base64。没读完就用 next_offset 接着读。",
                  "required": {"path": {**TEXT, "description": "绝对路径"}},
                  "optional": {"offset": {"type": "integer", "description": "从第几个字节开始，默认 0"},
                               "limit": {"type": "integer", "description": "最多读多少字节，上限 65536"}}},
    "file.write": {"description": "分块写文件，一块最多 64 KiB，base64。从 offset 0 按顺序写，最后一块带 final=true，核对 sha256 后整体换上。",
                   "required": {"path": {**TEXT, "description": "绝对路径"}, "data_b64": {**TEXT, "description": "这一块的内容"}},
                   "optional": {"offset": {"type": "integer", "description": "这一块从第几个字节开始"},
                                "final": {"type": "boolean", "description": "是不是最后一块"},
                                "sha256": {**TEXT, "description": "整个文件的 SHA-256，最后一块时核对"},
                                "create_parents": {"type": "boolean", "description": "上级文件夹没有就建"},
                                "overwrite": {"type": "boolean", "description": "已有同名文件时是否替换，默认是"}}},
    "device.health": {"description": "这台电脑的状况：开机多久、负载、内存、硬盘、系统版本。", "required": {}, "optional": {}},
}
log = logging.getLogger("hatch-connector")


class Offline(Exception):
    """连不上后台，或者它回了错。"""


class Unpaired(Exception):
    """后台说这台已经不在配对里了。"""


def run_seconds(params):
    """system.run 最多跑几秒。只看批过的参数，不看信封上的 timeout_ms：批的是 15 秒，就只跑 15 秒。"""
    if "timeout_ms" not in params:
        return RUN_DEFAULT_S
    return max(1, min(int(params["timeout_ms"]) // 1000, RUN_MAX_S))


def content_of(command, params):
    """批文哈希的原文。和后台 link_rules.content_of 各写一份，这里不信后台给的哈希，自己按内容重算。"""
    if command == "system.run" and {"command"} <= set(params) <= {"command", "timeout_ms"}:
        limit = run_seconds(params)
        return "[env=host%s] %s" % ("" if limit == RUN_DEFAULT_S else " timeout=%d" % limit, params["command"])
    return "[env=host] %s " % command + json.dumps(params, ensure_ascii=False, sort_keys=True)


def digest(text):
    return hashlib.sha256(text.encode()).hexdigest()


# ------------------------------------------------------------------ 和后台说话
def check_server(url):
    """口令会随请求发出去：不是本机就必须是 https。"""
    u = urllib.parse.urlsplit(url)
    if u.scheme == "https" or (u.scheme == "http" and u.hostname in ("127.0.0.1", "::1", "localhost")):
        return url.rstrip("/")
    raise SystemExit("后台地址必须是 https，或者本机的 http")


class NoRedirect(urllib.request.HTTPRedirectHandler):
    """不跟着跳转走：口令只给配对时说好的那个地址。"""

    def redirect_request(self, *_args):
        return None


class Server:
    def __init__(self, url, token=None):
        self.url, self.token = check_server(url), token
        self.opener = urllib.request.build_opener(urllib.request.ProxyHandler({}), NoRedirect)

    def post(self, path, message, timeout=15):
        body = json.dumps(message).encode()
        if len(body) > MAX_MESSAGE_BYTES:
            raise ValueError("单条消息超过 256 KB")
        headers = {"Content-Type": "application/json"}
        if self.token:
            headers["Authorization"] = "Connector " + self.token
        try:
            with self.opener.open(urllib.request.Request(self.url + path, body, headers), timeout=timeout) as r:
                data = json.loads(r.read(8 * 1024 * 1024))
        except urllib.error.HTTPError as exc:
            if exc.code == 401 and self.token:
                raise Unpaired from None
            try:
                why = json.loads(exc.read(4096)).get("error")
            except ValueError:
                why = None
            raise Offline(why or "HTTP %d" % exc.code) from None
        except (OSError, ValueError) as exc:
            raise Offline(str(exc)) from None
        if data.get("event") == "link.unpaired":
            raise Unpaired
        return data


# ------------------------------------------------------------------ 执行器
class Running:
    """一条正在跑的命令。标准输入一直开着；关掉它，执行器就把整组进程停掉。"""

    def __init__(self, runner, request):
        self.proc = subprocess.Popen(runner, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                                     start_new_session=True)
        try:
            self.proc.stdin.write(json.dumps(request).encode() + b"\n")
            self.proc.stdin.flush()
        except BrokenPipeError:   # 执行器没起来，原因在它的标准错误里
            log.warning("执行器没有接到命令")

    def stop(self):
        try:
            self.proc.stdin.close()
        except (BrokenPipeError, ValueError):
            log.debug("执行器已经结束")

    def wait(self, timeout_s):
        timer = threading.Timer(timeout_s, self.stop)
        timer.start()
        try:
            out = self.proc.stdout.read(4 * MAX_MESSAGE_BYTES)
            err = self.proc.stderr.read(4096)
            self.proc.wait()
        finally:
            timer.cancel()
            self.stop()
        try:
            return json.loads(out)
        except ValueError:
            return {"ok": False, "error": ("执行器没有给出结果。" + err.decode(errors="replace").strip())[:500]}


def account_name(health):
    try:
        return pwd.getpwuid(health["uid"]).pw_name
    except KeyError:
        return health["account"]


def runner_problem(runner):
    """执行器现在能不能用，不能就说原因。真跑一次 device.health，顺带确认不是用主人的账号在跑。"""
    try:
        got = Running(runner, {"command": "device.health"}).wait(20)
    except OSError as exc:
        return "起不来执行器：%s" % exc
    if not got.get("ok"):
        return "低权限账号还没装好：在 Mac 的终端里运行 sudo bash connector/root/install.sh"
    if got["payload"]["uid"] in (0, os.getuid()):
        return "执行器用的不是单独的低权限账号，为安全起见不跑命令"
    return ""


# ------------------------------------------------------------------ 常驻
class Connector:
    def __init__(self, server, node_id, runner=None, problem=None):
        self.server, self.node_id, self.runner = server, node_id, runner or RUNNER
        self.problem = problem or runner_problem
        self.lock, self.running = threading.Lock(), {}   # 编号 → Running，刚领到还没起的是 None

    def register(self):
        with self.lock:
            running = list(self.running)   # 刚领到还没起的也算，免得被当成断线留下的
        self.server.post("/link/register", {"type": "req", "id": uuid.uuid4().hex, "method": "link.register", "params": {
            "node_id": self.node_id, "display_name": socket.gethostname(), "platform": sys.platform, "version": VERSION,
            "device_family": "computer", "commands_v2": COMMANDS, "running": running, "problem": self.problem(self.runner)}})
        log.info("已登记，还在跑 %d 条", len(running))

    def serve_once(self):
        """登记一次，然后一直领命令，直到断线或被撤销。"""
        self.register()
        while True:
            with self.lock:
                free = MAX_CONCURRENT - len(self.running)
            for message in self.server.post("/link/poll", {"free": free}, timeout=40).get("messages", []):
                if message.get("method") == "link.invoke":
                    with self.lock:
                        self.running[message["id"]] = None
                    threading.Thread(target=self.handle, args=(message,), daemon=True).start()

    def handle(self, message):
        invoke_id, command, params = message["id"], message["command"], message["params"]
        try:
            sha = digest(content_of(command, params))
            if command not in COMMANDS or sha != message.get("approved_sha256"):
                log.warning("%s 的内容和批准的对不上，不跑", invoke_id)
            # 对不上的也报给后台：由它拒绝并记进审计
            go = self.server.post("/link/start", {"id": invoke_id, "sha256": sha if command in COMMANDS else ""})
            if not go.get("ok"):
                log.info("%s 没有执行：%s", invoke_id, go.get("error"))
                return
            self.report(invoke_id, self.execute(invoke_id, message))
        except Unpaired:
            log.warning("配对已撤销，%s 不再继续", invoke_id)
        except Offline as exc:   # 核对没过得去就不跑；结果送不出去就由后台记成结果不明
            log.warning("%s 和后台断了：%s", invoke_id, exc)
        except Exception:
            log.exception("%s 出错", invoke_id)
        finally:
            with self.lock:
                self.running.pop(invoke_id, None)

    def execute(self, invoke_id, message):
        params = message["params"]
        if message["command"] == "system.run":
            timeout_ms = run_seconds(params) * 1000
            params = {**params, "timeout_ms": timeout_ms}
        else:
            timeout_ms = min(int(message.get("timeout_ms") or DEFAULT_TIMEOUT_MS), MAX_TIMEOUT_MS)
        log.info("%s 开始 %s", invoke_id, message["command"])
        run = Running(self.runner, {"command": message["command"], "params": params, "timeout_ms": timeout_ms})
        with self.lock:
            self.running[invoke_id] = run
        result = run.wait(timeout_ms / 1000 + KILL_GRACE_S)
        if message["command"] == "device.health" and result.get("ok"):   # 执行器按家目录猜的名字不准，按编号查
            result["payload"]["account"] = account_name(result["payload"])
        return result

    def report(self, invoke_id, result):
        message = {"method": "link.result", "id": invoke_id, "ok": bool(result.get("ok"))}
        message["payload" if message["ok"] else "error"] = result.get("payload" if message["ok"] else "error")
        for attempt in range(RESULT_TRIES):
            try:
                self.server.post("/link/result", message)
                return
            except ValueError:
                message = {"method": "link.result", "id": invoke_id, "ok": False, "error": "已经跑完，但结果太大，送不回来"}
            except Offline:
                if attempt == RESULT_TRIES - 1:
                    raise
                time.sleep(1)

    def stop_all(self):
        with self.lock:
            runs = [r for r in self.running.values() if r]
        for r in runs:
            r.stop()


def only_one():
    """同一台只许一个在领命令：两个一起跑，会把对方正在跑的当成断线留下的。已经有一个就排着，等它退出再接手。"""
    lock = open(CONFIG.parent / "run.lock", "w")
    try:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except BlockingIOError:
        log.info("已经有一个连接器在跑，等它退出再接手")
        fcntl.flock(lock, fcntl.LOCK_EX)
    return lock


def run():
    if not CONFIG.exists():   # 正常退出：开机自动上线时不会反复重来，配对后由 pair 叫起来
        log.warning("还没有配对：先在设置页生成配对码，再运行 pair")
        return 0
    held = only_one()
    try:
        return stay_online(load())
    finally:
        held.close()


def stay_online(saved):
    connector, tries = Connector(Server(saved["server"], saved["token"]), saved["node_id"]), 0
    while True:
        started = time.monotonic()
        try:
            connector.serve_once()
        except Unpaired:
            connector.stop_all()
            CONFIG.unlink()
            log.warning("配对已撤销：口令已删，正在跑的已叫停。要再用，重新配对。")
            return 0
        except Offline as exc:
            tries = 0 if time.monotonic() - started > 60 else tries + 1
            wait = RETRY_S[min(tries, len(RETRY_S) - 1)]
            log.warning("断线：%s；%d 秒后重连。正在跑的命令继续跑，不会重跑", exc, wait)
            time.sleep(wait)


# ------------------------------------------------------------------ 命令行
def load():
    if not CONFIG.exists():
        raise SystemExit("还没有配对：先在设置页生成配对码，再运行 pair")
    return json.loads(CONFIG.read_text())


def pair(url):
    if CONFIG.exists():
        raise SystemExit("已经配对过。先在设置页撤销")
    server, node_id = Server(url), "mac-" + uuid.uuid4().hex[:12]
    print("把设置页上的配对码贴在这里，回车：", end="", flush=True)
    code = sys.stdin.readline().strip()
    try:
        got = server.post("/link/pair", {"code": code, "node_id": node_id,
                                         "display_name": "%s（macOS %s）" % (socket.gethostname(), platform.mac_ver()[0])})
    except Offline as exc:
        raise SystemExit("没有配对成：%s" % exc)
    CONFIG.parent.mkdir(mode=0o700, exist_ok=True)
    fd = os.open(CONFIG, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    with os.fdopen(fd, "w") as f:
        json.dump({"server": server.url, "node_id": node_id, "token": got["token"]}, f)
    if AGENT.exists():
        launchctl("kickstart", "gui/%d/%s" % (os.getuid(), LABEL))
        print("配对好了，正在自动上线。")
    else:
        print("配对好了。运行 run 就会上线；想登录后自动上线，运行 autostart on。")


def launchctl(*args):
    return subprocess.run(["/bin/launchctl", *args], capture_output=True, text=True, timeout=30)


def agent_plist():
    out = str(CONFIG.parent / "connector.log")
    return {"Label": LABEL, "ProgramArguments": ["/usr/bin/python3", str(pathlib.Path(__file__).resolve()), "run"],
            "RunAtLoad": True, "KeepAlive": {"SuccessfulExit": False},   # 撤销配对后是正常退出，不再拉起来
            "StandardOutPath": out, "StandardErrorPath": out}


def autostart(on):
    launchctl("bootout", "gui/%d/%s" % (os.getuid(), LABEL))   # 没装过会报错，不要紧
    if not on:
        AGENT.unlink(missing_ok=True)
        print("已关掉：登录后不再自动上线。")
        return 0
    CONFIG.parent.mkdir(mode=0o700, exist_ok=True)
    AGENT.parent.mkdir(exist_ok=True)
    AGENT.write_bytes(plistlib.dumps(agent_plist()))
    for _ in range(10):   # 刚撤下的那个还没退干净时，会说正忙
        got = launchctl("bootstrap", "gui/%d" % os.getuid(), str(AGENT))
        if got.returncode == 0:
            print("好了：登录这台 Mac 后会自动上线，断了也会自己重来。现在手动开着的那个不用管，它退出后由这个接手。")
            return 0
        time.sleep(0.5)
    raise SystemExit("没有设成：%s" % got.stderr.strip())


def main():
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(message)s")
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="what", required=True)
    sub.add_parser("pair").add_argument("--server", default="http://127.0.0.1:2024")
    sub.add_parser("run")
    sub.add_parser("status")
    sub.add_parser("autostart").add_argument("switch", choices=("on", "off"))
    args = ap.parse_args()
    if args.what == "pair":
        return pair(args.server)
    if args.what == "run":
        return run()
    if args.what == "autostart":
        return autostart(args.switch == "on")
    print("配对：%s" % ("有" if CONFIG.exists() else "没有"))
    print("执行器：%s" % (runner_problem(RUNNER) or "装好了"))
    print("登录后自动上线：%s" % ("开着" if AGENT.exists() else "没开"))


if __name__ == "__main__":
    sys.exit(main())
