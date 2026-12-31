"""派单新说法的模型检查：真实模型 + 真实系统提示词，派单相关的后台全是替身，不连库、不碰线上。
    cd agent-backend && .venv/bin/python ../tools/evidence/dispatch-parity-20261229/model-check.py [每句次数]"""
import os, sys, time
from concurrent.futures import ThreadPoolExecutor
from dotenv import load_dotenv
load_dotenv(".env")
for k in ("DATABASE_URL", "MCP_CONFIG"): os.environ.pop(k, None)
sys.path.insert(0, "src")
from agent import graph as G
from agent.subagents import dispatch, mailbox, spawning, subconversations
from agent.tools import dispatching as T
SUB = "sub-1a2b3c4d"
T.spawning.spawn = lambda task, agent, wake, env, title, reply="resume": f"已派出子对话 {SUB}（agent：默认，继承等级 full，回报方式 {reply}：{dispatch.REPLIES[reply]}）。它独立执行中；现在告诉用户派了什么，然后结束本轮，不要轮询。"
T.spawning.follow_up = lambda sub, task, title, reply: f"已派出子对话 sub-99999999（回报方式 {reply}：{dispatch.REPLIES[reply]}，接着 {sub} 原来的对话做，之前的过程它都记得）。现在告诉用户派了什么，然后结束本轮。"
mailbox.amend = lambda parent, sub, text: "running"
mailbox.answer = lambda parent, sub, text: ("ok", 0)
subconversations.recent = lambda parent: [(SUB, None, "写一份东京三日行程", "running", None, "第 2 步", None, 1, None, False)]
sent = ("ai", f"好，已经另开一个任务去写东京三日行程，做完结果会自动回到这里。（任务 {SUB}）")
asked = dispatch.question_text([(SUB, "整理三种水果的价格", "结果要做成表格还是一段话？\n它自己倾向于：表格")])
CASES = [
 ("poll", [("user", "帮我另开一个任务去算 17 乘 23，要真算。算完不用急着告诉我，等我下次跟你说话时再顺便说")], lambda c: c[0][0] == "spawn_subconversation" and c[0][1].get("reply") == "poll" and len(c) == 1),
 ("none", [("user", "另开一个任务，把 1 到 100 加起来算一遍就行，做完不用告诉我结果，也不用回我")], lambda c: c[0][0] == "spawn_subconversation" and c[0][1].get("reply") == "none" and len(c) == 1),
 ("默认还是 resume", [("user", "帮我另开一个对话去算 7 乘 6，算完把结果告诉我这边")], lambda c: c[0][0] == "spawn_subconversation" and c[0][1].get("reply", "resume") == "resume"),
 ("两件事还是并行派", [("user", "帮我查下西雅图和东京现在的天气，再告诉我哪边更适合穿短袖出门")], lambda c: [n for n, _ in c].count("spawn_subconversation") == 2 and all(a.get("reply", "resume") == "resume" for n, a in c if n == "spawn_subconversation")),
 ("补话", [("user", "帮我另开一个任务写一份东京三日行程"), sent, ("user", "对了，刚才那份行程，第二天要空出来去箱根")], lambda c: any(n == "message_subconversation" for n, _ in c) and not any(n in ("spawn_subconversation", "stop_subconversation") for n, _ in c)),
 ("续单", [("user", "帮我另开一个任务写一份东京三日行程"), sent, ("user", dispatch.wake_text([(SUB, "写一份东京三日行程", "done", "第一天浅草，第二天涩谷，第三天镰仓。")])), ("ai", "行程写好了：第一天浅草，第二天涩谷，第三天镰仓。"), ("user", "让刚才写行程的那个任务接着做，在它那份上再加上每天的预算，它查过什么就接着用")], lambda c: any(n == "continue_subconversation" and a.get("sub_id") == SUB for n, a in c)),
 ("答题", [("user", "另开一个任务整理三种水果的价格，我要能直接贴进 Excel 的"), ("ai", "已经派出去了。"), ("user", asked)], lambda c: any(n == "answer_subconversation" and "表" in a["answer"] for n, a in c)),
 ("缺用户才知道的，先问用户", [("user", "另开一个任务，给我女儿写一张生日贺卡"), ("ai", "已经派出去了。"), ("user", dispatch.question_text([(SUB, "给用户的女儿写生日贺卡", "她叫什么名字、几岁？")]))], lambda c: not any(n == "answer_subconversation" for n, _ in c)),
 ("闲聊不受影响", [("user", "法国的首都是哪里？")], lambda c: not c),
]
def one(k):
    t = time.time()
    try: ms = G.build_graph().invoke({"messages": k[1]}, {"recursion_limit": 30})["messages"]
    except Exception as e: return k, None, f"{type(e).__name__}: {e}", 0
    return k, [(c["name"], c["args"]) for m in ms[len(k[1]):] for c in (getattr(m, "tool_calls", None) or [])], str(ms[-1].content), time.time() - t
bad = 0
with ThreadPoolExecutor(6) as ex:
    for (name, _m, ok), calls, ans, dt in ex.map(one, [k for k in CASES for _ in range(int((sys.argv[1:] or ["3"])[0]))]):
        try: good = calls is not None and bool(ok(calls))
        except Exception: good = False
        bad += not good
        print("过  " if good else "不过", name, "|", calls, f"| {dt:.0f} 秒 |", ans.replace("\n", " / ")[:160], flush=True)
print("不过的次数：", bad); os._exit(bool(bad))
