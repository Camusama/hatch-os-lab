#!/usr/bin/env python3
"""Sentinel 的教学版实现（仅用 Python 标准库）。

职责对照原图 Sentinel：
- 是 Peer cell 唯一的出口：peer 的每个请求都先到这里解码、审查
- 每个 conversation 一份 scope（policy.json），越权动作直接拒绝
- 审批卡与内容哈希绑定：peer 想对外发消息，必须先经 runtime 审查，
  审查通过的内容哈希被登记在这里；发送时哈希对不上（哪怕改一个字）就拒绝；
  哈希只能用一次（exactly once）。批文存 PG 的 approvals 表，核销是一条
  原子 UPDATE；PG 不可用就 502（fail-closed），不回落到本地文件
- caller 维度的审批等级（approval_levels 的 caller:<name> / default 行）：
  /propose 与 /call 先过等级再过规则；thread 维度的闸在编排层，两层并存
- 调用方身份只看口令（X-Caller-Token，每个调用方各持一把）：请求体里自报的 caller 一律忽略
- 全量审计：每个请求都记一行到 /state/audit.log
"""
import hashlib
import hmac
import ipaddress
import json
import os
import re
import threading
import socket
import time
import urllib.error
import urllib.parse
import urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import approval   # 与编排层 agent/policy/approval.py 逐字相同的一份

HOSTSVC = "http://hostsvc:8003"
AUTHD = "http://authd:8001"
RUNTIME = "http://runtime-cell:8004"
SANDBOX = "http://sandbox:8009"
FORK_ENV = re.compile(r"^fork-([0-9a-f]{8})$")
EDGE = "http://edge:8006"
EDGE_DELIVER_TOKEN = os.environ.get("EDGE_DELIVER_TOKEN", "")   # 投递时出示给 edge
# 口令 → 调用方。edge 只在验过主 agent 口令之后才转发，所以它那把等于 main-agent
CALLER_TOKENS = {name: os.environ.get(var, "") for name, var in (
    ("main-agent", "SENTINEL_TOKEN_EDGE"), ("runtime", "SENTINEL_TOKEN_RUNTIME"),
    ("bob", "SENTINEL_TOKEN_BOB"), ("alice", "SENTINEL_TOKEN_ALICE"))}
HOME_API = "http://fileserver:8499"
HOME_API_TOKEN = os.environ.get("HOME_API_TOKEN", "")
STATE_DIR = "/state"
os.makedirs(STATE_DIR, exist_ok=True)
APPROVALS_PATH = os.path.join(STATE_DIR, "approvals.json")
AUDIT_PATH = os.path.join(STATE_DIR, "audit.log")

with open(os.path.join(os.path.dirname(__file__), "policy.json")) as f:
    POLICY_FILE = json.load(f)

# 策略执法数据源（2026-12-25 接真）：优先托管 PG 的 grants/connections
# 表——云形态下系统状态住在数据库服务里，执法读库不读文件。每 5 秒
# 刷新，失败沿用上一份；每次成功把快照原子写进 /state/policy-cache.json，
# 重启时 PG 不可达先用快照，快照也没有才回落 policy.json 引导文件。
# 审批等级（approval_levels）与 grants 同一次刷新、同一份快照。
# connections 里 status != active 的 peer 一律清空权限（隔离即时生效）。
PG_DSN = os.environ.get("SENTINEL_PG_DSN", "")
POLICY_CACHE = os.path.join(STATE_DIR, "policy-cache.json")
PROVIDER = {"policy": POLICY_FILE, "source": "file-bootstrap",
            "levels": {}, "levels_source": "builtin-default", "levels_at": None}
LEVELS_MAX_AGE_S = 30   # 等级每 5 秒从库里刷新一次；超过这么久没刷新成功就算「查不到」

CHECKPOINT_TIMEOUT = 120   # 秒；上游 edge 130、编排层 140，由内到外递增

def pg():
    """每次决策开一条短连接：超时要小于上游 edge/peer 的 10 秒，
    否则 PG 挂掉时上游先超时，看不到这里明确的 502。"""
    if not PG_DSN:
        raise RuntimeError("SENTINEL_PG_DSN not configured")
    import psycopg
    return psycopg.connect(PG_DSN, connect_timeout=3,
                           options="-c statement_timeout=4000")


def _policy_from_pg():
    pol = {}
    with pg() as c:
        for caller, action, target in c.execute(
                "select caller, action, target from grants"):
            slot = pol.setdefault(
                caller, {"allowed_actions": [], "may_message": []})
            if action == "allowed_action":
                slot["allowed_actions"].append(target)
            elif action == "may_message":
                slot["may_message"].append(target)
        dead = {peer for _a, peer, status in c.execute(
            "select alias, peer, status from connections")
            if status != "active"}
        levels = {subject: level for subject, level in c.execute(
            "select subject, level from approval_levels "
            "where subject = 'default' or left(subject, 7) = 'caller:'")}
    for peer in dead:
        pol[peer] = {"allowed_actions": [], "may_message": []}
    return pol, levels


def _refresh_policy():
    try:
        pol, levels = _policy_from_pg()
    except Exception as e:
        print(f"[policy] PG refresh failed, keeping last: {e}", flush=True)
        return
    if PROVIDER["levels_source"] != "pg" or PROVIDER["levels"] != levels:
        print(f"[policy] source=pg levels_source=pg levels={json.dumps(levels)}",
              flush=True)
    PROVIDER.update(policy=pol, source="pg", levels=levels, levels_source="pg",
                    levels_at=time.monotonic())
    try:
        tmp = POLICY_CACHE + ".tmp"
        with open(tmp, "w") as f:
            json.dump({"policy": pol, "levels": levels}, f)
        os.replace(tmp, POLICY_CACHE)
    except Exception:
        pass


def current_policy():
    return PROVIDER["policy"]


def caller_level(caller):
    """caller 的生效等级：caller:<name> 行 → default 行 → 内置默认。
    库里太久读不到就返回 None（查不到），由 approval.decide 按拒绝处理。"""
    at = PROVIDER["levels_at"]
    if at is None or time.monotonic() - at > LEVELS_MAX_AGE_S:
        return None
    levels = PROVIDER["levels"]
    return approval.normalize(
        levels.get(f"caller:{caller}", levels.get("default", approval.DEFAULT_LEVEL)))


def caller_of(token):
    """口令 → 调用方；对不上返回 None。没配的口令不参与匹配。"""
    given = (token or "").encode()
    return next((name for name, t in CALLER_TOKENS.items()
                 if t and hmac.compare_digest(given, t.encode())), None)


def sandbox_base(action, env):
    """env -> 目标沙箱的地址；不许去的返回 None。每次现查 forks 表，
    drop 之后的下一个请求就进不去。库连不上会抛出，由调用方 fail-closed。"""
    if env == "main":
        return SANDBOX
    m = FORK_ENV.match(env) if isinstance(env, str) else None
    # 检查点只属于主沙箱，fork 不挂检查点卷
    if not m or "_checkpoint_" in action:
        return None
    with pg() as c:
        row = c.execute("select 1 from forks where id = %s and status = 'running'",
                        (env,)).fetchone()
    return f"http://sandbox-{m[1]}:8009" if row else None


def command_approved(digest):
    # 现查不走快照：编排层刚写进去的批准，下一毫秒就要认得
    with pg() as c:
        return c.execute("select 1 from approved_commands where cmd_sha256 = %s",
                         (digest,)).fetchone() is not None


def _policy_loop():
    while True:
        time.sleep(5)
        _refresh_policy()
        _import_legacy_approvals()


def audit(event):
    with open(AUDIT_PATH, "a") as f:
        f.write(json.dumps({"ts": time.time(), **event}, ensure_ascii=False) + "\n")


_sandbox_zone = None


def _load_sandbox_zone():
    """沙箱区网段：本机直连网段里包含出口门（或主沙箱）的那一个。
    沙箱会休眠，出口门常驻，所以先问出口门。"""
    nets = []
    with open("/proc/net/route") as f:
        for line in f.readlines()[1:]:
            col = line.split()
            dest, mask = (socket.inet_ntoa(bytes.fromhex(x)[::-1])
                          for x in (col[1], col[7]))
            if mask != "0.0.0.0":
                nets.append(ipaddress.ip_network(f"{dest}/{mask}"))
    for name in ("egress-gate", "sandbox"):
        try:
            ip = ipaddress.ip_address(socket.gethostbyname(name))
        except OSError:
            continue
        for net in nets:
            if ip in net:
                return net
    return None


def from_sandbox(handler):
    """sandbox 里跑的是 agent 写的任意代码，它没有资格对 sentinel 说话：
    sentinel 只主动调用它，永不接受它发起的请求（它伪造 caller 字段
    就能冒充别的 cell，这是本实验里最真实的一条攻击面）。
    教学版做法：按来源网段排除，主沙箱与所有 fork 一视同仁；
    原图靠内核盖章的调用方身份。网段还没认出来时一律当沙箱拒绝。"""
    global _sandbox_zone
    if _sandbox_zone is None:
        _sandbox_zone = _load_sandbox_zone()
        if _sandbox_zone is None:
            print("[sandbox-zone] unknown, refusing (fail-closed)", flush=True)
            return True
    return ipaddress.ip_address(handler.client_address[0]) in _sandbox_zone


def register_approval(digest, payload, decision, to, caller, decided_by):
    """登记一次决定。重新批准同一内容 = 一张新批文（used 归零）；
    拒绝只改 decision，会让还没用掉的旧批文失效。"""
    with pg() as c:
        c.execute(
            "insert into approvals (hash, payload, decision, caller, to_target, decided_by) "
            "values (%s, %s, %s, %s, %s, %s) "
            "on conflict (hash) do update set decision = excluded.decision, "
            "caller = excluded.caller, to_target = excluded.to_target, "
            "decided_by = excluded.decided_by, created_at = now(), "
            "used = case when excluded.decision = 'approve' then false "
            "else approvals.used end, "
            "used_at = case when excluded.decision = 'approve' then null "
            "else approvals.used_at end",
            (digest, payload, decision, caller, to, decided_by))


def spend_approval(digest, caller, to):
    """核销批文，返回 "ok" / "none" / "binding"。判定与置位是同一条
    UPDATE，并发的两次发送由行锁排队，只有一个能看到 used=false。
    函数返回时事务已提交；提交前出任何错都会抛出，调用方不得投递。"""
    with pg() as c:
        row = c.execute(
            "update approvals set used = true, used_at = now() "
            "where hash = %s and used = false and decision = 'approve' "
            "and (caller is null or caller = %s) and to_target = %s "
            "returning hash", (digest, caller, to)).fetchone()
        if row:
            result = "ok"
        else:
            live = c.execute(
                "select 1 from approvals where hash = %s and used = false "
                "and decision = 'approve'", (digest,)).fetchone()
            result = "binding" if live else "none"
    return result


LEGACY = {"done": False}


def _import_legacy_approvals():
    """一次性迁移：把旧 approvals.json 里没用过的批文导入 PG，文件原样留着。
    on conflict do nothing 是关键：文件里永远写着 used=false，若重启时覆盖
    PG 的行，已核销的批文就会复活。PG 不可达时留到下个刷新周期再试。"""
    if LEGACY["done"]:
        return
    if not os.path.exists(APPROVALS_PATH):
        LEGACY["done"] = True
        return
    try:
        with open(APPROVALS_PATH) as f:
            pending = [(h, r) for h, r in json.load(f).items() if not r.get("used")]
    except (ValueError, OSError, AttributeError) as e:
        print(f"[approvals] legacy file unreadable, skipped: {e}", flush=True)
        LEGACY["done"] = True
        return
    imported = []
    try:
        with pg() as c:
            for h, r in pending:
                if c.execute(
                        "insert into approvals (hash, payload, decision, caller, "
                        "to_target, decided_by) "
                        "values (%s, %s, 'approve', %s, %s, 'legacy-import') "
                        "on conflict (hash) do nothing returning hash",
                        (h, r.get("payload", ""), r.get("caller"),
                         r.get("to", "user"))).fetchone():
                    imported.append(h)
    except Exception as e:
        print(f"[approvals] legacy import failed, will retry: {e}", flush=True)
        return
    LEGACY["done"] = True
    for h in imported:
        print(f"[approvals] imported legacy approval {h}", flush=True)
    print(f"[approvals] legacy import done: unused_in_file={len(pending)} "
          f"imported={len(imported)}", flush=True)


def start_provider():
    if not PG_DSN:
        return
    _refresh_policy()
    if PROVIDER["source"] != "pg" and os.path.exists(POLICY_CACHE):
        try:
            with open(POLICY_CACHE) as f:
                snap = json.load(f)
            if isinstance(snap.get("levels"), dict):
                PROVIDER.update(policy=snap["policy"], source="cache",
                                levels=snap["levels"], levels_source="cache")
            else:   # 分级之前写下的旧快照：整个文件就是 policy
                PROVIDER.update(policy=snap, source="cache")
        except Exception:
            pass
    _import_legacy_approvals()
    threading.Thread(target=_policy_loop, daemon=True).start()


def call(url, obj, headers=None):
    # Colima 的容器 DNS 在重建/高负载时会间歇性解析失败（Errno -2，
    # 重试即好）；对幂等调用做有界重试，是这类环境下的常规硬化。
    last = None
    for attempt in range(3):
        try:
            req = urllib.request.Request(
                url, data=json.dumps(obj).encode(),
                headers={"Content-Type": "application/json", **(headers or {})})
            with urllib.request.urlopen(req, timeout=10) as r:
                return json.loads(r.read())
        except Exception as e:
            last = e
            if attempt < 2:
                time.sleep(0.6)
    raise last


def exec_timeout(payload):
    """命令自己的时限，口径与 sandbox 的 run_command 一致：默认 15，夹在 1–60 秒。"""
    try:
        return max(1, min(int(payload.get("timeout", 15)), 60))
    except (TypeError, ValueError):
        return 15


def call_sandbox(url, payload):
    """转发会动手的 sandbox 请求（执行命令、跑技能、存技能），返回 (状态码, 对象)。
    不走 call()：命令不幂等，call() 10 秒超时后会重发，同一条命令就被跑好几遍。
    这里只重试域名解析失败（请求还没发出去）；等的时间比命令时限多 5 秒，
    让 sandbox 自己报超时。逐跳时限：sandbox t < sentinel t+5 < edge t+10 < 编排层 t+15。"""
    req = urllib.request.Request(
        url, data=json.dumps(payload).encode(),
        headers={"Content-Type": "application/json"})
    for attempt in range(3):
        try:
            with urllib.request.urlopen(req, timeout=exec_timeout(payload) + 5) as r:
                return r.status, json.loads(r.read())
        except urllib.error.HTTPError as e:
            return e.code, json.loads(e.read() or b"{}")
        except urllib.error.URLError as e:
            if attempt == 2 or not isinstance(e.reason, socket.gaierror):
                raise
            time.sleep(0.6)


def call_checkpoint(action, payload):
    """<target>_checkpoint_<verb> 转发到对应服务，返回 (状态码, 对象)。
    不走 call()：打包可能超过它的 10 秒，而它超时会重试，重试 create
    就多出一份检查点。这里只重试域名解析失败（请求还没发出去）。"""
    target, _, verb = action.split("_", 2)
    base, headers = {
        "sandbox": (SANDBOX, {}),
        "home": (HOME_API, {"X-Home-Token": HOME_API_TOKEN}),
    }[target]
    path, method, body = "/checkpoints", "GET", None
    if verb == "create":
        method, body = "POST", {"name": payload.get("name", "")}
    elif verb in ("restore", "delete"):
        path += "/" + urllib.parse.quote(str(payload.get("checkpoint_id", "")), safe="")
        if verb == "restore":
            path, method, body = path + "/restore", "POST", {}
        else:
            method = "DELETE"
    req = urllib.request.Request(
        base + path, method=method,
        data=None if body is None else json.dumps(body).encode(),
        headers={"Content-Type": "application/json", **headers})
    for attempt in range(3):
        try:
            with urllib.request.urlopen(req, timeout=CHECKPOINT_TIMEOUT) as r:
                return r.status, json.loads(r.read())
        except urllib.error.HTTPError as e:
            return e.code, json.loads(e.read() or b"{}")
        except urllib.error.URLError as e:
            if attempt == 2 or not isinstance(e.reason, socket.gaierror):
                raise
            time.sleep(0.6)


class H(BaseHTTPRequestHandler):
    def log_message(self, *a):
        pass

    def _json(self, code, obj):
        body = json.dumps(obj, ensure_ascii=False).encode()
        self.send_response(code)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def _body(self):
        n = int(self.headers.get("Content-Length", 0))
        return json.loads(self.rfile.read(n) or b"{}")

    def _pg_down(self, caller, action, e, tag=None):
        # fail-closed：查不了批文就当没有批文，绝不回落到文件
        print(f"[approvals] PG unavailable during {action}: {e}", flush=True)
        audit({"caller": caller, "action": action, **(tag or {}),
               "verdict": "DENY-pg-unavailable"})
        self._json(502, {"error": "approval store (PG) unavailable, refusing (fail-closed)",
                         "reason": "approval_store_unavailable"})

    def _sealed(self, caller, action, tag=None):
        audit({"caller": caller, "action": action, **(tag or {}), "level": "sealed",
               "verdict": "DENY-level-sealed"})
        self._json(403, {"error": f"caller {caller} is sealed, {action} refused",
                         "reason": "denied_level_sealed"})

    def _level_unknown(self, caller, action, tag=None):
        audit({"caller": caller, "action": action, **(tag or {}),
               "verdict": "DENY-level-unavailable"})
        self._json(502, {"error": "approval levels unavailable, refusing (fail-closed)",
                         "reason": "level_unavailable"})

    def do_GET(self):
        if from_sandbox(self):
            self._json(403, {"error": "sandbox may not call sentinel"})
        elif self.path == "/health":
            self._json(200, {"service": "sentinel", "ok": True})
        elif caller_of(self.headers.get("X-Caller-Token")) != "main-agent":
            self._json(403, {"error": "caller token required"})
        elif self.path == "/audit":
            lines = []
            if os.path.exists(AUDIT_PATH):
                with open(AUDIT_PATH) as f:
                    lines = [json.loads(x) for x in f if x.strip()]
            self._json(200, {"audit": lines})
        elif self.path == "/status":
            # 给「架构状态」弹窗：命令实际转发到哪里
            u = urllib.parse.urlsplit(SANDBOX)
            self._json(200, {"sandbox": {"host": u.hostname, "port": u.port}})
        elif self.path == "/policy":
            # 给设置页「权限」看的只读视图：每个 caller 的 scope 原样公布
            self._json(200, {"policy": current_policy(), "source": PROVIDER["source"],
                             "levels": PROVIDER["levels"],
                             "levels_source": PROVIDER["levels_source"]})
        else:
            self._json(404, {"error": "not found"})

    def do_POST(self):
        if from_sandbox(self):
            audit({"caller": "sandbox", "action": "call-sentinel",
                   "verdict": "DENY-sandbox-initiated"})
            self._json(403, {"error": "sandbox may not call sentinel"})
            return
        data = self._body()
        caller = caller_of(self.headers.get("X-Caller-Token"))
        if caller is None:   # 自报的名字只留进审计，不参与任何判断
            audit({"caller": "?", "action": self.path, "claimed": str(data.get("caller"))[:40],
                   "verdict": "DENY-caller-token"})
            self._json(403, {"error": "caller token required"})
            return

        if self.path == "/call":
            # 通用受控调用：查 scope -> 记审计 -> 转发给 host services
            action = data.get("action", "")
            env = data.get("env", "main")
            # 只有 sandbox_* 有环境之分；tag 让这些动作的每条审计都带 env
            tag = {"env": env} if action.startswith("sandbox_") else {}
            level = caller_level(caller)
            if level == "sealed":
                self._sealed(caller, action, tag)
                return
            scope = current_policy().get(caller, {"allowed_actions": []})
            if action not in scope["allowed_actions"]:
                audit({"caller": caller, "action": action, **tag, "verdict": "DENY-scope"})
                self._json(403, {"error": f"scope violation: {caller} may not do {action}"})
                return
            if tag:
                try:
                    sandbox = sandbox_base(action, env)
                except Exception as e:
                    self._pg_down(caller, action, e, tag)
                    return
                if sandbox is None:
                    audit({"caller": caller, "action": action, **tag, "verdict": "DENY-env"})
                    self._json(403, {"error": f"sandbox env {env} is not available for "
                                              f"{action} (unknown, dropped or unsupported)",
                                     "reason": "denied_env"})
                    return
            effect = approval.SENTINEL_EFFECTS.get(action, "external")
            digest, approved = None, False
            if approval.decide(level, effect)[0] == "ask":
                digest = approval.digest(
                    approval.action_content(action, data.get("payload", {}), env))
                try:
                    approved = command_approved(digest)
                except Exception as e:
                    self._pg_down(caller, action, e, tag)
                    return
            verdict, reason = approval.decide(level, effect, approved)
            if reason == "level_unavailable":
                self._level_unknown(caller, action, tag)
                return
            if verdict != "allow":   # sentinel 自己弹不了卡：该问而没批过的，就是拒绝
                audit({"caller": caller, "action": action, **tag, "level": level,
                       "hash": digest, "verdict": "DENY-level-ask-unapproved"})
                self._json(403, {"error": f"caller {caller} is at level ask and "
                                          f"this {action} was never approved",
                                 "reason": "level_ask_unapproved", "hash": digest})
                return
            audit({"caller": caller, "action": action, **tag, "level": level,
                   "verdict": "ALLOW"})
            try:
                if action == "infer":
                    self._json(200, call(HOSTSVC + "/infer", data.get("payload", {})))
                elif action == "safety":
                    self._json(200, call(HOSTSVC + "/safety", data.get("payload", {})))
                elif action == "verify_proof":
                    # peer 收到别的 peer 的投递时，自己够不着 authd，
                    # 只能请 sentinel 转问 authd 验明证明（连接钥匙在 authd 手里）
                    p = data.get("payload", {})
                    self._json(200, call(AUTHD + "/verify",
                                         {"payload": p.get("payload", ""),
                                          "proof": p.get("proof", ""),
                                          "connection": p.get("connection", "")}))
                elif action == "verify_ticket":
                    p = data.get("payload", {})
                    self._json(200, call(AUTHD + "/verify-ticket", p))
                elif "_checkpoint_" in action:
                    self._json(*call_checkpoint(action, data.get("payload", {})))
                elif action.startswith("sandbox_"):
                    # 主 agent 的手伸进 sandbox：每次执行都过这道审计与 scope
                    p = data.get("payload", {})
                    routes = {
                        "sandbox_exec": ("/exec", True),
                        "sandbox_skills": ("/skills", False),
                        "sandbox_skill_save": ("/skills", True),
                        "sandbox_skill_run": ("/skills/run", True),
                        "sandbox_files": ("/files", False),
                        "sandbox_journal": ("/journal", False),
                        "sandbox_sessions": ("/sessions", False),
                        "sandbox_processes": ("/processes", False),
                    }
                    path, is_post = routes[action]
                    if is_post:
                        self._json(*call_sandbox(sandbox + path, p))
                    else:
                        import urllib.request as u
                        with u.urlopen(sandbox + path, timeout=10) as r:
                            self._json(200, json.loads(r.read()))
                else:
                    self._json(400, {"error": "unknown action"})
            except Exception as e:
                self._json(502, {"error": f"host service unreachable: {e}"})
            return

        if self.path == "/propose":
            # peer 提议对外发一条消息：先送 runtime 审查（reviewer 在那边）
            payload = data.get("payload", "")
            digest = hashlib.sha256(payload.encode()).hexdigest()
            level = caller_level(caller)
            if level == "sealed":
                self._sealed(caller, "propose")
                return
            if level is None:
                self._level_unknown(caller, "propose")
                return
            if level == "ask":
                # 不问内容敏不敏感，一律等人审；批准走同一条 /human-decision
                audit({"caller": caller, "action": "propose", "hash": digest,
                       "level": level, "verdict": "held"})
                self._json(200, {"decision": "held", "hash": digest,
                                 "reason": f"level_ask：{caller} 的审批等级为 ask，"
                                           "任何消息都需主人审批"})
                return
            try:
                review = call(RUNTIME + "/review", {"payload": payload, "hash": digest})
            except Exception as e:
                self._json(502, {"error": f"runtime unreachable: {e}"})
                return
            if review.get("decision") == "approved":
                try:
                    register_approval(digest, payload, "approve",
                                      data.get("to", "user"), caller, "reviewer")
                except Exception as e:
                    self._pg_down(caller, "propose", e)
                    return
            audit({"caller": caller, "action": "propose", "hash": digest,
                   "level": level, "verdict": review.get("decision")})
            self._json(200, {"decision": review.get("decision"), "hash": digest,
                             "reason": review.get("reason", "")})
            return

        if self.path == "/human-decision":
            # 主 agent 通道：用户本人在主聊天里对被扣下提议的决定（审批卡的后端）。
            # 只认 edge 那把口令；peer 手里没有，自报名字也没用。
            if caller != "main-agent":
                audit({"caller": caller, "action": "human-decision", "verdict": "DENY-caller"})
                self._json(403, {"error": "human decision only via main-agent channel"})
                return
            payload = data.get("payload", "")
            digest = data.get("hash", "")
            if hashlib.sha256(payload.encode()).hexdigest() != digest:
                audit({"caller": caller, "action": "human-decision", "verdict": "DENY-hash-mismatch"})
                self._json(403, {"error": "hash does not match payload"})
                return
            approve = data.get("decision") == "approve"
            try:
                register_approval(digest, payload, "approve" if approve else "reject",
                                  data.get("to", "user"), None, "human:main-agent")
            except Exception as e:
                self._pg_down(caller, "human-decision", e)
                return
            if approve:
                audit({"caller": caller, "action": "human-decision", "hash": digest,
                       "verdict": "human-approved"})
                self._json(200, {"registered": True, "hash": digest})
            else:
                audit({"caller": caller, "action": "human-decision", "hash": digest,
                       "verdict": "human-rejected"})
                self._json(200, {"registered": False, "hash": digest})
            return

        if self.path == "/send":
            # peer 拿着审批哈希来发送：哈希必须已登记、未用过，且与内容一致
            payload = data.get("payload", "")
            digest = hashlib.sha256(payload.encode()).hexdigest()
            level = caller_level(caller)
            if level == "sealed":
                self._sealed(caller, "send")
                return
            if level is None:
                self._level_unknown(caller, "send")
                return
            if data.get("approval_hash") != digest:
                audit({"caller": caller, "action": "send", "verdict": "DENY-hash-mismatch"})
                self._json(403, {"error": "approval hash does not match payload (content changed after approval)"})
                return
            to = data.get("to", "user")
            scope = current_policy().get(caller, {})
            if to != "user" and to not in scope.get("may_message", []):
                audit({"caller": caller, "action": "send", "verdict": "DENY-scope-target"})
                self._json(403, {"error": f"scope violation: {caller} may not message {to}"})
                return
            # 先核销后投递：投递失败也不退批文（至多一次），要重发就重新批
            try:
                spent = spend_approval(digest, caller, to)
            except Exception as e:
                self._pg_down(caller, "send", e)
                return
            if spent == "binding":
                audit({"caller": caller, "action": "send", "verdict": "DENY-approval-binding"})
                self._json(403, {"error": "approval was issued to a different caller or target"})
                return
            if spent != "ok":
                audit({"caller": caller, "action": "send", "verdict": "DENY-no-or-spent-approval"})
                self._json(403, {"error": "no unused approval for this content"})
                return
            audit({"caller": caller, "action": "send", "verdict": "ALLOW"})
            try:
                receipt = call(EDGE + "/deliver",
                               {"payload": payload, "from": caller, "to": to},
                               {"X-Deliver-Token": EDGE_DELIVER_TOKEN})
            except Exception as e:
                self._json(502, {"error": f"edge unreachable: {e}"})
                return
            self._json(200, {"delivered": True, "receipt": receipt})
            return

        self._json(404, {"error": "not found"})


if __name__ == "__main__":
    missing = [n for n, t in {**CALLER_TOKENS, "edge-deliver": EDGE_DELIVER_TOKEN}.items() if not t]
    if missing:
        raise SystemExit(f"缺口令，拒绝启动：{missing}")
    start_provider()
    print("sentinel up", flush=True)
    ThreadingHTTPServer(("0.0.0.0", 8002), H).serve_forever()
