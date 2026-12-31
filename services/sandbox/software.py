"""装过的软件：记在账本里，换了一台机器就照着装回来。

Muse 的做法：机器随时可以换，apt 装的东西不留在系统盘上，装过什么记入账本，在新机器上重放。
账本放在工作文件夹里（.hatch/software.json），所以不开机器也能看，留底和恢复时也跟着文件一起走。
只记用户自己点名装的（apt 的 manual、pip 里镜像没有的），连带装上的依赖不记。
"""
import json
import os
import re
import subprocess
import sys
import threading

LEDGER = "/workspace/.hatch/software.json"
BASELINE = "/app/baseline.json"      # 镜像自带的，构建时记下
CACHE = "/var/cache/hatch"           # 下载过的安装包，换机器不用重新下
MENTIONS = re.compile(r"\b(apt|apt-get|aptitude|dpkg|pip3?|uv)\b")
NAMES = {"apt": re.compile(r"[a-z0-9][a-z0-9+.:-]*"),
         "pip": re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]*==[A-Za-z0-9.+!_-]+")}
KINDS = ("apt", "pip")
INSTALL_TIMEOUT_S = 600

_lock = threading.Lock()
_state = {"status": "ready", "missing": {}}   # ready | installing | failed
_checked = threading.Event()                  # 开机时账本对完了没有；对完之前不跑命令，也不改账本
CHECK_WAIT_S = 4


def _lines(*argv):
    done = subprocess.run(argv, capture_output=True, text=True, timeout=30, check=True)
    return {line.strip() for line in done.stdout.splitlines() if line.strip()}


def installed():
    return {"apt": _lines("apt-mark", "showmanual"),
            "pip": {p for p in _lines(sys.executable, "-m", "pip", "freeze", "--path", _site()) if "==" in p}}


def _site():
    import site
    return site.getsitepackages()[0]


def _read(path):
    try:
        with open(path, encoding="utf-8") as f:
            data = json.load(f)
        return {kind: {str(p) for p in data.get(kind, [])} for kind in KINDS}
    except FileNotFoundError:
        return {kind: set() for kind in KINDS}


def _write(path, packages):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", encoding="utf-8") as f:
        json.dump({kind: sorted(packages[kind]) for kind in KINDS}, f, ensure_ascii=False, indent=1)


def added(now, base):
    """用户自己装的 = 现在有的减去镜像自带的。"""
    return {kind: now[kind] - base[kind] for kind in KINDS}


def note(command):
    """命令里提到装软件的程序才查一遍，别的命令不多花这零点几秒。
    上次没装回来的继续留在账本里：不能因为这一次没装上，就当成用户不要了。"""
    if not MENTIONS.search(command):
        return
    with _lock:
        if _state["status"] == "installing":
            return
        mine = added(installed(), _read(BASELINE))
        for kind, names in _state["missing"].items():
            mine[kind] |= names
        if mine != _read(LEDGER):
            _write(LEDGER, mine)


def plan(ledger, mine):
    """账本里有、这台机器上没有的。名字不像包名的不装：账本是普通文件，谁都能改。"""
    return {kind: {n for n in ledger[kind] - mine[kind] if NAMES[kind].fullmatch(n)} for kind in KINDS}


def _install(missing):
    os.makedirs(f"{CACHE}/apt/partial", exist_ok=True)
    steps = []
    if missing["apt"]:
        steps += [["apt-get", "update", "-q"], ["apt-get", "install", "-yq", "--", *sorted(missing["apt"])]]
    if missing["pip"]:
        steps.append([sys.executable, "-m", "pip", "install", "-q", "--", *sorted(missing["pip"])])
    for argv in steps:
        done = subprocess.run(argv, capture_output=True, text=True, timeout=INSTALL_TIMEOUT_S)
        if done.returncode:
            raise RuntimeError(f"{argv[0]} 没装成：{(done.stderr or done.stdout)[-300:]}")


def replay():
    """开机时跑一次：对一遍账本，缺的装回来。没缺就什么都不做。"""
    try:
        missing = plan(_read(LEDGER), added(installed(), _read(BASELINE)))
        if not any(missing.values()):
            return
        _state.update(status="installing", missing=missing)
    finally:
        _checked.set()
    print(f"[software] 装回 {[*missing['apt'], *missing['pip']]}", flush=True)
    try:
        _install(missing)
        _state.update(status="ready", missing={})
        print("[software] 装好了", flush=True)
    except (RuntimeError, OSError, subprocess.SubprocessError) as exc:
        _state["status"] = "failed"
        print(f"[software] {exc}", flush=True)


def start():
    os.makedirs(f"{CACHE}/apt/partial", exist_ok=True)
    threading.Thread(target=_replay_safely, daemon=True).start()


def _replay_safely():
    try:
        replay()
    except (OSError, ValueError, subprocess.SubprocessError) as exc:   # 账本读不了、坏了：照实标，不拦着跑命令
        _state["status"] = "failed"
        print(f"[software] 账本对不了：{exc}", flush=True)


def wait_checked():
    """跑命令之前等账本对完，通常不到一秒；这样缺软件时能照实说，不会只回一句找不到命令。"""
    _checked.wait(CHECK_WAIT_S)


def describe():
    return {"status": _state["status"], "missing": sorted(n for names in _state["missing"].values() for n in names)}


def remark():
    """软件还没装全时，跟在命令结果后面说一声。"""
    now = describe()
    if now["status"] == "ready":
        return ""
    names = "、".join(now["missing"][:8]) or "账本"
    return (f"\n[新机器，正在把以前装过的软件装回来：{names}。找不到命令的话，过一会儿再试]" if now["status"] == "installing"
            else f"\n[以前装过的软件没能装回来：{names}。要用就重新装]")


if __name__ == "__main__" and sys.argv[1:] == ["baseline"]:
    _write(BASELINE, installed())
