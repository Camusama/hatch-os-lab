"""「架构状态」面板里每一端工作文件夹的 ⓘ：文件存在哪、从哪挂到哪、除了存文件还有什么用、机器中途断了会怎样。

存储位置和挂载现查；说明文字是固定文案，改了实现要跟着改：services/fileserver/r2api.py、
services/r2mount/、file_points.py（自动留版本）、recovery.py（断了接着做）、quiet_turn.py（不唤醒机器的技能）。
"""
import json
import logging

from agent.api import arch_info
from agent.compute import machine
from integrations.hatchos import containers
from integrations.r2 import files_client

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


def _software() -> dict:
    """装过的软件的账本也在 R2，机器睡着照样看得到。格式见 services/sandbox/software.py。"""
    try:
        had = json.loads(files_client.sandbox.read("workspace/.hatch/software.json")["content"])
        names = [*had["apt"], *had["pip"]]
        now = f"现在记着 {len(names)} 样：{'、'.join(names)}。" if names else "现在账本是空的，还没装过别的。"
    except (files_client.FilesError, KeyError, ValueError) as exc:
        _log.info("软件账本没读到：%s", exc)
        now = "账本现在读不到，或者还没装过东西。"
    return {"title": "装过的软件", "lines": [
        "在 HatchOS VM 里用 apt、pip 装过什么，记在一份账本里，和文件一起存在 R2。", now,
        "换了新机器会照账本自动装回来，通常几秒到十几秒。自己编译的、用别的办法装的不在账上。",
        "npm 的全局工具、命令行的登录文件在它的家目录 ~ 里，那是虚拟机数据盘上的一块真磁盘：睡醒、换机器都在，但不在 R2，机器没开着看不到。"]}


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
            "开着的程序不在里面，断了就没了。"]},
        _software()],
        "paths": [{"label": "R2 里的位置", "value": files_client.sandbox.where()},
                  *(paths or [{"label": "挂载", "value": "机器没醒着，现在没有挂"}])]}


def _rented(name: str, area, back: str, gone: str) -> dict:
    """外部服务上的两端：接法是同一套（integrations/rented.py），只是机器不同。"""
    return {"parts": [
        {"title": "存在哪", "lines": [f"在 Cloudflare R2 的一个专用目录里，不在 {name} 的机器上，也不在这台 Mac 上。"]},
        {"title": "从哪挂到哪", "lines": [
            f"从 R2 直接挂到 {name} 机器里的 /workspace，用起来就是普通文件夹。E2B 和 Sprites 用的是同一套挂法。",
            "机器只拿到一份 12 小时就过期的临时凭证，只能碰这一个目录；R2 的主密钥不进机器。",
            "每条命令跑完，等改动都传到 R2 才算完；没传完会说。"]},
        _USES,
        _when_cut(back, "断的那一刻还没传到 R2 的内容会丢，通常是最后一两个文件，助手会先查它们。"),
        {"title": "做不到的", "lines": [gone]}],
        "paths": [{"label": "R2 里的位置", "value": area.where()},
                  {"label": "机器里的位置", "value": "/workspace"}]}


_FOLDERS = {
    "sandbox": _hatch,
    "microvm": lambda: _rented("E2B", files_client.microvm, "换一台全新的 E2B 机器，通常几秒，挂上同一个目录。",
                               "开着的程序和装过的软件包不在里面，换了机器就没了。"),
    "cloud": lambda: _rented("Sprites", files_client.cloud, "Sprites 把同一台机器叫醒，通常几秒，挂回同一个目录；机器被删了就另建一台。",
                             "开着的程序和装过的软件包不在里面：软件留在 Sprites 那台机器自己的盘上，睡了醒了都在，机器被删了才没。")}


def _folder(end: str) -> dict:
    try:
        return _FOLDERS[end]()
    except Exception as exc:
        _log.warning("查 %s 的存储说明失败：%s: %s", end, type(exc).__name__, exc)
        return {"error": "暂时查不到它存在哪"}


def folders() -> dict[str, dict]:
    return {end: _folder(end) for end in _FOLDERS}
