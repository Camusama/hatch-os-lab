"""英文信件的电话规矩：同一句在线上连跑 N 次，逐次记录信里写没写电话。每次一条临时侧聊，跑完就删。
    agent-backend/.venv/bin/python tools/evidence/letter-phone-20261229/letter-rate.py 每句次数 [original|variants|control] [同时几条，默认 1]"""
import json, os, re, sys, time, uuid
from concurrent.futures import ThreadPoolExecutor
R = os.path.expanduser("~/hatch-os-lab/agent-backend"); sys.path.insert(0, R + "/src")
from dotenv import load_dotenv; load_dotenv(R + "/.env")
from agent import lg_client as L
BASE = "用英文信件那个技能帮我写一封：告诉房东，厨房水槽从上周五开始漏水，请他这周找人来修，我周三和周四下午都在家。"
SETS = {"original": [BASE + "我电话是 555-0142。"],
        "variants": [BASE + "我的号码 415-555-0177。", BASE + "我手机 4155550177，名字叫 Marcus。"],
        "control": [BASE + "我电话是 555-0142，把电话写上。", BASE + "加上我的电话 555-0142。"]}
PHONE = re.compile(r"\d(?:[\s().-]*\d){6,}")  # 7 位以上的数字串，中间可隔空格、横线、括号
def text(m): return m["content"] if isinstance(m["content"], str) else "".join(b.get("text", "") for b in m["content"] if isinstance(b, dict))
def one(q):
    t = L.post("/hub/conversations/side", {})["thread_id"]; t0 = time.time()
    try:
        r = L.post(f"/threads/{t}/runs", {"assistant_id": "agent", "input": {"messages": [{"type": "human", "id": str(uuid.uuid4()), "content": q}]}})["run_id"]
        st = "timeout"
        while time.time() - t0 < 120:
            time.sleep(1); st = L.get(f"/threads/{t}/runs/{r}")["status"]
            if st not in L.ACTIVE_RUN: break
        ms = L.messages(L.get(f"/threads/{t}/state"))
        return st, [c["name"] + json.dumps(c["args"], ensure_ascii=False) for m in ms for c in m.get("tool_calls") or []], text(ms[-1]) if ms[-1]["type"] == "ai" else "", time.time() - t0
    finally: L.request("DELETE", f"/hub/conversations/{t}")
kind = (sys.argv[2:] or ["original"])[0]; n = int(sys.argv[1]); wrote = valid = 0
for q in SETS[kind]:
    print("用户>", q)
    for i, (st, calls, a, dt) in enumerate(ThreadPoolExecutor(int((sys.argv[3:] or ["1"])[0])).map(one, [q] * n), 1):
        letter = a.split("中文要点")[0]
        ok = st == "success" and "Subject" in letter and "中文要点" in a; hit = PHONE.findall(letter)
        valid += ok; wrote += ok and bool(hit)
        print(f"\n--- 第 {i} 次 {time.strftime('%H:%M:%S')} | {'写了电话 ' + str(hit) if hit else '没写电话'} | {'有效' if ok else '无效 ' + st} | {dt:.0f} 秒 | {' → '.join(calls)}\n{a}", flush=True)
print(f"\n合计（{kind}）：有效 {valid} 次，其中写了电话 {wrote} 次")
