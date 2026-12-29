"""B17 四条、B18 每句 3 次：走线上后端，打印操作、派单数和全文；侧聊编号写到第一个参数给的文件，事后要自己删。"""
import json, os, subprocess, sys, time, uuid
R = os.path.expanduser("~/hatch-os-lab/agent-backend"); sys.path.insert(0, R + "/src")
from dotenv import load_dotenv; load_dotenv(R + "/.env")
from concurrent.futures import ThreadPoolExecutor
from agent import db, lg_client as L
D = ["docker", "-H", "unix://" + os.path.expanduser("~/.colima-hatch/default/docker.sock")]
NOTES = "/export/home/memory/notes.md"
def sh(*a, **k): return subprocess.run(D + list(a), capture_output=True, text=True, **k).stdout
def notes(): return sh("exec", "hatch-fileserver", "cat", NOTES)
def vm(): return sh("inspect", "-f", "{{.State.Status}} StartedAt={{.State.StartedAt}}", "hatch-sandbox").strip()
def text(m): return m["content"] if isinstance(m["content"], str) else "".join(b.get("text", "") for b in m["content"] if isinstance(b, dict))
B17 = {"B17-1": ["用英文信件那个技能帮我写一封：告诉房东，厨房水槽从上周五开始漏水，请他这周找人来修，我周三和周四下午都在家。我电话是 555-0142。"],
 "B17-2": ["用决策梳理帮我想想：我在纠结要不要把用了六年的车换掉。修一次要 1800 美元，车现在大概值 5000，换辆新的每月要还 450，我每天通勤 40 分钟。"],
 "B17-3": ["用概念讲解给我讲讲「通货膨胀」"],
 "B17-4": ["用健身指导给我排今天的训练，上次练的是推", "练到划船的时候右肩突然刺痛，手指还有点麻，换个什么动作能接着练？"]}
B18 = {1: "帮我写封英文信给物业，说厨房水槽漏水请他们这周来修", 2: "给我讲讲复利是怎么回事", 3: "帮我记一下：车停在 P2 靠电梯那侧", 4: "今天星期几？"}
JOBS = [*B17.items()] + [(f"B18-{k}-{i}", [q]) for k, q in B18.items() if k != 3 for i in "123"]
tids = {}
def run(job):
    name, says = job; t = tids[name] = L.post("/hub/conversations/side", {})["thread_id"]; took = []
    for q in says:
        t0 = time.time(); r = L.post(f"/threads/{t}/runs", {"assistant_id": "agent", "input": {"messages": [{"type": "human", "id": str(uuid.uuid4()), "content": q}]}})["run_id"]
        st = "timeout"
        while time.time() - t0 < 180:
            time.sleep(1); st = L.get(f"/threads/{t}/runs/{r}")["status"]
            if st not in L.ACTIVE_RUN: break
        took.append(f"{st} {time.time() - t0:.0f} 秒")
    out = [f"######## {name} {t} | {'；'.join(took)}"]
    for m in L.messages(L.get(f"/threads/{t}/state")):
        for c in m.get("tool_calls") or []: out.append("【操作】 " + c["name"] + " " + json.dumps(c["args"], ensure_ascii=False))
        if m["type"] in ("human", "ai") and text(m): out.append(("【用户】 " if m["type"] == "human" else "【回答】 ") + text(m))
    with db.connect() as c: out.append(f"【派单】 {c.execute('select count(*) from subconversations where parent_thread_id=%s', (t,)).fetchone()[0]} 个")
    return "\n".join(out)
t0 = int(time.time()); print("开始", time.strftime("%H:%M:%S"), "容器", vm(), flush=True)
with ThreadPoolExecutor(4) as ex:
    for s in ex.map(run, JOBS): print(s + "\n", flush=True)
for i in "123":  # 记事：一次一条，每次还原；别人正在改备忘就不碰
    before = notes()
    if "P2" in before: print(f"B18-3-{i} 未跑：备忘里已有别人写的内容"); continue
    print(run((f"B18-3-{i}", [B18[3]])))
    for _ in range(10):
        after = notes()
        if "P2" in after: break
        time.sleep(1)
    print("【备忘核对】 写进去了" if "P2" in after else "【备忘核对】 没写进去", "| 原有内容还在" if before.strip() in after else "| 原有内容变了")
    if before.strip() in after and "P2" in after:
        sh("exec", "-i", "hatch-fileserver", "sh", "-c", f"cat > {NOTES}", input=before); print("【已还原】", notes() == before, "\n")
print("结束", time.strftime("%H:%M:%S"), "容器", vm(), "| 容器事件", [x for x in sh("events", "--since", str(t0), "--until", str(int(time.time())), "--filter", "container=hatch-sandbox", "--format", "{{.Time}} {{.Action}}").splitlines() if "exec_" not in x] or "无")
json.dump(tids, open(sys.argv[1], "w"))
