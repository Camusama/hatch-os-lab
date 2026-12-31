"""hatch-files 容器：把 HatchOS VM 的文件从 R2 挂到计算 VM 上的 /mnt/hatch-files/sandbox/{workspace,skills}，沙箱启动时再接过去。

两个文件夹各挂一份，不合成一份：沙箱接过去的得是挂载的最上层。接的要是里面某一层，rclone 换掉那一层的记录后，
沙箱手里就是没人管的旧的，外面再改它也看不到。
凭证是临时的，只能碰这一个目录，向文件服务（services/fileserver/r2api.py）要；沙箱够不着这个容器，拿不到它。
挂好了才算健康，沙箱等它健康了才启动；挂载程序死了就退出，由 Docker 拉起来重新挂。停之前先把没传完的传完。

不带参数是容器的主程序；带 ready | refresh | flush <最多等几秒>，是对两份挂载都做这件事（见 hatch_fs.py）。
"""
import json
import os
import signal
import subprocess
import sys
import time
import urllib.request

TOPS = ("workspace", "skills")
OUT = "/files/sandbox"          # 给沙箱的。底下垫一层内存盘：整台突然重启后它跟着没，不会留下空文件夹冒充
CREDENTIAL_S = 7 * 24 * 3600    # R2 最长就给这么久。每次重启都换一份新的，见 vm_local.py


def each(*argv):
    """对两份挂载同时跑 hatch_fs.py，→ 各自的输出。有一个不成就抛。"""
    running = [subprocess.Popen([sys.executable, "/app/hatch_fs.py", *(a.replace("{top}", top) for a in argv)],
                                env={**os.environ, "HATCH_FS_AT": f"/mounts/{top}"}, stdout=subprocess.PIPE, text=True) for top in TOPS]
    outs = [p.communicate()[0] for p in running]
    if any(p.returncode for p in running):
        raise SystemExit(1)
    return outs


def ask(what, *args):
    outs = each(what, *args)
    if what == "ready":
        print(min(map(int, outs)) if all(os.path.ismount(f"{OUT}/{top}") for top in TOPS) else 0)   # 沙箱那头也接上了才算
    elif what == "flush":
        print(json.dumps({key: sum(json.loads(o)[key] for o in outs) for key in ("left", "failed")}))


def credential() -> dict:
    req = urllib.request.Request(os.environ["FILES_URL"] + "/mount", data=json.dumps({"ttl_s": CREDENTIAL_S}).encode(),
                                 headers={"Content-Type": "application/json", "X-Home-Token": os.environ["HOME_API_TOKEN"]})
    with urllib.request.urlopen(req, timeout=20) as r:
        return json.loads(r.read())


def clear():
    """收回给沙箱的那几层。上次没收拾干净的也在外面那台 VM 上，不卸会叠起来。"""
    while subprocess.run(["umount", "-R", "-l", OUT], capture_output=True).returncode == 0:
        pass


def leave(*_):
    clear()
    try:
        each("release")   # 没传完的留在缓存盘里，下次挂上接着传
    finally:
        os._exit(0)


def main():
    signal.signal(signal.SIGTERM, leave)
    os.makedirs(OUT, exist_ok=True)
    clear()
    given = credential()
    for top in TOPS:
        with open(os.open(f"/run/hatch-given-{top}.json", os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600), "w") as f:
            json.dump({**given, "prefix": f"{given['prefix']}/{top}", "dir_cache_s": 30, "renew_s": 0}, f)
    each("mount", "/run/hatch-given-{top}.json")
    subprocess.run(["mount", "-t", "tmpfs", "-o", "size=64k,mode=755", "hatch-files", OUT], check=True)
    for top in TOPS:
        os.mkdir(f"{OUT}/{top}")
        subprocess.run(["mount", "--bind", f"/mounts/{top}", f"{OUT}/{top}"], check=True)
    print("[r2mount] 挂好了", flush=True)
    # 只数挂着的那两个：refresh、flush 用的也叫 rclone，来了又走
    while subprocess.run(["pgrep", "-fc", "^rclone mount "], capture_output=True, text=True).stdout.strip() == str(len(TOPS)):
        time.sleep(3)
    print("[r2mount] 挂载程序没了", flush=True)
    clear()
    sys.exit(1)


if __name__ == "__main__":
    ask(*sys.argv[1:]) if sys.argv[1:] else main()
