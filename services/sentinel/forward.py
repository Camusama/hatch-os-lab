"""把放行的请求转发给上游服务。要不要放行在 app.py 里定，这里只管怎么送。

逐跳时限由内到外递增，让最里面那层自己报超时：
  命令    sandbox t < sentinel t+5 < edge t+10 < 编排层 t+15
  审查    模型 10 < sentinel 等安全检查 12 < runtime 14 < sentinel 等审查 16 < peer 18 < edge 20 < 编排层 25
  投递    edge 等收方 10 < sentinel 12 < peer 18 < edge 20 < 编排层 25
"""
import json
import os
import socket
import time
import urllib.error
import urllib.request

import approval

HOSTSVC = "http://hostsvc:8003"
AUTHD = "http://authd:8001"
RUNTIME = "http://runtime-cell:8004"
EDGE = "http://edge:8006"

TRIES = 3
RETRY_PAUSE_S = 0.6
SAFETY_TIMEOUT_S, REVIEW_TIMEOUT_S = 12, 16
DELIVER_TIMEOUT_S = 12

# 带内容的走 POST，只看一眼的走 GET
SANDBOX_POSTS = {"sandbox_exec": "/exec", "sandbox_skill_save": "/skills",
                 "sandbox_skill_run": "/skills/run",
                 "sandbox_output": "/output", "sandbox_stop": "/stop"}
SANDBOX_GETS = {"sandbox_skills": "/skills", "sandbox_files": "/files",
                "sandbox_journal": "/journal", "sandbox_sessions": "/sessions",
                "sandbox_processes": "/processes"}


def call(url, obj, headers=None):
    """幂等的请求用这个：任何失败都重发，最多三次。
    Colima 的容器 DNS 在重建/高负载时会间歇性解析失败（Errno -2，重试即好）。"""
    for attempt in range(1, TRIES + 1):
        try:
            with urllib.request.urlopen(_json_request(url, obj, headers=headers), timeout=10) as r:
                return json.loads(r.read())
        except Exception:
            if attempt == TRIES:
                raise
            time.sleep(RETRY_PAUSE_S)


def call_once(url, obj, timeout, headers=None):
    """不在这里重发的请求：要么另有重试（发件箱），要么慢，重发三遍会让上游先超时。"""
    with urllib.request.urlopen(_json_request(url, obj, headers=headers), timeout=timeout) as r:
        return json.loads(r.read())


def call_host_action(action, payload):
    """不碰沙箱的几个动作；不认识的返回 None。"""
    if action == "infer":
        return call(f"{HOSTSVC}/infer", payload)
    if action == "safety":
        return call_once(f"{HOSTSVC}/safety", payload, SAFETY_TIMEOUT_S)
    if action == "verify_proof":
        # peer 收到别的 peer 的投递时，自己够不着 authd，
        # 只能请 sentinel 转问 authd 验明证明（连接钥匙在 authd 手里）
        return call(AUTHD + "/verify", {k: payload.get(k, "")
                                        for k in ("payload", "proof", "connection")})
    if action == "verify_ticket":
        return call(AUTHD + "/verify-ticket", payload)
    if action == "verify_generation":
        return call(AUTHD + "/verify-generation", payload)
    return None


def call_sandbox_action(action, sandbox, payload):
    """返回 (状态码, 对象)。sandbox 是目标沙箱的地址。"""
    if action in SANDBOX_POSTS:
        return call_sandbox(sandbox + SANDBOX_POSTS[action], payload)
    if action not in SANDBOX_GETS:
        return 400, {"error": "unknown action"}
    with urllib.request.urlopen(sandbox + SANDBOX_GETS[action], timeout=10) as r:
        return 200, json.loads(r.read())


def exec_timeout(payload):
    """命令自己的时限，口径与 sandbox 的 run_command 一致。"""
    return approval.command_timeout(payload)


def call_sandbox(url, payload):
    """转发会动手的 sandbox 请求（执行命令、跑技能、存技能），返回 (状态码, 对象)。"""
    return _send_once(_json_request(url, payload), exec_timeout(payload) + 5)


def _json_request(url, obj, method="POST", headers=None):
    return urllib.request.Request(
        url, data=None if obj is None else json.dumps(obj).encode(), method=method,
        headers={"Content-Type": "application/json", **(headers or {})})


def _send_once(req, timeout):
    """不幂等的请求用这个：命令超时重发会跑好几遍。
    所以只重试域名解析失败（请求还没发出去）。返回 (状态码, 对象)。"""
    for attempt in range(1, TRIES + 1):
        try:
            with urllib.request.urlopen(req, timeout=timeout) as r:
                return r.status, json.loads(r.read())
        except urllib.error.HTTPError as e:
            return e.code, json.loads(e.read() or b"{}")
        except urllib.error.URLError as e:
            if attempt == TRIES or not isinstance(e.reason, socket.gaierror):
                raise
            time.sleep(RETRY_PAUSE_S)
