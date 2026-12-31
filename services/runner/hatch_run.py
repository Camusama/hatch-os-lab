#!/usr/bin/env -S python3 -I
"""在租来的机器（E2B、Sprites）里跑一条命令，并替它记着：说过什么、跑没跑完。
连接断了命令照跑，再连上来能从断的地方接着听；也能按编号停掉。后台每次准备机器时把它放进去。

  hatch-run go   <编号> <最多几秒> <命令…>            跑起来，一直说到它结束。同一个编号只会跑一次
  hatch-run hear <编号> <stdout 听到哪> <stderr 听到哪>   接着听
  hatch-run stop <编号>                               停掉它和它起的程序；还没跑起来的，以后也不会跑

每行一个 JSON：{"out"|"err": 说的话, "at": 听到第几个字节}，最后一行 {"end": 怎么结束的, "code": 退出码, "cut": 有没有丢掉的输出}。
end：exit 自己结束，timeout 到时限，stopped 被停，unknown 没有这个编号，lost 替它记着的程序没了，结果不明。

和 HatchOS VM 里的 services/sandbox/runner.py 是同样的规矩：时限、停止都连它起的程序一起停；自己结束的，留在后台的程序不动。"""
import codecs
import fcntl
import json
import os
import selectors
import shutil
import signal
import subprocess
import sys
import time

RUNS = os.environ.get("HATCH_RUNS", "/tmp/hatch-runs")
KEEP = 256 * 1024      # 每一路最多记多少字节
TAIL_S = 0.5           # 命令结束了、后台程序还占着输出时，最多再等这么久
GRACE_S = 2            # 先客气地停，过这么久还在就强停
FORGET_S = 24 * 3600


def place(run_id):
    return os.path.join(RUNS, run_id)


def claim(run_id):
    """占下这个编号；已经有了是 False。"""
    os.makedirs(RUNS, mode=0o700, exist_ok=True)
    try:
        os.mkdir(place(run_id), 0o700)
        return True
    except FileExistsError:
        return False


def write_end(here, **end):
    with open(f"{here}/end.new", "w") as f:
        json.dump(end, f)
    os.rename(f"{here}/end.new", f"{here}/end")


def forget_old():
    for name in os.listdir(RUNS):
        if time.time() - os.stat(place(name)).st_mtime > FORGET_S:
            shutil.rmtree(place(name), ignore_errors=True)


# ---------- 替命令记着的那个程序 ----------

def start(run_id, limit, argv):
    """另起一个程序去跑，不随这次连接一起结束。锁由它一直拿着：锁松了又没写结局，就是它没了。"""
    here = place(run_id)
    lock = os.open(f"{here}/lock", os.O_CREAT | os.O_RDWR, 0o600)
    fcntl.flock(lock, fcntl.LOCK_EX)
    if os.fork():
        os.close(lock)
        return
    os.setsid()
    nothing = os.open(os.devnull, os.O_RDWR)
    for fd in (0, 1, 2):
        os.dup2(nothing, fd)
    try:
        watch(here, limit, argv)
    finally:
        os._exit(0)


def watch(here, limit, argv):
    began, why, ended = time.monotonic(), "exit", None
    proc = subprocess.Popen(argv, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                            start_new_session=True)
    listening = selectors.DefaultSelector()
    room = {}
    for name, pipe in (("out", proc.stdout), ("err", proc.stderr)):
        listening.register(pipe, selectors.EVENT_READ, open(f"{here}/{name}", "ab", buffering=0))
        room[name] = KEEP
    cut = False
    while listening.get_map() and (ended is None or time.monotonic() - ended < TAIL_S) or proc.poll() is None:
        cut |= take(listening, room)
        if ended is None and proc.poll() is None and why == "exit":
            why = "stopped" if os.path.exists(f"{here}/stop") else "timeout" if time.monotonic() - began > limit else why
            if why != "exit":
                stop_all(proc)
        if ended is None and proc.poll() is not None:
            ended = time.monotonic()
    write_end(here, end=why, code=proc.returncode if why == "exit" else None, cut=cut)
    while listening.get_map():   # 留在后台的程序还在说话：替它收着，不然它一开口就会被系统停掉
        take(listening, room)


def take(listening, room):
    """收一次输出。记满了的扔掉，返回有没有扔。"""
    dropped = False
    if not listening.get_map():
        time.sleep(0.02)
    for key, _ in listening.select(0.1):
        name = os.path.basename(key.data.name)
        said = os.read(key.fd, 65536)
        if not said:
            listening.unregister(key.fileobj)
            continue
        key.data.write(said[:room[name]])
        dropped |= len(said) > room[name]
        room[name] -= min(len(said), room[name])
    return dropped


def stop_all(proc):
    """这条命令和它起的程序同在一组，一起停。"""
    for sign in (signal.SIGTERM, signal.SIGKILL):
        until = time.monotonic() + GRACE_S
        try:
            os.killpg(proc.pid, sign)
            while sign == signal.SIGTERM and time.monotonic() < until:
                proc.poll()   # 收走已经结束的，不然它还算在组里
                os.killpg(proc.pid, 0)
                time.sleep(0.05)
        except (ProcessLookupError, PermissionError):   # 一个都不剩了
            break
    proc.wait()


# ---------- 来听的 ----------

def say(**line):
    print(json.dumps(line, ensure_ascii=False), flush=True)


def ending(here):
    """怎么结束的；还在跑是 None。"""
    try:
        with open(f"{here}/end") as f:
            return json.load(f)
    except FileNotFoundError:
        return None


def nobody_watching(here):
    try:
        with open(f"{here}/lock") as f:
            fcntl.flock(f, fcntl.LOCK_EX | fcntl.LOCK_NB)
        return ending(here) is None
    except BlockingIOError:
        return False
    except FileNotFoundError:   # 刚占下编号，还没来得及上锁
        return time.time() - os.stat(here).st_mtime > 5


def hear(run_id, at):
    """从 at 起把它说的都说一遍，直到它结束。"""
    here, pause = place(run_id), 0.02
    if not os.path.isdir(here):
        return say(end="unknown")
    while True:
        end = ending(here)   # 先看结束没有，再读输出，才不会漏掉最后几句
        more = [tell_more(here, name, at, bool(end)) for name in ("out", "err")]
        if end:
            return say(**end)
        if not any(more) and nobody_watching(here):
            return say(end="lost")
        pause = 0.1 if any(more) else min(pause * 1.5, 0.2)   # 说个不停的，一秒也只转述十来次
        time.sleep(pause)


def tell_more(here, name, at, last):
    """说一段新的。半个字先不说，留到下次。"""
    try:
        with open(f"{here}/{name}", "rb") as f:
            f.seek(at[name])
            new = f.read(65536 if not last else -1)
    except FileNotFoundError:
        return False
    reader = codecs.getincrementaldecoder("utf-8")("replace")
    text = reader.decode(new, final=last)
    at[name] += len(new) - len(reader.getstate()[0])
    if text:
        say(**{name: text, "at": at[name]})
    return bool(text)


def stop(run_id):
    here = place(run_id)
    if claim(run_id):   # 还没跑起来：占下编号，它就不会再跑
        write_end(here, end="stopped", code=None, cut=False)
    elif not ending(here):
        with open(f"{here}/stop", "w"):
            pass
    until = time.monotonic() + GRACE_S + 3
    while not ending(here) and not nobody_watching(here) and time.monotonic() < until:
        time.sleep(0.05)
    say(**(ending(here) or {"end": "lost"}))


def main(what, run_id, *rest):
    if what == "go":
        if claim(run_id):
            forget_old()
            start(run_id, float(rest[0]), rest[1:])
        hear(run_id, {"out": 0, "err": 0})
    elif what == "hear":
        hear(run_id, {"out": int(rest[0]), "err": int(rest[1])})
    elif what == "stop":
        stop(run_id)


if __name__ == "__main__":
    main(*sys.argv[1:])
