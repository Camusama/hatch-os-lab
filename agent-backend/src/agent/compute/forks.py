"""复制出来的 VM（fork）：数量上限、登记、唤醒、清理。

机器怎么复制归 vmprovider；动机器一律经 vmops（授权 + 审计）。forks 表里的 container
是 provider 给的不透明句柄，这里只存、只原样传回去。
"""
import logging
import os
import time
import uuid

from agent.background import pace
from agent.common import db, runctx
from agent.compute import cells, vmops, vmprovider
from agent.policy import deny_ledger
from agent.policy import decisions

_log = logging.getLogger(__name__)
HEALTH_TIMEOUT = 30
# 本地 fork 数量上限（2026-12-27 按开工时实测内存余量定，依据见 docs/fork-limits.md）：
# 每个 fork 容器内存上限 512MiB，Colima 虚拟机总 2GiB、开工时 MemAvailable≈1251MiB，
# 留 256MiB 给内核与 docker 突发 → floor((1251-256)/512)=1 个同时运行的 fork。
# 休眠的 fork 只占磁盘卷、不占内存，所以另设总数上限防卷堆积。均可用环境变量改。
# 云端后端不占本机内存，不受这两个上限约束（provider.local_resources = False）。
MAX_RUNNING = int(os.environ.get("FORK_MAX_RUNNING", "1"))
MAX_LIVE = int(os.environ.get("FORK_MAX_LIVE", "3"))
_LOCK_KEY = 918273646   # 数数量与登记在这把锁里做，并发复制也不会一起越线
MEMORY_PER_FORK = "512MiB"


def counts(c) -> tuple[int, int]:
    """(在册没删的 fork 数, 其中醒着的数)。醒着 = cell_activity 里 running；
    刚登记还没建 cell_activity 行的（creating）也算醒着，因为它马上要占内存。"""
    live = c.execute("select count(*) from forks where dropped_at is null "
                     "and status in ('creating','running')").fetchone()[0]
    sleeping = c.execute("select count(*) from forks f join cell_activity a on a.cell=f.id "
                         "where f.dropped_at is null and a.state='sleeping'").fetchone()[0]
    return live, live - sleeping


def recent() -> list[dict]:
    """最近 20 个 fork 的登记行，删掉的也在内。"""
    with db.connect() as c:
        return [r[0] for r in c.execute("select to_jsonb(f) from forks f "
                                        "order by created_at desc limit 20").fetchall()]


def _refusal(c) -> str | None:
    return decisions.fork_refusal(*counts(c), MAX_LIVE, MAX_RUNNING)


def _needs_record(c, env: str) -> bool:
    """没有睡醒登记算不算异常。云端的机器自己管睡醒，本来就不登记；
    已删除或不存在的，交给 vmops.locate 说清楚，它只认在用的，不会放行。"""
    row = c.execute("select container from forks where id=%s and status='running'", (env,)).fetchone()
    return bool(row) and vmprovider.by_handle(row[0]).local_resources


def awake_for_files(env: str) -> str | None:
    """只碰这台机器的文件、不跑命令：文件在常开的存储那边的，不叫醒它。"""
    return None if vmops.files_apart(env) else awake(env)


def awake(env: str) -> str | None:
    """动这个环境之前先叫醒它。返回 None 表示可以动，字符串是不能动的原因。
    fork 醒来要占内存，所以受同时运行上限约束：已有别的醒着就拒绝，不硬起。"""
    if env == "main":
        return cells.ensure_awake(cells.VM)
    if env in vmprovider.CLOUD:
        return cells.wake_cloud(env)
    if not env.startswith("fork-"):
        return None
    try:
        with db.connect() as c:
            row = c.execute("select state from cell_activity where cell=%s", (env,)).fetchone()
            if not row and not _needs_record(c, env):
                return None
            if row and row[0] == "sleeping":
                c.execute("select pg_advisory_xact_lock(%s)", (_LOCK_KEY,))
                _, running = counts(c)
                # 它自己已在册，只看醒着的够不够位
                if decisions.fork_refusal(0, running, MAX_LIVE, MAX_RUNNING):
                    return (f"fork 唤醒被拒：{env} 在休眠，但已有 {running} 个 fork 在运行，"
                            f"达到同时运行上限 {MAX_RUNNING}（每个 fork 最多 {MEMORY_PER_FORK}，"
                            "按虚拟机内存余量定）。请先 drop_fork 掉不用的，"
                            "或等它闲置休眠后再试。本次操作没有执行。")
    except Exception as exc:
        _log.warning("查不到 %s 的睡醒登记，不放行：%s", env, exc)
        return f"后台暂时查不到 {env} 是睡着还是醒着，为安全起见，本次操作没有执行。可以稍后再试。"
    return cells.ensure_awake(env)


def _latched(why: str) -> str:
    """因上限被拒是本轮终局：闩上，换名字再试也直接短路。"""
    tid = runctx.thread_id()
    deny_ledger.fork_latch_set(tid, why)
    return deny_ledger.fork_latch_check(tid) or f"fork 被拒：{why}。什么都没创建。"


def precheck(from_checkpoint: str, env: str = "main") -> str | None:
    """闸门之前先只读查格式和上限：注定被拒的 fork 不该让用户批一张卡。"""
    try:
        provider, _ = vmprovider.machine_of(env)
    except RuntimeError as exc:
        return str(exc)
    latched = deny_ledger.fork_latch_check(runctx.thread_id())
    if latched and provider.local_resources:
        return latched
    try:
        provider.parse_checkpoint(from_checkpoint)
    except ValueError as exc:
        return str(exc)
    if provider.local_resources:
        try:
            with db.connect() as c:
                why = _refusal(c)
            if why:
                return _latched(why)
        except Exception as exc:   # 登记时在锁里还会再查一次
            _log.warning("fork 上限预查没查成：%s", exc)
    return None


def _register(fork_id: str, handle: str, name: str, checkpoint: str, limited: bool) -> str | None:
    """登记一台准备复制的。limited：受本机数量上限约束。到上限返回原因，什么都没登记。"""
    with db.connect() as c:
        if limited:
            c.execute("select pg_advisory_xact_lock(%s)", (_LOCK_KEY,))
            why = _refusal(c)
            if why:
                return why
        c.execute("insert into forks (id, name, from_checkpoint, container, status, created_by_thread) "
                  "values (%s, %s, %s, %s, 'creating', %s)",
                  (fork_id, name[:100], checkpoint or None, handle, runctx.thread_id()))
    return None


def _mark_running(fork_id: str, sleeps_when_idle: bool) -> None:
    with db.connect() as c:
        c.execute("update forks set status='running' where id=%s", (fork_id,))
        if sleeps_when_idle:   # 纳入协调器的闲置休眠
            c.execute("insert into cell_activity (cell, last_activity_at, state) "
                      "values (%s, now(), 'running') on conflict (cell) do update "
                      "set last_activity_at=now(), state='running', updated_at=now()", (fork_id,))
    pace.wake("fork_registered")   # 协调器可能在 idle 长睡，让它按新 cell 重算休眠判定


def _wait_healthy(provider, handle: str) -> None:
    deadline = time.monotonic() + HEALTH_TIMEOUT
    while "error" in (r := provider.probe(handle)):
        if time.monotonic() > deadline:
            raise RuntimeError(f"{HEALTH_TIMEOUT} 秒内没有就绪：{r['error']}")
        time.sleep(0.5)


def create(name: str, from_checkpoint: str, env: str = "main") -> str:
    """把 env 那台机器（main 沙箱 / cloud 云端）复制一台，返回给模型看的结果。先登记再动机器：半途死掉也查得到有哪些东西要清。"""
    provider, _ = vmprovider.machine_of(env)
    checkpoint = provider.parse_checkpoint(from_checkpoint)
    fork_id = f"fork-{uuid.uuid4().hex[:8]}"
    handle = provider.fork_handle(fork_id)
    t0 = time.monotonic()
    try:
        why = _register(fork_id, handle, name, checkpoint, limited=provider.local_resources)
        if why:
            return _latched(why)
    except Exception as exc:
        return f"fork 失败：登记不了 forks 表（{exc}），什么都没创建。"[:400]
    try:
        made = vmops.fork(handle, name, from_checkpoint.strip(), env)
        if "error" in made:
            raise RuntimeError(made["error"])
        _mark_running(fork_id, sleeps_when_idle=provider.local_resources)   # sentinel 只放行 running，探活之前就得改
        _wait_healthy(provider, handle)
    except Exception as exc:
        left = _remove(fork_id, "failed", vmops.destroy)
        return f"fork 失败：{exc}。" + (left or "已清理。")
    return (f"已建好独立沙箱 {fork_id}（{name}），来源："
            f"{'检查点 ' + checkpoint if checkpoint else '这台机器现在的样子' if env in vmprovider.CLOUD else '主沙箱当前状态'}，"
            f"用时 {time.monotonic() - t0:.1f} 秒。调用 sandbox_exec / run_skill 时传 "
            f"env=\"{fork_id}\"；用完 drop_fork。")


def _remove(fork_id: str, final: str, destroy) -> str | None:
    """先断路由再删机器，最后落终态。成功返回 None，失败返回原因（可重试）。"""
    try:
        with db.connect() as c:
            row = c.execute("update forks set status='dropping' where id=%s returning container",
                            (fork_id,)).fetchone()
        r = destroy(row[0])
        if "error" in r:
            raise RuntimeError(r["error"])
        with db.connect() as c:
            c.execute("update forks set status=%s, dropped_at=now() where id=%s", (final, fork_id))
            c.execute("delete from cell_activity where cell=%s", (fork_id,))
    except Exception as exc:
        _log.warning("fork %s 清理失败：%s", fork_id, exc)
        return f"{fork_id} 没有清理干净（{exc}），可以再调一次 drop_fork。"[:400]
    return None


def drop_precheck(fork_id: str) -> str | None:
    with db.connect() as c:
        row = c.execute("select dropped_at from forks where id=%s", (fork_id,)).fetchone()
    if not row:
        return f"没有 {fork_id} 这个 fork。"
    return f"{fork_id} 早就删掉了。" if row[0] else None


def drop(fork_id: str) -> str:
    return (_remove(fork_id, "dropped", lambda h: vmops.drop_fork(fork_id, h))
            or f"已删除 {fork_id}：机器和它的文件都没了。")
