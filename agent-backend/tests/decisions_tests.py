#!/usr/bin/env python3
"""纯决策与云端 provider 的接口契约，不连任何东西：
    cd agent-backend && env -i HOME=$HOME PATH=/usr/bin:/bin .venv/bin/python tests/decisions_tests.py
"""
import json
import os
import pathlib
import sys

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1] / "src"))
os.environ["AGENT_LOOP_EVENTS_FILE"] = os.devnull
from agent.api import system_view
from integrations.machine_files import MachineFiles
from integrations.r2 import files_client  # noqa: E402
from agent.compute import providers as V
from agent.policy import deny_ledger
from agent.policy import decisions as D  # noqa: E402
from agent.threads import tasks  # noqa: E402

BAD = 0


def check(name, got, want=True):
    global BAD
    BAD += got != want
    print(("PASS  " if got == want else f"FAIL  {got!r} != {want!r}  ") + name, flush=True)


def spawn(**kw):
    return D.spawn_refusal(D.SpawnFacts(**{"duplicate": None, "looped": None, "is_child": False, "running": 0, **kw}))


check("可以派", spawn(running=D.MAX_PARALLEL - 1), None)
for name, kw, word in (("重复", {"duplicate": "sub-1", "running": 9}, "已合并"), ("回环", {"looped": "sub-1", "is_child": True}, "回环"),
                       ("子对话再派", {"is_child": True}, "深度限制"), ("满了", {"running": D.MAX_PARALLEL}, "上限")):
    check(f"不派：{name}", word in (spawn(**kw) or ""))

check("复制：都没到上限", D.fork_refusal(0, 0, 3, 1), None)
check("复制：同时运行到顶", "同时运行" in D.fork_refusal(1, 1, 3, 1))
check("复制：在册到顶（都睡着）", "总数上限" in D.fork_refusal(3, 0, 3, 1))


def child(**kw):
    return D.child_outcome(D.ChildFacts(**{"run_status": "running", "messages": [], "waiting": False,
                                           "worked_s": 1, "waited_s": 0, **kw}))


ai = lambda x, **k: {"type": "ai", "content": x, **k}  # noqa: E731
deny = {"type": "tool", "content": deny_ledger.record_denial("c", "sandbox_exec", "x", "sealed", "sealed")}
check("还在跑", child(), None)
check("状态暂时查不到：接着等", child(run_status=""), None)
check("办成", child(run_status="success", messages=[ai("是 42")]), ("done", "是 42"))
check("自己说没办成", child(run_status="success", messages=[ai("没办成：断网")])[0], "failed")
check("最后一次动手被拒", child(run_status="success", messages=[deny, ai("大概 42")])[0], "failed")
check("没写出回报", child(run_status="success", messages=[ai("", tool_calls=[{"name": "t"}])])[0], "failed")
check("run 出错", child(run_status="error")[0], "failed")
check("停在审批卡上不算结束，即使 run 已正常收尾", child(run_status="success", waiting=True, messages=[ai("x")]), None)
check("等审批太久", child(waiting=True, waited_s=D.APPROVAL_WAIT_S)[0], "failed")
check("等审批不耗干活的钟", child(waiting=True, worked_s=1, waited_s=9999), None)
check("干活超时", child(worked_s=D.WORK_LIMIT_S)[0], "failed")
check("超时那一刻正好办完，算办完", child(run_status="success", worked_s=D.WORK_LIMIT_S, messages=[ai("好了")])[0], "done")
check("叫停优先", child(cancelled=True, run_status="success", messages=[ai("好了")])[0], "cancelled")

check("等主对话答复：同样不耗干活的钟，太久也算失败，说法分得清",
      (child(waiting=True, asking=True, worked_s=1, waited_s=9999), child(waiting=True, asking=True, waited_s=D.APPROVAL_WAIT_S)),
      (None, ("failed", "等主对话答复超时，子对话没有继续执行。")))
for text in ("这个要付款 20 美元，可以吗", "旧文件要不要删除", "帮我批准一下这条命令", "登录密码是多少", "May I delete the old file?",
             "Should I pay for the plan?", "which API key do I use"):
    check(f"要用户拍板，不许问主对话：{text}", D.owner_only(text))
for text in ("结果要 CSV 还是表格", "行程按省钱还是省时间排", "Which format, CSV or a table?", "标题用中文还是英文", "先查东京还是西雅图"):
    check(f"主对话能定：{text}", not D.owner_only(text))
check("没人能答时系统代答：单向的、问太多次的；其余等主对话",
      [bool(D.auto_answer(*a)) for a in (("none", 1), ("resume", D.MAX_QUESTIONS), ("poll", 1), ("resume", D.MAX_QUESTIONS + 1))],
      [True, False, False, True])
ask, card = {"id": "1", "value": {"type": D.QUESTION}}, {"id": "2", "value": {"type": "approval_request"}}
check("提问和审批卡分得开，认不出的按审批卡算", D.split_cards([ask, card, {"id": "3", "value": None}]), ([card, {"id": "3", "value": None}], [ask]))

S = tasks.subconversation_status
check("面板状态映射", [S("running", None, False), S("running", "排队中：等 x", True), S("running", "第 2 步", False),
                S("running", "第 2 步", True), S("done", "", False), S("cancelled", "", False), S("stalled", "", True)],
      ["queued", "queued", "working", "waiting_user", "done", "failed", "failed"])
check("几份日志按时间合并并标来源", system_view.merge_logs(
    [("副本 1", ["\x1b[2m2026-01-01T00:00:01Z a", "  续行", "2026-01-01T00:00:05Z c"]), ("副本 2", ["2026-01-01T00:00:03Z b"])]),
      ["[副本 1] 2026-01-01T00:00:01Z a", "[副本 1]   续行", "[副本 2] 2026-01-01T00:00:03Z b", "[副本 1] 2026-01-01T00:00:05Z c"])

# ---- 三端的接口一样全（E2B 不能复制）；句柄各认各的
ABSTRACT = {n for n, f in vars(V.VMProvider).items() if callable(f) and "NotImplementedError" in (f.__code__.co_names if hasattr(f, "__code__") else ())}
WHOLE = {"search_memory", "ask_edge", "fill_login"}   # 整套 HatchOS 都装在里面的那一端才有
NOT_THERE = {V.E2BVM: {"fork", "fork_handle", "destroy_fork"} | WHOLE, V.HatchOSVM: WHOLE, V.SpritesVM: WHOLE}
for cls in (V.HatchOSVM, V.SpritesVM, V.E2BVM, V.HatchOSInSprites):
    check(f"{cls.name}：接口方法都实现了", sorted(n for n in ABSTRACT if getattr(cls, n) is getattr(V.VMProvider, n)),
          sorted(NOT_THERE.get(cls, ())))
local = V.HatchOSVM()
sprite = V.SpritesVM()
h1, h2 = local.fork_handle("fork-12345678"), sprite.fork_handle("fork-12345678")
check("句柄能认出主人", [(p.owns_handle(h1), p.owns_handle(h2)) for p in (local, sprite)], [(True, False), (False, True)])
check("本地句柄能直接当 cell 用", local._env_of(h1), "fork-12345678")
check("留底的编号各认各的格式", [p.parse_checkpoint(x) for p, x in ((local, " 1798452610000-abcdef "), (local, ""), (sprite, " v3 "), (sprite, ""))],
      ["1798452610000-abcdef", "", "v3", ""])
for p, bad in ((local, "v3"), (sprite, "v3; rm")):
    try:
        p.parse_checkpoint(bad)
        check(f"{p.name} 拒绝别的格式", False)
    except ValueError:
        check(f"{p.name} 拒绝别的格式", True)
ran = []
store = {}


def fake_exec(cell, cmd, session=None, timeout=15, **_live):
    ran.append((cell, cmd))
    if "wc -c" in cmd:
        return {"exit": 0, "output": "".join(f"{len(v)} {k}\n" for k, v in store.items())}
    return {"exit": 0, "output": "/home/sprite\n" if cmd == "echo ~" else "ok"}


sprite.exec = fake_exec
# 看和存都经机器里的小程序
sprite.files = lambda _cell: type("Files", (MachineFiles,), {
    "__init__": lambda _s: None,
    "write": lambda _s, path, text: store.update({path.rsplit("/", 1)[1]: text}),
    "list_dir": lambda _s, path: {"items": [{"name": k, "size": len(v), "type": "file"} for k, v in store.items()]}})()
check("云端也能存技能", sprite.save_skill("sandbox", "hi.py", "print(1)"), {"saved": "hi.py"})
check("云端也能列技能", sprite.skills("sandbox"), [{"name": "hi.py", "bytes": 8}])
check("云端也能跑技能（名字不带后缀）", (sprite.run_skill("sandbox", "hi", "a b")["output"], ran[-1][1]), ("ok", "python3 -P /skills/hi.py a b"))
check("没有的技能如实说", "no such skill" in json.dumps(sprite.run_skill("sandbox", "nope")))
try:
    sprite.save_skill("sandbox", "../x", "")
    check("技能名不许带路径", False)
except ValueError:
    check("技能名不许带路径", True)
print("失败", BAD, flush=True)
sys.exit(bool(BAD))
