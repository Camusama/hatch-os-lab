"""命令跑到一半机器断了（被杀、死机、连接没了），怎么接着做。

机器和文件分开放，所以机器没了不等于活白干了：先重新起一台、挂回同一份文件，再对照这一轮动手前记的那一版
（file_points），把「已经存好的文件」交给模型，让它接着做，不从头来。命令本身绝不自动重跑：不知道它跑到了哪一步。
三端的文件都在常开的存储里；只有复制出来的那台，文件在它自己盘上，照实说。
"""
import logging
import time

from agent.common import runctx
from agent.compute import cells
from agent.files import file_points
from integrations.r2 import files_client

_log = logging.getLogger(__name__)
SHOW = 20
LOST, REPLACED = "lost", "replaced"   # provider 在结果里报的：跑到一半没了；上次那台没了，这条是在新的一台里跑的
# 每一处存储里的路径 → 机器里看到的路径；都不是的（系统自己记账用的）不给人看
_SEEN_AS = {"sandbox": (("workspace/", "/workspace/"), ("skills/", "/skills/")),
            **dict.fromkeys(("microvm", "cloud"), ((".hatch-skills/", "/skills/"), (".hatch", None), ("", "/workspace/")))}


def _path_in_machine(area: str, path: str) -> str | None:
    return next((new and new + path[len(old):] for old, new in _SEEN_AS.get(area, ()) if path.startswith(old)), None)


def saved_files(area: str) -> list[str] | None:
    """这一轮新增或改过、已经在存储里的文件。对不出来是 None，不当成「没有」。"""
    try:
        version = file_points.of_this_run(area)
        if not version:
            return None
        diff = files_client.AREAS[area].compare(version)
    except Exception as exc:
        _log.warning("断了之后没对出 %s 存好了哪些文件：%s", area, exc)
        return None
    seen = (_path_in_machine(area, p) for p in [*diff["gone"], *diff["changed"]])   # gone：退回去会没有的，就是新增的
    return sorted(p for p in seen if p)


def _back_up(env: str, provider, cell: str) -> str | None:
    """重新起来，等到能用。成功是 None，否则是原因。"""
    if provider.local_resources:
        return cells.ensure_awake(env if env.startswith("fork-") else cells.VM)
    return provider.start(cell)


def _note(cut: bool, apart: bool, saved: list[str] | None, failed: str | None, seconds: float) -> str:
    """给模型看的说明，接在工具结果后面。"""
    head = ("[机器中途断了：这条命令没有正常收尾，系统没有替你重跑。" if cut else
            "[机器换过一台：上一台在两条命令之间断了，这条命令是在新起来的一台里跑的，之前开着的后台程序都没了。")
    if not apart:
        return head + "这一端的文件在机器自己的盘上：机器还在，文件就还在；机器被删了就没了。先看一眼文件还在不在、做到哪了，再接着做。]"
    if cut:
        head += f"机器还没有重新起来（{failed}），下一条命令会再试。" if failed else f"已经重新起来了（{seconds:.1f} 秒），挂回的是同一份文件。"
    if saved is None:
        found = "存好的文件都还在，但这次没对出是哪些，先用 list_files 看 /workspace。"
    elif not saved:
        found = "这一轮还没有文件存进去。"
    else:
        found = f"这一轮已经存好、现在还在的文件有 {len(saved)} 个：{'、'.join(saved[:SHOW])}{' 等' if len(saved) > SHOW else ''}。"
    return head + found + "接着做：先看这些文件和进度记录，断的那一刻正在写的那个可能只写了一半，要查一下；只补没做完的，不要从头来。]"


def carry_on(env: str, provider, cell: str, result: dict, what: str) -> dict:
    """命令的结果过一遍这里：机器没断过就原样放行；断过的，起机器、对文件、记一笔，把说明放进 result["recovery"]。"""
    cut = bool(result.pop(LOST, False))
    if not (result.pop(REPLACED, False) | cells.take_rescued() | cut):
        return result
    apart, t0, failed = provider.files_apart(cell), time.monotonic(), None
    if cut and apart:
        failed = _back_up(env, provider, cell)
        cells.take_rescued()   # 就是这一次，下一条命令不用再说一遍
    seconds = time.monotonic() - t0
    saved = saved_files(provider.files_area(cell)) if apart else None
    if apart and not cut and not saved:
        return result   # 这一轮还没做出东西，换了一台也没有要接着做的
    runctx.record_event("cut_off", env=env, during=cut, command=what[:300], apart=apart, error=failed,
                        saved=None if saved is None else len(saved), files=(saved or [])[:SHOW],
                        seconds=round(seconds, 1), sub_id=runctx.sub_id() or None)
    _log.warning("%s 的机器断过一次（%s），存好的文件：%s", env, "命令跑到一半" if cut else "两条命令之间",
                 "没对出来" if saved is None else len(saved))
    return {**result, "recovery": _note(cut, apart, saved, failed, seconds)}
