#!/usr/bin/env python3
"""用 root 跑：把 JuiceFS 挂成家目录 ~，并把它的元数据一版一版发布到 R2。
在 E2B 的机器里，和 HatchOS VM 专门管盘的那个容器（keeper.sh）里，用的是同一份。
后台准备机器时把它放进去（integrations/home_disk.py）；照 tanstack-sandbox-lab 里跑通的 juicefs.py 改的。

文件内容切成块放 R2；元数据（文件名、权限、哪个文件由哪些块组成）在机器盘上的一个 SQLite 里。
写进去的块先落机器盘，再在后台上传，所以快。危险也在这里：元数据要是先到了 R2、机器这时没了，
它就指着从来没传上去的块，文件就坏了。所以每一版都按这个顺序来，不能改：
    1. 给元数据拍一张快照   2. 等快照用到的块都传完   3. 才把快照传上去
这样 R2 上每一版都是完整的。机器突然没了，丢的是最近几秒的改动，留下的都是好的。

  attach < 设置     换到这台机器：取回最新一版，挂上，马上发布这台自己的第一版
  status            挂着哪块盘、第几代、凭证到什么时候、好不好；没挂是 null
  up                该在的都起来，已经在的不动
  renew < 凭证      换一份没过期的凭证，不用重新挂
  publish <秒>      发布现在的样子，最多等这么久 → {"left": 还有几块没传完}
  rest              发布现在的样子，卸下来，机器盘上的留着，下次 up 接着用
  detach            发布最后一版，卸下来，机器里不留东西。用着家目录的程序会停
  save <编号> <说明> / saves / restore <编号>    留底：在盘里另存一份，只多记元数据，不重传内容
"""
import fcntl
import glob
import gzip
import hashlib
import hmac
import http.client
import json
import os
import shutil
import signal
import sqlite3
import subprocess
import sys
import time
from datetime import datetime, timezone
from urllib.parse import quote, urlsplit

LAB = "/opt/hatch"
ROOT = f"{LAB}/home"
JUICEFS = "/usr/local/bin/juicefs"
DB, META = f"{ROOT}/meta.db", f"sqlite3://{ROOT}/meta.db"
# 整块盘挂在这里，家目录是它里面的 home 文件夹，再绑到 ~。不能直接把盘挂成 ~：JuiceFS 在最上层占了 .config 等几个名字，登录文件大多在 ~/.config
VOLUME = f"{ROOT}/volume"
HOME, SAVES = f"{VOLUME}/home", f"{VOLUME}/saves"
CONFIG, LAST = f"{ROOT}/config.json", f"{ROOT}/last.json"
KEEP = 5               # 这一代最多留几版元数据
TRASH_DAYS = 2         # 删掉的块多留两天：比凭证的期限长，失联的旧机器删不到新机器要用的
WARM_MAX = 3 << 30     # 盘里的东西不到这么多，就趁早在后台全取到机器盘上


def load(path, default=None):
    try:
        with open(path) as file:
            return json.load(file)
    except FileNotFoundError:
        return default


def store(path, value):
    with open(f"{path}.new", "w", opener=lambda p, flags: os.open(p, flags, 0o600)) as file:
        json.dump(value, file)
    os.replace(f"{path}.new", path)


def run(*command, **options):
    done = subprocess.run(command, capture_output=True, text=True, **options)
    if done.returncode:
        raise RuntimeError(f"{' '.join(command[:2])}：{(done.stderr or done.stdout).strip()[-400:]}")
    return done.stdout


def quietly(*command):
    return subprocess.run(command, stdin=subprocess.DEVNULL, capture_output=True).returncode


# ---------- R2：S3 的签名 V4。只用得到三个动作，不为它装一个包 ----------

def signed(config, method, key, body):
    url = urlsplit(config["endpoint"])
    path = quote(f"/{config['bucket']}/{config['volume']}/{key}")
    now = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    digest = hashlib.sha256(body).hexdigest()
    headers = {"host": url.netloc, "x-amz-content-sha256": digest, "x-amz-date": now, "x-amz-security-token": config["session_token"]}
    names = ";".join(sorted(headers))
    request = "\n".join([method, path, "", *(f"{name}:{headers[name]}" for name in sorted(headers)), "", names, digest])
    scope = f"{now[:8]}/auto/s3/aws4_request"
    secret = f"AWS4{config['secret_access_key']}".encode()
    for part in scope.split("/"):
        secret = hmac.new(secret, part.encode(), hashlib.sha256).digest()
    text = "\n".join(["AWS4-HMAC-SHA256", now, scope, hashlib.sha256(request.encode()).hexdigest()])
    signature = hmac.new(secret, text.encode(), hashlib.sha256).hexdigest()
    headers["authorization"] = f"AWS4-HMAC-SHA256 Credential={config['access_key_id']}/{scope}, SignedHeaders={names}, Signature={signature}"
    return url.netloc, path, headers


def s3(config, method, key, body=b""):
    error = ""
    for attempt in range(4):
        host, path, headers = signed(config, method, key, body)
        try:
            connection = http.client.HTTPSConnection(host, timeout=60)
            connection.request(method, path, body or None, headers)
            response = connection.getresponse()
            data = response.read()
            if response.status < 300:
                return data
            error = f"R2 {method} {key} 失败（{response.status}）{data[:200].decode(errors='replace')}"
            if response.status < 500 and response.status != 429:
                break
        except OSError as problem:
            error = f"R2 {method} {key} 失败（{problem}）"
        time.sleep(2 ** attempt / 2)
    raise RuntimeError(error)


# ---------- 发布元数据 ----------

def signature(db):
    """家目录变没变。JuiceFS 每隔十几秒的心跳也写库，那不算"""
    counters = db.execute("SELECT name, value FROM jfs_counter WHERE name IN ('nextChunk', 'usedSpace', 'totalInodes') ORDER BY name").fetchall()
    return json.loads(json.dumps([counters, db.execute("SELECT count(*), max(ctime * 1000 + ctimensec), total(ctime) FROM jfs_node").fetchone()]))


def snapshot():
    """→ (快照文件, 它的样子)"""
    path = f"{ROOT}/snapshot.db"
    for leftover in glob.glob(f"{path}*"):
        os.remove(leftover)
    source, copy = sqlite3.connect(DB, timeout=30), sqlite3.connect(path)
    source.backup(copy)
    source.close()
    now = signature(copy)
    copy.close()
    return path, now


def waiting():
    """已经写了、还在等上传的块。"""
    return [p for p in glob.glob(f"{ROOT}/cache/*/rawstaging/**", recursive=True) if os.path.isfile(p) and not p.endswith(".tmp")]


def publish(wait_s=1500, force=False):
    """→ 还差几块没传完，0 = 现在的样子已经都在 R2。没等完的不发布，后台那个循环会接着来。"""
    until = time.time() + wait_s
    with open(f"{ROOT}/publish.lock", "w") as lock:
        while True:
            try:
                fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
                break
            except BlockingIOError:   # 后台那个循环正在发布
                if time.time() > until:
                    return len(waiting()) or 1
                time.sleep(0.05)
        config, last = load(CONFIG), load(LAST, {"number": 0, "signature": None})
        path, now = snapshot()
        if now == last["signature"] and not force:
            return 0
        left = waiting()   # 拍下时已经在等的。后来的不用等，它们属于下一版
        while left := [p for p in left if os.path.exists(p)]:
            if time.time() > until:
                return len(left)
            time.sleep(0.05)
        with open(path, "rb") as file:
            data = gzip.compress(file.read(), 1)
        number, where = last["number"] + 1, f"checkpoints/{config['generation']:08d}"
        s3(config, "PUT", f"{where}/{number:08d}.db.gz", data)
        store(LAST, {"number": number, "signature": now, "at": time.time()})
        if number > KEEP:
            s3(config, "DELETE", f"{where}/{number - KEEP:08d}.db.gz")
        return 0


def loop():
    """一直看着：有改动就发布。"""
    try:
        empty_trash()
    except (OSError, ValueError) as error:
        print("回收站没清", error, flush=True)
    watch, version = None, None
    while True:
        started = time.time()
        try:
            watch = watch or sqlite3.connect(DB, timeout=30)
            now = watch.execute("PRAGMA data_version").fetchone()[0]
            if now != version and publish() == 0:
                version = now
        except Exception as error:   # 断网之类的，下一轮再来
            print(datetime.now().isoformat(timespec="seconds"), error, flush=True)
        time.sleep(max(1, 2 * (time.time() - started)))   # 文件多了，拍一张要久一点，就隔久一点


def empty_trash():
    """JuiceFS 自己要连开一小时才清一次回收站，机器常常开不了那么久"""
    trash = f"{VOLUME}/.trash"
    for name in os.listdir(trash):
        if time.time() - datetime.strptime(name, "%Y-%m-%d-%H").replace(tzinfo=timezone.utc).timestamp() > (TRASH_DAYS * 24 + 1) * 3600:
            shutil.rmtree(f"{trash}/{name}", ignore_errors=True)


# ---------- 挂上、卸下 ----------

def mounted(at):
    with open("/proc/self/mounts") as file:
        found = [line.split()[2] for line in file if line.split()[1] == at]
    try:
        os.statvfs(at)   # 每次都要问挂载程序，它死了这里会报错；os.stat 会读到系统记着的旧答案
    except OSError:
        return False
    return bool(found) and found[-1] == "fuse.juicefs"


def unmount(at):
    while quietly("umount", "-l", at) == 0:
        pass


def looping():
    try:
        with open(f"{ROOT}/loop.pid") as file, open(f"/proc/{int(file.read())}/cmdline") as command:
            return "loop" in command.read()
    except (OSError, ValueError):
        return False


def up():
    at = load(CONFIG)["mountpoint"]
    if not mounted(at):
        unmount(at)
        unmount(VOLUME)
        os.makedirs(VOLUME, exist_ok=True)
        run(JUICEFS, "mount", "-d", "--writeback", "--cache-dir", f"{ROOT}/cache", "--cache-size", "4G", "--buffer-size", "64M",
            "--attr-cache", "60", "--entry-cache", "60", "--dir-entry-cache", "60", "--max-uploads", "150",
            "--backup-meta", "0", "--no-usage-report", "--log", f"{LAB}/juicefs.log", "-o", "allow_other", META, VOLUME,
            stdin=subprocess.DEVNULL)
        if mounted(VOLUME):
            os.makedirs(HOME, exist_ok=True)
            os.makedirs(at, exist_ok=True)
            quietly("chattr", "+i", at)   # 没挂上时写不进东西，不会有文件悄悄留在机器盘上
            run("mount", "--bind", HOME, at)
        if not mounted(at):
            raise RuntimeError("JuiceFS 没挂上")
    if not looping():
        with open(f"{LAB}/publish.log", "a") as log:
            watcher = subprocess.Popen([sys.executable, __file__, "loop"], stdin=subprocess.DEVNULL, stdout=log, stderr=log,
                                       start_new_session=True, cwd="/")
        with open(f"{ROOT}/loop.pid", "w") as file:
            file.write(str(watcher.pid))


def use_key(config):
    """写进 JuiceFS 的设置里，正在跑的挂载十几秒内会自己换上"""
    run(JUICEFS, "config", META, "--yes", "--access-key", config["access_key_id"], "--secret-key", config["secret_access_key"],
        "--session-token", config["session_token"])


def take_over(config):
    """取回上一台发布的最新一版元数据，改成由这台接着写。"""
    with open(DB, "wb") as file:
        file.write(gzip.decompress(s3(config, "GET", config["checkpoint"])))
    db = sqlite3.connect(DB)
    with db:
        # 上一台可能还传过几块没来得及发布的，块的编号跳过去，两台不会写到同一个名字上
        db.execute("UPDATE jfs_counter SET value = value + 1000000 WHERE name = 'nextChunk'")
        db.execute("DELETE FROM jfs_flock")   # 上一台机器上的锁和会话都不作数了
        db.execute("DELETE FROM jfs_plock")
        db.execute("UPDATE jfs_session2 SET expire = 1")
    db.close()
    use_key(config)


def attach(config):
    now = load(CONFIG)
    if now and now["generation"] >= config["generation"]:   # 别的副本刚挂好，或者上次挂到一半断了
        up()
        return settle_in(config)
    if now:
        detach()
    unmount(config["mountpoint"])   # 上次可能断在半路
    unmount(VOLUME)
    shutil.rmtree(ROOT, ignore_errors=True)
    os.makedirs(ROOT, mode=0o700)
    fresh = not config["checkpoint"]
    if fresh:
        keys = {"ACCESS_KEY": config["access_key_id"], "SECRET_KEY": config["secret_access_key"], "SESSION_TOKEN": config["session_token"]}
        run(JUICEFS, "format", "--storage", "s3", "--bucket", f"{config['endpoint']}/{config['bucket']}", "--trash-days", str(TRASH_DAYS),
            "--block-size", "1M", "--force", META, config["volume"], env={**os.environ, **keys})
    else:
        take_over(config)
    store(CONFIG, config)
    # 同一代接着挂（上次挂到一半断了），编号要接着往下数，不然新的排在旧的前面
    again = not fresh and config["checkpoint"].split("/")[1] == f"{config['generation']:08d}"
    store(LAST, {"number": int(config["checkpoint"].split("/")[2].split(".")[0]) if again else 0, "signature": None})
    if not config["disk_only"]:
        more_memory()
    up()
    settle_in(config)
    publish(force=True)
    if not config["disk_only"]:   # 这里只管挂盘、命令在别的容器里跑的，用户的程序不许在这里起
        start_users_own(config)
    if not fresh:
        warm_up()


def more_memory():
    """机器内存小，装个大点的包就卡死，加 1 GB 交换空间。加不上也能用。"""
    if not os.path.exists("/swapfile"):
        quietly("sh", "-c", "fallocate -l 1G /swapfile && chmod 600 /swapfile && mkswap /swapfile && swapon /swapfile")


def settle_in(config):
    """全新的 ~ 先放上系统给新用户的那几个文件。/workspace、/skills 就是 ~/workspace、~/skills。"""
    at, user = config["mountpoint"], config["user"]
    if not os.path.isdir(f"{at}/workspace"):
        run("cp", "-an", "/etc/skel/.", at)
        run("chown", "-R", f"{user}:", at)
    run("runuser", "-u", user, "--", "mkdir", "-p", f"{at}/workspace", f"{at}/skills", f"{at}/.local/bin")
    for name in ("workspace", "skills"):
        if not os.path.islink(f"/{name}"):
            os.symlink(f"{at}/{name}", f"/{name}")


def start_users_own(config):
    """新机器上，把用户要自动起的东西起起来。"""
    if os.path.isfile(f"{config['mountpoint']}/startup.sh"):
        subprocess.Popen(["runuser", "-l", config["user"], "-c", "bash ~/startup.sh > ~/startup.log 2>&1"], stdin=subprocess.DEVNULL,
                         stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, start_new_session=True, cwd="/")


def warm_up():
    """不用等它：要用的文件随时能读，只是第一次要现取。小文件一个个取很慢，所以趁早在后台一起取到机器盘上"""
    db = sqlite3.connect(DB)
    used = db.execute("SELECT value FROM jfs_counter WHERE name = 'usedSpace'").fetchone()[0]
    db.close()
    if used < WARM_MAX:
        subprocess.Popen([JUICEFS, "warmup", "--threads", "100", HOME], stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                         stderr=subprocess.DEVNULL, start_new_session=True, cwd="/")


def users():
    """正开着家目录里东西的程序。"""
    at, found = load(CONFIG)["mountpoint"], set()
    for link in glob.glob("/proc/[0-9]*/cwd") + glob.glob("/proc/[0-9]*/fd/*") + glob.glob("/proc/[0-9]*/exe"):
        try:
            to = os.readlink(link)
        except OSError:
            continue
        if to == at or to.startswith(f"{at}/"):
            found.add(int(link.split("/")[2]))
    return found - {os.getpid(), os.getppid()}


def stop_users():
    for sign in (signal.SIGTERM, signal.SIGKILL):
        for pid in users():
            try:
                os.kill(pid, sign)
            except ProcessLookupError:
                pass
        until = time.time() + 5
        while users() and time.time() < until:
            time.sleep(0.1)


def release(*command):
    """刚停掉的程序要一会儿才松手，占着就再试"""
    until = time.time() + 30
    while True:
        try:
            return run(*command)
        except RuntimeError:
            if time.time() > until:
                raise
            time.sleep(0.5)


def rest():
    at = load(CONFIG)["mountpoint"]
    publish(40)
    unmount(at)
    release(JUICEFS, "umount", VOLUME)


def detach():
    at = load(CONFIG)["mountpoint"]
    stop_users()
    publish()
    if looping():
        with open(f"{ROOT}/loop.pid") as file:
            os.kill(int(file.read()), signal.SIGTERM)
    quietly("pkill", "-f", f"^{JUICEFS} warmup")   # 刚换上就又要换走时，后台还在预取，它占着盘
    release("umount", at)
    release(JUICEFS, "umount", VOLUME)
    shutil.rmtree(ROOT)


# ---------- 留底 ----------

def save(save_id, label):
    os.makedirs(SAVES, mode=0o700, exist_ok=True)
    run(JUICEFS, "clone", "--preserve", HOME, f"{SAVES}/{save_id}")
    store(f"{SAVES}/{save_id}.json", {"id": save_id, "name": label, "created_at": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")})
    publish(20)


def saves():
    return [load(p) for p in sorted(glob.glob(f"{SAVES}/*.json"))]


def restore(save_id):
    """整个 ~ 换成那一份。换下来的那份进回收站，留两天。"""
    at, kept = load(CONFIG)["mountpoint"], f"{SAVES}/{save_id}"
    if not os.path.isdir(kept):
        raise RuntimeError("没有这个检查点")
    run(JUICEFS, "clone", "--preserve", kept, f"{VOLUME}/next")
    stop_users()
    release("umount", at)
    os.rename(HOME, f"{VOLUME}/gone")
    os.rename(f"{VOLUME}/next", HOME)
    run("mount", "--bind", HOME, at)
    run(JUICEFS, "rmr", f"{VOLUME}/gone")
    publish(20)


def status():
    config = load(CONFIG)
    return config and {"volume": config["volume"], "generation": config["generation"], "expires_at": config["expires_at"],
                       "fine": mounted(config["mountpoint"]) and looping()}


def main(action, *rest):
    if action == "loop":
        return loop()
    os.makedirs(LAB, mode=0o711, exist_ok=True)
    with open(f"{LAB}/lock", "w") as lock:
        if action != "publish":   # 几个副本同时来准备这台机器：一个一个来
            fcntl.flock(lock, fcntl.LOCK_EX)
        if action == "attach":
            attach(json.load(sys.stdin))
        elif action == "renew":
            config = {**load(CONFIG), **json.load(sys.stdin)}
            use_key(config)
            store(CONFIG, config)
        elif action == "publish":
            print(json.dumps({"left": publish(float(rest[0]))}))
        elif action == "save":
            save(*rest)
        elif action in ("status", "saves"):
            print(json.dumps({"status": status, "saves": saves}[action]()))
        else:
            {"up": up, "rest": rest, "detach": detach, "restore": restore}[action](*rest)


if __name__ == "__main__":
    try:
        main(*sys.argv[1:])
    except RuntimeError as problem:
        sys.exit(str(problem))
