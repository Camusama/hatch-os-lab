#!/usr/bin/env python3
"""记忆索引的离线测试：怎么切、关键词怎么算分、哪些文件算记忆、和文件怎么对账、说话前自动翻一翻。不连库、不装模型：
    cd agent-backend && env -i HOME=$HOME PATH=/usr/bin:/bin .venv/bin/python tests/memory_tests.py
"""
import os
import pathlib
import sys
import types

ROOT = pathlib.Path(__file__).resolve().parents[2]
sys.path[:0] = [str(ROOT / "services/memory"), str(ROOT / "agent-backend/src")]
sys.modules.setdefault("numpy", types.ModuleType("numpy"))   # 只在服务的镜像里有；这里测的几处用不到它算数
import chunks
import index
import source
from langchain_core.messages import AIMessage, HumanMessage

from integrations.hatchos import memory_client, platform_client
from agent.nodes import recall
from agent.tools import home
BAD = 0


def check(name, got, want=True):
    global BAD
    BAD += got != want
    print(("PASS  " if got == want else f"FAIL  {got!r} != {want!r}  ") + name, flush=True)


# ---- 切块
TEXT = "# 车\n\n车停在地库 B2 的 137 号车位。\n\n# 家里\n- 路由器放在书房的柜子顶上\n- 妈妈对花生过敏，订餐厅要说\n\n"
check("一件事一段，行号对得上", [(a, b) for a, b, _ in chunks.split(TEXT)], [(1, 3), (5, 6), (7, 7)])
check("标题跟着它下面的内容", chunks.split(TEXT)[0][2].startswith("# 车"))
check("空文件没有块", (chunks.split(""), chunks.split("\n\n")), ([], []))
check("很长的一行不会撑爆", max(len(t) for *_, t in chunks.split("长" * 9000 + "\n尾巴")) <= chunks.MAX * 2)
check("中文按相邻两字，英文按词", chunks.tokens("停在 B2 车位"), {"停在", "b2", "车位"})

# ---- 关键词
rows = [(1, {"时候", "花生"}), (2, {"时候", "开会"}), (3, {"时候", "137"})]
share = index.word_share({"时候", "137"}, rows)
check("稀罕的词比到处都有的词值钱", (share[3], share[1] == share[2] < 0.5 < share[3]), (1.0, True))

# ---- 哪些算记忆
check("只收 Markdown；说明书和隐藏的不算", [n for n in ("MEMORY.md", "memory/notes.md", "skills/a/SKILL.md", "chat.log", ".x/a.md", "agents/a/threads/1/summary.md") if source.is_memory(n)],
      ["MEMORY.md", "memory/notes.md", "agents/a/threads/1/summary.md"])


# ---- 对账：假的库只记文件表
class FakePg:
    had = {"gone.md": "1", "same.md": "1", "new.md": "0"}

    def __enter__(self):
        return self

    def __exit__(self, *_):
        return False

    def execute(self, sql, args=()):
        if sql.startswith("delete"):
            deleted.extend(args[0])
        self.rows = list(self.had.items()) if "from memory_index.files" in sql else []
        return self

    def fetchall(self):
        return self.rows


class FakeHome:
    def versions(self):
        return {"same.md": "1", "new.md": "2"}

    def read(self, name):
        return f"{name} 的内容"


deleted, stored = [], []
index.Index._pg = lambda self: FakePg()
ix = index.Index("", FakeHome(), None)
ix._load_vectors = lambda: ([], None)
ix._store = lambda path, version, text: stored.append((path, version, text))
check("只重切改过的，删掉没了的", (ix.sync(), stored, deleted), ({"files": 2, "changed": 1, "gone": 1}, [("new.md", "2", "new.md 的内容")], ["gone.md"]))
ix._vectors, ix._left = None, 7
try:
    ix.search("x", 3)
    check("头一次还没建好：说还剩几个，不干等", False)
except index.NotReady as exc:
    check("头一次还没建好：说还剩几个，不干等", "7" in str(exc))

# ---- 说话前翻一翻
asked = []


def fake_search(query, limit=5, among="memory", timeout=0):
    asked.append(query)
    return [{"path": "PERSONA.md", "lines": [1, 2], "text": "人设", "score": 0.95},
            {"path": "notes/car.md", "lines": [3, 3], "text": "137 号车位", "score": 0.9},
            {"path": "notes/shoe.md", "lines": [1, 1], "text": "42 码", "score": 0.84}]


recall.memory.search = fake_search
turn = [HumanMessage("我的车停哪了", id="1")]
said = recall.note(turn)
check("只带很像的，人设不重复带，写明出处", ("notes/car.md 第 3–3 行" in said, "42 码" in said, "人设" in said), (True, False, False))
recall.note([*turn, AIMessage("我看看")])
check("一轮里只找一次", len(asked), 1)
check("斜杠命令、太短、整篇贴进来的不找", [recall.note([HumanMessage(t)]) for t in ("/weather 西雅图", "好", "长" * 999)] + [recall.note([])], [""] * 4)
check("真没去找", len(asked), 1)


def broken(*_a, **_k):
    raise memory_client.Unavailable("整台 VM 睡着")


recall.memory.search = broken
check("索引用不了，不拦着说话", recall.note([HumanMessage("我的护照什么时候到期", id="2")]), "")
check("工具用不了时，指回直接翻文件", "read_file" in home.search_memory.func("护照"))

# ---- 绝不为找东西叫醒 VM
import importlib
importlib.reload(memory_client)
platform_client.state = lambda _url: "asleep"
try:
    memory_client.search("护照")
    check("VM 睡着就不去问", False)
except memory_client.Unavailable:
    check("VM 睡着就不去问", True)

# ---- 选了云上那套 HatchOS：用它自己的索引，睡着就叫醒
from agent.files import memory
importlib.reload(memory)
woken, trouble = [], [None]


class Outside:
    whole_hatchos = True
    search_memory = staticmethod(lambda *asked: [{"path": "notes/car.md", "asked": asked}])


memory.providers.cloud = lambda end: Outside if end == "hatch_cloud" else types.SimpleNamespace(whole_hatchos=False)
memory.cells.wake_cloud = lambda end: woken.append(end) or trouble[0]
memory.memory_client.search = lambda query, **_: ["本机的"]
memory.hatch.computes.current = lambda: "hatch_cloud"
check("用那台机器里的，先叫醒", (memory.search("车", 3, "memory", 2)[0]["asked"], woken), (("车", 3, "memory", 2), ["hatch_cloud"]))
trouble[0] = "没有叫醒"
try:
    memory.search("车")
    check("叫不醒：说用不了", False)
except memory.Unavailable as exc:
    check("叫不醒：说用不了", str(exc), "没有叫醒")
for end in ("microvm", "sandbox"):
    memory.hatch.computes.current = lambda end=end: end
    check(f"{end}：用 HatchOS VM 里的，谁也不叫醒", (memory.search("车"), len(woken)), (["本机的"], 2))


def unknown():
    raise RuntimeError("库连不上")


memory.hatch.computes.current = unknown
check("查不到在哪一端：按 HatchOS VM 的找，不叫醒别人", (memory.search("车"), len(woken)), (["本机的"], 2))

print("失败", BAD, flush=True)
os._exit(bool(BAD))
