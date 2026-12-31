"""看住家目录那块盘：它背后的进程死了，盘还挂着但读写全报错，自己不会好。
等远端存储连得上了就退出本进程，由 Docker 把容器重新拉起来，启动时会重新挂盘。
等的这段时间不退：沙箱自己的文件、排队中的写入都还能用。
"""
import glob
import os
import time
import urllib.error
import urllib.request

EVERY_S = 5


def served(proc="/proc"):
    """挂盘的进程还活着吗。不看 /sys/block/<设备>/pid：进程死了那个标记也还在。"""
    for stat in glob.glob(f"{proc}/[0-9]*/stat"):
        try:
            with open(stat) as f:
                name, state = f.read().split("(", 1)[1].rsplit(") ", 1)
        except (OSError, IndexError, ValueError):
            continue   # 读到一半进程没了
        if name == "nbdkit" and state[0] != "Z":
            return True
    return False


def broken(mount="/export/home", proc="/proc"):
    """盘还挂着、背后却没有进程。正常卸载是先卸盘再停进程，不会被当成坏了。"""
    return os.path.ismount(mount) and not served(proc)


def reachable():
    try:
        urllib.request.urlopen(os.environ["R2_ENDPOINT"], timeout=5).close()
    except urllib.error.HTTPError:
        pass   # 有回话就是连得上，没带凭据被拒是正常的
    except OSError:
        return False
    return True


def watch(leave=os._exit, sleep=time.sleep):
    told = False
    while True:
        sleep(EVERY_S)
        if not broken():
            continue
        if not told:
            print("[volume] 家目录的盘断了，等远端存储连得上就重新挂", flush=True)
            told = True
        if reachable():
            print("[volume] 重启容器，重新挂盘", flush=True)
            return leave(1)
