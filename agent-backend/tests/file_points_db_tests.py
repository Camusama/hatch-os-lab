"""每轮动文件之前记一版：一轮只记一次、记不下不拦正事、按对话退回时找得到。只许对着一次性本地库跑（tests/run_db.sh）。"""
import os
import pathlib
import sys
from datetime import datetime, timezone

DSN = os.environ["TEST_DATABASE_URL"]
assert "127.0.0.1" in DSN or "localhost" in DSN, "只许对着本地一次性库跑"
sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1] / "src"))

from agent.common import db, runctx
from agent.files import file_points
from integrations.r2 import files_client  # noqa: E402

BAD, TAKEN, WHO = 0, [], {}


def check(name, got, want=True):
    global BAD
    BAD += got != want
    print(("PASS  " if got == want else f"FAIL  {got!r} != {want!r}  ") + name, flush=True)


def act(thread, run, area, sub=""):
    WHO.update(thread=thread, run=run, sub=sub)
    file_points.before_change(area)


runctx.thread_id, runctx.sub_id, runctx.turn_ref = lambda: WHO["thread"], lambda: WHO["sub"], lambda: (WHO["run"], 0)
files_client.Area.capture = lambda self, label: TAKEN.append(label) or {"id": f"{len(TAKEN)}-abc"}
files_client.Area.compare = lambda self, v: {"changed": ["a"] if v != "3-abc" else [], "back": [], "gone": []}


def sql(q, *a):
    with db.connect() as c:
        return c.execute(q, a).fetchall()


sql("insert into subconversations (id, parent_thread_id, child_thread_id, task, status) "
    "values ('s1', 'p', 'kid', 't', 'done') returning 1")
act("p", "r1", "sandbox")
act("p", "r1", "sandbox")
check("一轮只记一次", len(TAKEN), 1)
between = datetime.now(timezone.utc).isoformat()
act("p", "r2", "home")
act("kid", "r3", "sandbox", sub="s1")
check("从头算：最早的那版；另一处各算各的", [(p["area"], p["version"]) for p in file_points.since("p", "2020-01-01T00:00:00+00:00")], [("home", "2-abc"), ("sandbox", "1-abc")])
check("只算那一刻之后的，派出的任务动的也算", [(p["area"], p["version"]) for p in file_points.since("p", between)], [("home", "2-abc"), ("sandbox", "3-abc")])
check("和现在一样的不列", [p["area"] for p in file_points.changes_since("p", between)], ["home"])
check("别的对话看不到", file_points.since("other", "2020-01-01T00:00:00+00:00"), [])


def broken(self, label):
    raise files_client.FilesError(502, "没有应答")


files_client.Area.capture = broken
act("p", "r4", "home")
check("记不下来不抛错，也不留假的", len(sql("select 1 from file_points where run_id='r4'")), 0)
print("失败", BAD)
sys.exit(bool(BAD))
