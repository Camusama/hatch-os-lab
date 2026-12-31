#!/usr/bin/env python3
"""把 R2 上的一个目录挂成普通文件夹（rclone）。两处在用：
  E2B、Sprites 的机器里    后台每次准备机器时把它写成 /usr/local/sbin/hatch-fs，挂成 /workspace
  计算 VM 里      hatch-files 容器（keeper.py）用它，工作文件夹和技能库各挂一份；沙箱自己拿不到凭证，也管不着挂载

hatch-fs ready | mount <凭证文件> | refresh | flush <最多等几秒> | release。只给 root 用。
ready 答挂载凭证什么时候到期，没挂着答 0。后台有好几个副本都会来，谁先挂上算谁的。"""
import fcntl
import glob
import json
import os
import pwd
import re
import subprocess
import sys
import time

WORK = os.environ.get("HATCH_FS_AT", "/workspace")
FOR_OTHERS = "HATCH_FS_AT" in os.environ   # 挂给别的容器用：用它的程序在别的容器里，这里看不见
OWN = "/" + os.path.basename(WORK) if FOR_OTHERS else ""
RUN, CACHE = "/run/hatch" + OWN, "/var/cache/hatch" + OWN
RCLONE = f"^rclone mount .* {WORK} "   # 认出管这个目录的那个进程
SOCK, CONF, UNTIL = f"{RUN}/rc.sock", f"{RUN}/rclone.conf", f"{RUN}/until"


def sh(*argv, **k):
    return subprocess.run(argv, capture_output=True, text=True, **k)


def mounted():
    with open("/proc/self/mounts") as f:   # 不用 ismount：挂载程序死了它也说没挂
        return any(line.split()[1] == WORK for line in f)


def good_until():
    if not mounted() or not os.path.exists(UNTIL) or sh("pgrep", "-f", RCLONE).returncode:   # 挂载程序死了，目录还会显示挂着
        return 0
    with open(UNTIL) as f:
        return int(f.read())


def rc(command, *args):
    r = sh("rclone", "rc", "--unix-socket", SOCK, command, *args)
    if r.returncode:
        raise SystemExit(f"rclone 没有应答：{r.stderr.strip()[-200:]}")
    return json.loads(r.stdout or "{}")


def in_use():
    """有程序开着文件的文件夹，连同上面每一层（相对 /workspace，根是空串）。"""
    found = {""}
    for fd in glob.glob("/proc/[0-9]*/fd/*"):
        try:
            path = os.readlink(fd)
        except OSError:   # 看的时候那个程序刚好结束或关掉了
            continue
        if path.startswith(WORK + "/"):
            parts = path[len(WORK) + 1:].split("/")[:-1]
            found.update("/".join(parts[:n]) for n in range(1, len(parts) + 1))
    return sorted(found)


def refresh():
    """外面改过文件：忘掉记着的目录和内容，下次重新要。正被用着的文件夹 rclone 不肯忘，那几层当场重新列。"""
    rc("vfs/forget")
    if FOR_OTHERS:
        rc("vfs/refresh", "recursive=true")   # 不知道哪些文件夹正被用着，就全部重新列；一次请求能列一千个
    for path in in_use():
        rc("vfs/refresh", *([f"dir={path}"] if path else []))   # 根要不带参数，写成 dir= 它不理
    with open("/proc/sys/vm/drop_caches", "w") as f:   # 内核自己也记着一份
        f.write("3")


def flush(limit):
    """等到没有要传的。→ 还剩几个。"""
    end = time.time() + limit
    while True:
        d = rc("vfs/stats")["diskCache"]
        left = d["uploadsInProgress"] + d["uploadsQueued"]
        if not left or time.time() > end:
            return {"left": left, "failed": d["erroredFiles"]}
        time.sleep(0.05)


def release(whatever=False):
    """放开目录：先停掉还在用它的程序，再等传完，再卸。传不完就不卸。
    whatever：凭证过期了换一份时用，没传完的留在缓存盘里，重新挂上接着传。"""
    if not mounted():
        return
    sh("fuser", "-k", "-TERM", "-m", WORK)
    time.sleep(0.3)
    sh("fuser", "-k", "-KILL", "-m", WORK)
    if not whatever and flush(60)["left"]:
        raise SystemExit("还有文件没传完，没有放开目录")
    if sh("umount", WORK).returncode:
        sh("umount", "-l", WORK)
    for _ in range(50):
        if sh("pgrep", "-f", RCLONE).returncode:
            return
        time.sleep(0.1)
    sh("pkill", "-KILL", "-f", RCLONE)


def lock_down():
    """E2B：命令用的账号不能变成 root，不然它读得到凭证，也能把目录卸掉。
    Sprites 是整机，装系统软件要 root，就不收：那份凭证本来也只能碰这一个目录、到点作废，历史版本它够不着。"""
    with open("/etc/sudoers") as f:
        lines = f.readlines()
    with open("/etc/sudoers", "w") as f:
        f.writelines(ln for ln in lines if not re.match(r"\s*(user|%sudo)\b", ln))
    sh("gpasswd", "-d", "user", "sudo")
    sh("passwd", "-l", "root")


def mount(path):
    with open(path) as f:
        c = json.load(f)
    os.unlink(path)
    who = c.get("user", "root")
    owner = pwd.getpwnam(who)
    if who == "user":
        lock_down()
    if good_until() - time.time() > c["renew_s"]:
        return
    release(whatever=True)
    with open(CONF, "w") as f:
        f.write("[r2]\ntype = s3\nprovider = Cloudflare\nregion = auto\nno_check_bucket = true\ndirectory_markers = true\n"
                + "".join(f"{k} = {c[k]}\n" for k in ("endpoint", "access_key_id", "secret_access_key", "session_token")))
    os.makedirs(WORK, exist_ok=True)
    os.chmod(WORK, 0o555)   # 没挂上时谁都写不进来
    if os.path.exists(SOCK):
        os.unlink(SOCK)
    subprocess.Popen(
        ["rclone", "mount", f"r2:{c['bucket']}/{c['prefix']}/", WORK, "--config", CONF, "--cache-dir", CACHE,
         "--allow-other", "--uid", str(owner.pw_uid), "--gid", str(owner.pw_gid), "--umask", "022", "--file-perms", "0755", "--links",
         "--vfs-cache-mode", "full", "--vfs-write-back", "200ms", "--vfs-handle-caching", "0s", "--vfs-cache-max-size", "4G",
         "--dir-cache-time", f"{c['dir_cache_s']}s", "--attr-timeout", "1s", "--transfers", "16",
         "--rc", "--rc-addr", f"unix://{SOCK}", "--rc-no-auth", "--log-file", "/var/log/hatch-rclone.log"],
        stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, start_new_session=True)
    for _ in range(100):
        if mounted():
            break
        time.sleep(0.1)
    else:
        raise SystemExit("没有挂上：" + sh("tail", "-c", "300", "/var/log/hatch-rclone.log").stdout)
    with open(UNTIL, "w") as f:
        f.write(str(c["expires_at"]))
    os.listdir(WORK)   # 真的列一次：凭证不对在这里就露出来
    if not FOR_OTHERS:
        sh("runuser", "-u", who, "--", "sh", "-c", "mkdir -p /workspace/.hatch-skills && ln -sfn /workspace/.hatch-skills ~/.hatch-skills")


os.makedirs(RUN, mode=0o700, exist_ok=True)
one_at_a_time = open(f"{RUN}/lock", "w")
what = sys.argv[1]
if what in ("mount", "release"):
    fcntl.flock(one_at_a_time, fcntl.LOCK_EX)
if what == "ready":
    print(good_until())
elif what == "mount":
    mount(sys.argv[2])
elif what == "refresh":
    refresh()
elif what == "flush":
    print(json.dumps(flush(float(sys.argv[2]))))
elif what == "release":
    release()
