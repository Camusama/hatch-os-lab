"""「架构状态」面板里每一端工作文件夹的 ⓘ：文件存在哪、从哪挂到哪、除了存文件还有什么用、机器中途断了会怎样。

存储位置和挂载现查；说明文字是固定文案，改了实现要跟着改：services/fileserver/r2api.py、
services/r2mount/、file_points.py（自动留版本）、recovery.py（断了接着做）、quiet_turn.py（不唤醒机器的技能）。
"""
import logging

from agent.api import arch_info
from agent.clients import containers
from agent.compute import machine
from agent.storage import files_client

_log = logging.getLogger(__name__)

_USES = {"title": "除了存文件，它还有什么用", "lines": [
    "机器断了能接着做：存进去的文件不跟着机器没，新起来的机器挂回同一份，助手只补没做完的。",
    "不开机器也能看、能改：在设置的「文件和技能」里，或直接在对话里说。",
    "不唤醒机器的技能直接读它：输入框打「/」，上面那一组就是。",
    "改坏了能退回：每轮对话第一次动文件之前，自动记一版。",
    "助手的人设和记忆也在固定存储里，但单独放，机器里的命令看不到。"]}


def _when_cut(back: str, limit: str) -> dict:
    return {"title": "例子：一个长任务改了很多文件，中途机器断了", "ordered": True, "lines": [
        "助手分批做，每做完一批就存成文件，并在 progress.md 里记下做到哪。",
        "机器断了：正在跑的那条命令停在半路，系统不会替你偷偷重跑。",
        back,
        "系统对照动手前记的那一版，列出已经存好的文件，交给助手。",
        "助手从断的地方接着做，做完的不重做。面板上会写明断过一次、保住了几个文件。",
        limit]}


def _hatch() -> dict:
    mounts = []
    if machine.state() == "awake" and containers.inspect_all()["sandbox"]["running"]:   # 睡着就不看，不为看说明叫醒它
        live = arch_info.parse_live(containers.read_live("hatch-sandbox", arch_info.LIVE))
        mounts = [m for m in live["mounts"] if m[1] in ("/workspace", "/skills")]
    paths = [{"label": f"现在挂着的 {m[1]}", "value": f"{m[0]} → hatch-sandbox:{m[1]}（{m[2]}）"} for m in mounts]
    return {"parts": [
        {"title": "存在哪", "lines": [
            "在 Cloudflare R2 的一个专用目录里，不在 HatchOS VM 里，也不在这台 Mac 上：虚拟机睡了、坏了、删了都碰不到它。"]},
        {"title": "从哪挂到哪", "lines": [
            "从 R2 直接挂到 HatchOS VM 里的 /workspace 和 /skills，用起来就是普通文件夹。",
            "挂载由旁边一个单独的容器做，它只有一份 7 天就过期的临时凭证，只能碰这一个目录；命令看不到这份凭证，R2 的主密钥不进虚拟机。",
            "每条命令跑完，等改动都传到 R2 才算完；没传完会说。" + ("" if mounts else "它现在没醒着，所以没有挂着；文件照样能看、能改。")]},
        _USES,
        _when_cut("HatchOS VM 重新拉起来，通常一两秒，挂回同一个 /workspace。", "断的那一刻正在写的那个文件可能只有一半，助手会先查它；还没传到 R2 的，这台虚拟机回来后接着传。"),
        {"title": "做不到的", "lines": [
            "Mac 断网时，已经传上去的文件看不了也改不了，要等连上。",
            "一次改名、删除成百上千个小文件会慢：每一个都要跟 R2 说一声。",
            "开着的程序和装过的软件包不在里面，断了就没了。"]}],
        "paths": [{"label": "R2 里的位置", "value": files_client.sandbox.where()},
                  *(paths or [{"label": "挂载", "value": "机器没醒着，现在没有挂"}])]}


def _e2b() -> dict:
    return {"parts": [
        {"title": "存在哪", "lines": ["在 Cloudflare R2 的一个专用目录里，不在 E2B 的机器上，也不在这台 Mac 上。"]},
        {"title": "从哪挂到哪", "lines": [
            "从 R2 直接挂到 E2B 机器里的 /workspace，用起来就是普通文件夹。",
            "机器只拿到一份 12 小时就过期的临时凭证，只能碰这一个目录；R2 的主密钥不进机器。",
            "每条命令跑完，等改动都传到 R2 才算完；没传完会说。"]},
        _USES,
        _when_cut("换一台全新的 E2B 机器，通常几秒，挂上同一个目录。", "断的那一刻还没传到 R2 的内容会丢，通常是最后一两个文件，助手会先查它们。"),
        {"title": "做不到的", "lines": ["开着的程序和装过的软件包不在里面，换了机器就没了。"]}],
        "paths": [{"label": "R2 里的位置", "value": files_client.microvm.where()},
                  {"label": "机器里的位置", "value": "/workspace"}]}


def _own_disk(where: str, path: str, cut: list[str]) -> dict:
    return {"parts": [
        {"title": "存在哪", "lines": [where, "不在固定存储里，也没有从别处挂载。"]},
        {"title": "所以这几件事做不到", "lines": [
            "机器不开着，就看不到也改不了这里的文件；「不唤醒机器」的技能也读不到它们。",
            "不会自动记版本。"]},
        {"title": "中途断了会怎样", "lines": cut},
        {"title": "想要断了也保得住", "lines": ["在上面换到 HatchOS VM 或 E2B，它们的文件在固定存储里。",
                                       "人设、记忆和「你的文件」不受影响：它们一直在固定存储里，换到哪一端都带着。"]}],
        "paths": [{"label": "位置", "value": path}]}


_FOLDERS = {
    "sandbox": _hatch, "microvm": _e2b,
    "cloud": lambda: _own_disk("在 Sprites 那台机器自己的盘上。", "Sprites 机器里的 /workspace", [
        "机器只是睡了、重启了、连接断了：文件还在它的盘上，助手会先看做到哪了再接着做。", "机器被删了：文件跟着没。"]),
    "host": lambda: _own_disk("在你这台 Mac 自己的硬盘上。", "/Users/Shared/hatch-workspace", [
        "连接断了或 Mac 重启了：文件还在硬盘上，重新连上后助手先看做到哪了再接着做，每条新命令照样要你批。", "硬盘坏了：文件跟着没。"])}


def _folder(end: str) -> dict:
    try:
        return _FOLDERS[end]()
    except Exception as exc:
        _log.warning("查 %s 的存储说明失败：%s: %s", end, type(exc).__name__, exc)
        return {"error": "暂时查不到它存在哪"}


def folders() -> dict[str, dict]:
    return {end: _folder(end) for end in _FOLDERS}
