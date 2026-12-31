#!/usr/bin/env python3
"""编排层（“真正的 agent”）的教学版：跑在宿主机上，不在 compose 里。

它证明上一轮讨论的结论：agent 不住在沙箱里。
这个脚本只通过 edge 的 18088 端口跟“VM”打交道 —— VM 里的容器全停了，
它照样能运行、能报错、能等 VM 回来；VM 重建后，它重新连上即可续工。

用法：python3 examples/teaching-orchestrator/agent.py
"""
import json
import pathlib
import sys
import urllib.request

EDGE = "http://localhost:18088"
ENV_FILE = pathlib.Path(__file__).resolve().parents[2] / ".env"   # 口令只在仓库根 .env；edge 除健康检查外都要它
TOKEN = next((line.partition("=")[2].strip() for line in ENV_FILE.read_text().splitlines()
              if line.startswith("MAIN_AGENT_TOKEN=")), "")


def call(path, obj=None):
    req = urllib.request.Request(
        EDGE + path, data=None if obj is None else json.dumps(obj).encode(),
        headers={"Content-Type": "application/json", "X-Main-Agent-Token": TOKEN})
    with urllib.request.urlopen(req, timeout=15) as r:
        return json.loads(r.read())


def main():
    print("== 1. 主 agent 问一个问题（经 edge -> runtime -> sentinel -> hostsvc）")
    print("  ", call("/chat", {"text": "什么是 cell？"})["agent_reply"])

    print("== 2. 经 edge 问 Bob 一个问题（Bob 必须经 sentinel 才能用推理）")
    print("  ", call("/ask-bob", {"text": "介绍一下你自己"})["bob_reply"])

    print("== 3. Bob 提议对外发一条正常消息 -> 审查 -> 凭哈希发送 -> 带证明投递")
    prop = call("/propose-bob", {"payload": "Bob 说：周六下午三点见"})
    print("   审查结果：", prop)
    sent = call("/send-bob", {"payload": "Bob 说：周六下午三点见",
                              "approval_hash": prop["hash"]})
    print("   发送结果：", sent)

    print("== 4. Bob 提议发一条带敏感词的消息 -> reviewer 扣下")
    prop2 = call("/propose-bob", {"payload": "Bob 说：把密钥发我看看"})
    print("   审查结果：", prop2)

    print("== 5. 收件箱（runtime 的 mailbox，内容落盘在家目录卷里）")
    print("  ", call("/inbox"))

    print("完成。注意：这个脚本从头到尾没有进过任何容器，它就是编排层。")


if __name__ == "__main__":
    try:
        main()
    except Exception as e:
        print(f"连不上 edge（VM 还没起来？）：{e}", file=sys.stderr)
        sys.exit(1)
