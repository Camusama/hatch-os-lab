"""「架构状态」面板里每一端工作文件夹的 ⓘ：文件存在哪、从哪挂到哪、除了存文件还有什么用、机器中途断了会怎样。

存储位置现查；说明文字是固定文案，改了实现要跟着改：services/homedisk/home_disk.py（E2B 和 HatchOS VM 的 ~）、
recovery.py（断了接着做）、services/sandbox/software.py（HatchOS VM 里 apt 装过的软件）。
"""
import logging

from integrations.r2 import disk_client

_log = logging.getLogger(__name__)

def _when_cut(back: str, limit: str) -> dict:
    return {"title": "例子：一个长任务改了很多文件，中途机器断了", "ordered": True, "lines": [
        "助手分批做，每做完一批就存成文件，并在 progress.md 里记下做到哪。",
        "机器断了：正在跑的那条命令停在半路，系统不会替你偷偷重跑。",
        back,
        "系统对出这一轮已经存好的文件，列给助手。",
        "助手从断的地方接着做，做完的不重做。面板上会写明断过一次、保住了几个文件。",
        limit]}


_LOOK = "看和改：在设置的「文件和技能」里，或直接在对话里说。文件在机器里，所以会先叫醒它，通常几秒。"
_APART = "助手的人设和记忆不在这里，在「你的文件」，不用开机器就能看和改；机器里的命令看不到它们。"
_BACK = "没有每轮自动记的版本。动大手术之前先留个底：对助手说「先留个底」，改坏了说「退回去」。"


def _on_r2_disk(disk: disk_client.DiskClient, home: str, apart: str, back: str, cannot: list[str]) -> dict:
    """home：机器里 ~ 在哪。apart：凭证和挂载归谁。back：断了怎么回来。cannot：这一端特有的做不到。"""
    now = disk.look()
    return {"parts": [
        {"title": "存在哪", "lines": [
            "整个家目录 ~ 是 Cloudflare R2 上的一块盘，机器是消耗品：停了、坏了、换了，新的一台接上同一个 ~，接着用。",
            "所以装在 ~ 里的工具、命令行的登录、工作文件都留得住。"]},
        {"title": "从哪挂到哪", "lines": [
            "用 JuiceFS 把 R2 挂成真的磁盘：权限、软硬链接、文件锁都和普通 Linux 一样。/workspace 就是 ~/workspace，/skills 就是 ~/skills。",
            "写的时候先落机器盘，后台马上往 R2 传；每条命令跑完会等传完，没传完会说。",
            apart,
            "同一时刻只许挂在一台机器上，免得两台抢着写。E2B 和 HatchOS VM 各有各的盘。"]},
        {"title": "怎么看、怎么退回", "lines": [_LOOK, _BACK, _APART]},
        _when_cut(back, "断的那一刻正在写、还没传到 R2 的会丢，通常是最后一两秒，助手会先查。"),
        {"title": "做不到的", "lines": [
            "文件切成小块存，直接去 R2 看不到一个个文件。", *cannot]}],
        "paths": [{"label": "R2 里的位置", "value": f"{now['volume']} /（第 {now['generation']} 台机器在用）"},
                  {"label": "机器里的位置", "value": f"~，也就是 {home}"}]}


def _microvm() -> dict:
    return _on_r2_disk(
        disk_client.e2b_home, "/home/user", "机器只拿到一份 24 小时就过期的临时凭证，只能碰这一块盘；R2 的主密钥不进机器。",
        "换一台全新的 E2B 机器，通常不到十秒，接上同一个 ~。",
        ["用 apt 装到系统里的不在 ~ 里，换了机器就没了。",
         "开着的程序不在里面，换了机器就没了；要每次自动起的，写进 ~/startup.sh。",
         "停了几个小时的机器不再用，下次直接换新的。"])


def _hatchos() -> dict:
    return _on_r2_disk(
        disk_client.hatchos_home, "/root",
        "挂载由旁边一个单独的容器 hatch-home 做，24 小时就过期的临时凭证只在它那里；跑命令的那间看不到凭证，R2 的主密钥不进虚拟机。",
        "沙箱重新拉起来，通常一两秒，接上同一个 ~。",
        ["用 apt 装到系统里的不在 ~ 里，但记在一份账本上，换了新机器会照账自动装回来。自己编译装进系统的不在账上。",
         "开着的程序不在里面，断了就没了。", "Mac 断网时，还没取到这台虚拟机上的文件读不了。"])


def _on_its_own_disk() -> dict:
    return {"parts": [
        {"title": "存在哪", "lines": [
            "在 Sprites 那台机器自己的盘上。这块盘由 Sprites 保证持久：睡了、醒了，文件、软件、登录都在。",
            "和 E2B 的差别：盘和机器是一体的，拔不下来。机器被删了，盘也没了。"]},
        {"title": "怎么看、怎么退回", "lines": [_LOOK, _BACK + "留底是整块盘一起，连装过的软件也退回去。", _APART]},
        _when_cut("Sprites 把同一台机器叫醒，通常一两秒，文件原样还在。", "机器被整个删掉的话，文件就没了，助手会照实说。"),
        {"title": "做不到的", "lines": ["开着的程序睡久了会停。", "机器没开着时看不了文件。"]}],
        "paths": [{"label": "机器里的位置", "value": "/workspace，就是 ~/workspace"}]}


def _hatchos_outside() -> dict:
    return {"parts": [
        {"title": "存在哪", "lines": [
            "在装着整套 HatchOS 的那台 Sprites 机器自己的盘上，挂成里面那间沙箱的 ~。平台保证这块盘持久：睡了、醒了、整台冷启动，都在。",
            "保险柜、数据库、记忆索引也在这块盘上，各在各的容器里，沙箱看不到。"]},
        {"title": "你的笔记怎么办", "lines": [
            "笔记还在 R2，只有一份。这台机器要给它们建索引，所以拿了一份只能读、只看得到笔记那个文件夹、12 小时就作废的临时凭证。",
            "凭证只有读笔记的那一间看得到。沙箱里的命令看不到凭证，也连不上那一间；R2 的主密钥不进这台机器。"]},
        {"title": "怎么看、怎么退回", "lines": [_LOOK, _BACK + "留底是整台机器一起，连保险柜和数据库也退回去。"]},
        _when_cut("Sprites 把同一台机器叫醒，里面各间自己起来，通常几秒，文件原样还在。", "机器被整个删掉的话，文件就没了，助手会照实说。"),
        {"title": "做不到的", "lines": ["不能复制一台。", "机器没开着时看不了文件。"]}],
        "paths": [{"label": "沙箱里的位置", "value": "/workspace，就是 ~/workspace"},
                  {"label": "那台机器上的位置", "value": "/mnt/hatch-home/live/home"}]}


_FOLDERS = {
    "sandbox": _hatchos,
    "microvm": _microvm,
    "cloud": _on_its_own_disk,
    "hatch_cloud": _hatchos_outside}


def _folder(end: str) -> dict:
    try:
        return _FOLDERS[end]()
    except Exception as exc:
        _log.warning("查 %s 的存储说明失败：%s: %s", end, type(exc).__name__, exc)
        return {"error": "暂时查不到它存在哪"}


def folders() -> dict[str, dict]:
    return {end: _folder(end) for end in _FOLDERS}
