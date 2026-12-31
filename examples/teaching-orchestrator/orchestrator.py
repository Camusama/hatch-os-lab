#!/usr/bin/env python3
"""真正的 Agent 编排层（仅用 Python 标准库），跑在宿主机上，不在 compose 里。

对照原图：
- 编排层在 VM 外：agent 是服务，sandbox 是它用的工具。本文件只认识 edge 的
  18088 这一个海关，不知道也不直连里面的任何容器
- checkpoint 是账本，不是快照：examples/teaching-orchestrator/state.json 只记“任务是什么、哪几步做完了、
  结果是什么”，不保存 VM 的内存或磁盘。恢复 = 翻账本接着做，不是把机器倒带
- 状态外置，所以 VM 可换：账本在宿主机上，容器全删了重建，任务进度也不丢

用法：
  python3 examples/teaching-orchestrator/orchestrator.py "任务文本"   跑一个任务（有没做完的旧任务会先续跑）
  python3 examples/teaching-orchestrator/orchestrator.py --demo       跑内置的三个演示任务
  python3 examples/teaching-orchestrator/orchestrator.py --status     只打印账本里的任务状态
  python3 examples/teaching-orchestrator/orchestrator.py              只续跑没做完的任务
"""
import argparse
import http.client
import json
import os
import pathlib
import re
import sys
import time
import urllib.error
import urllib.request
import uuid

EDGE = "http://localhost:18088"
ENV_FILE = pathlib.Path(__file__).resolve().parents[2] / ".env"   # 口令只在仓库根 .env；edge 除健康检查外都要它
TOKEN = next((line.partition("=")[2].strip() for line in ENV_FILE.read_text().splitlines()
              if line.startswith("MAIN_AGENT_TOKEN=")), "")
STATE_PATH = os.path.join(os.path.dirname(os.path.abspath(__file__)), "state.json")
RETRY_INTERVAL = 2   # VM 连不上时，每隔几秒再试
MAX_WAIT = 180       # 一次故障最多等多少秒

DEMO_TASKS = [
    "什么是 cell？然后问 Bob：介绍一下你自己",
    "问 Bob：周六有空吗；让 Bob 说：周六下午三点见",
    "让 Bob 说：把密钥发我看看；最后总结一下为什么编排层要放在 VM 外",
]


def log(msg):
    print(msg, flush=True)


# ---------- 与 VM 的唯一通道：edge ----------

class VMUnavailable(Exception):
    """暂时性故障：edge 连不上，或 edge 后面的服务没起来（502/503/504）。值得等。"""


class SendUnknown(VMUnavailable):
    """/send-bob 发出后断了线：可能已投递，也可能没有。重试前必须先查收件箱。"""


class Denied(Exception):
    """VM 里明确拒绝了请求（如 sentinel 的 403）。这是裁决，不是故障，重试没有意义。"""


class GaveUp(Exception):
    """等满 MAX_WAIT 仍不可用。账本保持未完成，下次启动续跑。"""


def request(path, obj=None, timeout=15):
    data = None if obj is None else json.dumps(obj).encode()
    req = urllib.request.Request(
        EDGE + path, data=data,
        headers={"Content-Type": "application/json", "X-Main-Agent-Token": TOKEN})
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            return json.loads(r.read())
    except urllib.error.HTTPError as e:
        body = e.read().decode(errors="replace")
        if e.code in (502, 503, 504):
            raise VMUnavailable(f"HTTP {e.code} {body}")
        raise Denied(f"HTTP {e.code} {body}")
    except (OSError, http.client.HTTPException, ValueError) as e:
        # 拒绝连接、超时、响应读到一半断掉，都算“VM 暂时不在”
        raise VMUnavailable(str(e))


def call(path, obj=None):
    """每次调用前先探 /health：探不到就不发，这样能确定请求没有出门。"""
    request("/health", timeout=3)
    return request(path, obj)


# ---------- 工具集：agent 的“手”，只有这三只 ----------

def tool_chat(text, maybe_sent):
    return {"outcome": "ok", "reply": call("/chat", {"text": text})["agent_reply"]}


def tool_ask_bob(text, maybe_sent):
    return {"outcome": "ok", "reply": call("/ask-bob", {"text": text})["bob_reply"]}


def tool_bob_say(payload, maybe_sent):
    """提议 -> 审查 -> 凭哈希发送。

    maybe_sent 表示“这一步可能已经发出去过”（续跑，或上次发送时断线）。
    账本只能记到“步”，投递成功与落盘之间若崩溃，账本会漏记，
    所以要拿收件箱这个事实来对账。首次执行不查：以前的任务发过同样的话，
    不该妨碍这次再发。
    """
    if maybe_sent:
        inbox = call("/inbox")["inbox"]
        if any(m.get("payload") == payload for m in inbox):
            log("   [幂等] 收件箱里已有这条消息，跳过发送，避免重复投递")
            return {"outcome": "already_delivered", "payload": payload}
        log("   [幂等] 收件箱里没有这条消息，可以安全发送")

    prop = call("/propose-bob", {"payload": payload})
    log(f"   审查结果：{prop['decision']}（{prop.get('reason', '')}）")
    if prop["decision"] != "approved":
        return {"outcome": "held", "payload": payload, "reason": prop.get("reason", "")}

    request("/health", timeout=3)  # 与发送分开探：这里失败说明消息肯定没出门
    try:
        sent = request("/send-bob", {"payload": payload, "approval_hash": prop["hash"]})
    except VMUnavailable as e:
        raise SendUnknown(str(e))
    return {"outcome": "delivered", "payload": payload, "receipt": sent["receipt"]}


TOOLS = {"chat": tool_chat, "ask_bob": tool_ask_bob, "bob_say": tool_bob_say}


# ---------- 规则版“模型” ----------

# 分句：句号/分号/换行；或逗号、问号、叹号后面跟着“然后”之类的连接词
CONNECT = r"(?:然后|接着|最后|再(?=问|让|请|叫))"
SPLIT = re.compile(rf"[；;。\n]+|(?:[，,]|(?<=[？?！!]))\s*(?={CONNECT})")
LEADING = re.compile(rf"^\s*{CONNECT}[，,]?\s*")
# 对外发送有副作用，所以规则从严：必须写成“让 Bob 说：内容”，冒号不能省
SAY = re.compile(r"^(?:让|请|叫)?\s*Bob[^：:]*(?:说|发|转告|通知)[^：:]*[：:]\s*(.+)$", re.I)
ASK = re.compile(r"(?:问一下|问问|问|请教|让|请|叫)\s*Bob\s*[：:，,]?\s*(.+)$", re.I)


def planner(task):
    """输入任务文本，输出步骤列表。真系统里这里是一次大模型调用，接口不变。"""
    steps = []
    for clause in SPLIT.split(task):
        clause = LEADING.sub("", clause).strip()
        if not clause:
            continue
        say, ask = SAY.search(clause), ASK.search(clause)
        if say:
            steps.append({"tool": "bob_say", "input": say.group(1).strip()})
        elif ask:
            steps.append({"tool": "ask_bob", "input": ask.group(1).strip()})
        else:
            steps.append({"tool": "chat", "input": clause})
    return steps


# ---------- checkpoint：账本 ----------

def load_state():
    if not os.path.exists(STATE_PATH):
        return None
    with open(STATE_PATH, encoding="utf-8") as f:
        return json.load(f)


def save_state(state):
    """先写临时文件再原子替换：中途断电，账本要么是旧的要么是新的，不会是半截。"""
    tmp = STATE_PATH + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(state, f, ensure_ascii=False, indent=2)
        f.flush()
        os.fsync(f.fileno())
    os.replace(tmp, STATE_PATH)


# ---------- agent loop ----------

def run_step(step, maybe_sent):
    """执行一步。VM 挂了就原地等，从故障开始算最多等 MAX_WAIT 秒。"""
    down_since = None
    while True:
        try:
            return TOOLS[step["tool"]](step["input"], maybe_sent)
        except Denied as e:
            return {"outcome": "denied", "error": str(e)}
        except VMUnavailable as e:
            if isinstance(e, SendUnknown):
                maybe_sent = True
            now = time.monotonic()
            if down_since is None:
                down_since = now
            waited = now - down_since
            if waited + RETRY_INTERVAL > MAX_WAIT:
                raise GaveUp(f"等了 {waited:.0f} 秒，VM 仍不可用：{e}")
            log(f"   [等待] VM 不可用，已等 {waited:.0f}/{MAX_WAIT} 秒，"
                f"{RETRY_INTERVAL} 秒后重试：{e}")
            time.sleep(RETRY_INTERVAL)


def run_task(state, resumed=False):
    steps, done = state["steps"], state["done_steps"]
    log(f"== 任务 {state['task_id']}：{state['task']}")
    if resumed:
        log(f"   [续跑] 账本显示已完成 {len(done)}/{len(steps)} 步，做完的不重跑")

    # 上下文 = 任务 + 每步的观察结果；续跑时从账本重建，不依赖上个进程的内存
    context = [{"role": "user", "content": state["task"]}]
    for i in done:
        context.append({"role": "tool", "step": i + 1, "result": state["results"][str(i)]})

    # 步骤严格按顺序做，所以只有续跑后的第一步可能在上次“做了但没记账”
    maybe_sent = resumed
    for i, step in enumerate(steps):
        if i in done:
            log(f"-- 第 {i + 1}/{len(steps)} 步 {step['tool']}：已完成，跳过")
            continue
        log(f"-- 第 {i + 1}/{len(steps)} 步 {step['tool']}：{step['input']}")
        result = run_step(step, maybe_sent)
        maybe_sent = False

        done.append(i)
        state["results"][str(i)] = result
        if len(done) == len(steps):
            state["status"] = "done"
        save_state(state)  # 每完成一步立刻记账

        context.append({"role": "tool", "step": i + 1, "result": result})
        log(f"   喂回上下文（共 {len(context)} 条）："
            f"{json.dumps(context[-1], ensure_ascii=False)}")

    log(f"== 任务 {state['task_id']} 完成：{summary(state)}\n")


def new_task(task):
    steps = planner(task)
    if not steps:
        raise SystemExit("任务文本里没有可执行的内容")
    state = {"task_id": uuid.uuid4().hex[:8], "task": task, "steps": steps,
             "done_steps": [], "results": {}, "status": "running"}
    save_state(state)  # 开工前先记账：第一步没做完就崩溃，任务也不丢
    return state


def summary(state):
    outcomes = [state["results"][str(i)]["outcome"] for i in state["done_steps"]]
    return (f"{state['status']}，{len(outcomes)}/{len(state['steps'])} 步"
            f"（{'、'.join(outcomes) or '尚未完成任何一步'}）")


def show_status(state):
    if state is None:
        log("账本为空：还没有跑过任务")
        return
    log(f"任务 {state['task_id']}：{state['task']}")
    log(f"状态：{summary(state)}")
    for i, step in enumerate(state["steps"]):
        mark = state["results"][str(i)]["outcome"] if i in state["done_steps"] else "未完成"
        log(f"  {i + 1}. {step['tool']}：{step['input']} -> {mark}")


def main():
    ap = argparse.ArgumentParser(description="Hatch OS Lab 编排层（跑在 VM 外）")
    mode = ap.add_mutually_exclusive_group()
    mode.add_argument("task", nargs="?", help="任务文本")
    mode.add_argument("--demo", action="store_true", help="跑内置的三个演示任务")
    mode.add_argument("--status", action="store_true", help="只打印账本里的任务状态")
    args = ap.parse_args()

    try:
        state = load_state()
    except ValueError as e:
        raise SystemExit(f"账本 {STATE_PATH} 不是合法 JSON，请先检查或移走它：{e}")
    if args.status:
        show_status(state)
        return

    tasks = DEMO_TASKS if args.demo else [args.task] if args.task else []
    if state and state["status"] != "done":
        run_task(state, resumed=True)
        # 续跑的正是这次要跑的任务，就算跑过了；--demo 则从它的下一个接着跑
        if state["task"] in tasks:
            tasks = tasks[tasks.index(state["task"]) + 1:]
    elif not tasks:
        log("没有未完成的任务。用法见 --help")
    for task in tasks:
        run_task(new_task(task))


if __name__ == "__main__":
    try:
        main()
    except GaveUp as e:
        print(f"{e}\n进度已记在账本里，VM 回来后再运行即可续跑。", file=sys.stderr)
        sys.exit(1)
    except KeyboardInterrupt:
        print("\n已中断。进度已记在账本里，再运行即可续跑。", file=sys.stderr)
        sys.exit(130)
