"""nbdkit Python 插件：把 R2 前缀呈现为一块盘。

- 1 块 = 1 MiB = 1 个对象 <prefix>blk-%08d；对象不存在 = 全零块。
- 写直达：整块 PUT 成功之后才更新本地缓存、才向内核应答；所以 flush / FUA 无事可做。
- 本地缓存只是加速：每次启动都清空，任何状态都不从它恢复。
- 没有 fencing：同一前缀同时只能有一个守护进程，靠人保证。
"""
import os
import sys
import time

import nbdkit
from r2 import PREFIX, R2

API_VERSION = 2
BLK = 1 << 20
SIZE = int(os.environ.get("VOL_SIZE", 1 << 30))
CACHE = os.environ.get("CACHE_FILE", "/var/cache/r2disk.img")

r2 = R2()
cache_fd = -1
cached = set()  # 本进程内已在缓存文件里的块号


def log(op, n, t0, note=""):
    print(f"{op} blk-{n:08d} {(time.time() - t0) * 1000:.0f}ms {note}", file=sys.stderr, flush=True)


def thread_model():
    return nbdkit.THREAD_MODEL_SERIALIZE_ALL_REQUESTS  # 读-改-写不能交错


def get_ready():
    global cache_fd
    cache_fd = os.open(CACHE, os.O_RDWR | os.O_CREAT | os.O_TRUNC, 0o600)  # 旧缓存一律作废
    os.ftruncate(cache_fd, SIZE)


def open(readonly):
    return 1


def get_size(h):
    return SIZE


def can_write(h):
    return True


def can_flush(h):
    return True


def can_fua(h):
    return nbdkit.FUA_NATIVE


def flush(h, flags):
    pass  # 写直达：已应答的写都已在 R2


def cache_store(n, data):
    if os.pwrite(cache_fd, data, n * BLK) != BLK:
        raise OSError("缓存短写")
    cached.add(n)


def load(n):
    if n in cached:
        return os.pread(cache_fd, BLK, n * BLK)
    t0 = time.time()
    data = r2.get(f"{PREFIX}blk-{n:08d}")
    log("GET", n, t0, "404->zero" if data is None else "")
    if data is None:
        data = bytes(BLK)
    if len(data) != BLK:
        raise RuntimeError(f"blk-{n:08d} 大小异常：{len(data)}")
    cache_store(n, data)
    return data


def store(n, data):
    t0 = time.time()
    cached.discard(n)  # PUT 失败时结果未知，缓存不能再信
    r2.put(f"{PREFIX}blk-{n:08d}", data)
    log("PUT", n, t0)
    cache_store(n, data)


def spans(offset, count):
    """把 [offset, offset+count) 切成 (块号, 块内偏移, 长度, 相对缓冲区偏移)。"""
    pos = 0
    while pos < count:
        n, off = divmod(offset + pos, BLK)
        ln = min(BLK - off, count - pos)
        yield n, off, ln, pos
        pos += ln


def pread(h, buf, offset, flags):
    for n, off, ln, pos in spans(offset, len(buf)):
        buf[pos:pos + ln] = load(n)[off:off + ln]


def pwrite(h, buf, offset, flags):
    for n, off, ln, pos in spans(offset, len(buf)):
        if ln == BLK:
            data = bytes(buf[pos:pos + ln])
        else:
            block = bytearray(load(n))
            block[off:off + ln] = buf[pos:pos + ln]
            data = bytes(block)
        store(n, data)
