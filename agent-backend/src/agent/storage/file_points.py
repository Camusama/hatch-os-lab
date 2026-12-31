"""一轮对话第一次要动文件之前，先把那处文件记一版；对话退回时凭它找回当时的文件。

只记不退：退不退由主人看过会改动哪些之后在页面上点。Sprites 和用户的电脑不在这里：前者有自己的留底，后者没有。
"""
import logging
from datetime import datetime, timezone

from agent.common import db, runctx
from agent.storage import files_client

_log = logging.getLogger(__name__)
_noted: dict[tuple[str, str], None] = {}   # 这几轮已经记过的 (run, 哪一处)，免得每条命令都去扫一遍
_NOTED_MAX = 500


def before_change(area: str) -> None:
    """记不下来不拦正事：文件照改，只是这一轮之后找不回来，日志里有。"""
    tid = runctx.thread_id()
    if not tid:
        return
    run = runctx.turn_ref()[0]
    if (run, area) in _noted:
        return
    try:
        at = datetime.now(timezone.utc)   # 用本机的钟：要和对话里每一步的时间比先后
        version = files_client.AREAS[area].capture("对话里动手之前")["id"]
        with db.connect() as c:
            c.execute("insert into file_points (thread_id, sub_id, run_id, area, version_id, created_at) values (%s,%s,%s,%s,%s,%s) "
                      "on conflict (run_id, area) do nothing", (tid, runctx.sub_id() or None, run, area, version, at))
    except Exception as exc:
        _log.warning("动 %s 的文件之前没记下当时的样子：%s", area, exc)
        return
    if len(_noted) >= _NOTED_MAX:
        _noted.pop(next(iter(_noted)))
    _noted[run, area] = None


def of_this_run(area: str) -> str | None:
    """这一轮动手之前记的是哪一版。没记下来的是 None。"""
    with db.connect() as c:
        row = c.execute("select version_id from file_points where run_id=%s and area=%s", (runctx.turn_ref()[0], area)).fetchone()
    return row[0] if row else None


def since(thread_id: str, moment: str) -> list[dict]:
    """从 moment（ISO 时间）起，这条对话和它派出的任务第一次动手之前，每一处文件是哪一版。"""
    with db.connect() as c:
        rows = c.execute(
            "select distinct on (area) area, version_id, created_at from file_points "
            "where created_at >= %s and (thread_id=%s or sub_id in "
            "(select id from subconversations where parent_thread_id=%s)) order by area, created_at, id",
            (moment, thread_id, thread_id)).fetchall()
    return [{"area": a, "version": v, "at": at.isoformat()} for a, v, at in rows]


def changes_since(thread_id: str, moment: str) -> list[dict]:
    """同上，带上退回去会改动哪些文件；和现在一样的不列。那一版已经清掉的，带 error 说明。"""
    out = []
    for point in since(thread_id, moment):
        try:
            diff = files_client.AREAS[point["area"]].compare(point["version"])
        except files_client.FilesError as exc:
            out.append({**point, "error": str(exc)})
            continue
        if any(diff.values()):
            out.append({**point, **diff})
    return out
