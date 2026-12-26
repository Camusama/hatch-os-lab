"""演练写入器。每行「sha256  路径」只在该文件与目录都 fsync 成功之后才打印：
打印出来的 = 已向应用承诺持久的，崩溃后必须一个不少。

  writer.py pattern <目录>   50MiB 随机文件 + 100 个小文件（16 线程并发 fsync）
  writer.py stream  <目录>   不停写小文件，直到出错（给 kill -9 用）
"""
import concurrent.futures, hashlib, os, sys, time

mode, d = sys.argv[1:]
os.makedirs(d)
for p in (os.path.dirname(d), d):
    os.fsync(os.open(p, os.O_RDONLY))
dfd = os.open(d, os.O_RDONLY)


def put(name, size):
    data, path = os.urandom(size), f"{d}/{name}"
    t0 = time.time()
    with open(path, "xb") as f:
        f.write(data)
        f.flush()
        os.fsync(f.fileno())
    os.fsync(dfd)
    print(f"{hashlib.sha256(data).hexdigest()}  {path}", flush=True)
    return time.time() - t0


if mode == "pattern":
    put("big.bin", 50 << 20)
    with concurrent.futures.ThreadPoolExecutor(16) as ex:
        list(ex.map(lambda i: put(f"small-{i:03d}", 100 + i * 397), range(100)))
else:
    lat, i = [], 0
    try:
        while True:
            lat.append(put(f"s{i:05d}", 20000 + i))
            i += 1
    except OSError as e:
        lat.sort()
        mid = f"，写+双 fsync 中位 {lat[len(lat) // 2]:.2f}s 最大 {lat[-1]:.2f}s" if lat else ""
        print(f"写入器在 s{i:05d} 停下：{e}；此前成功 {i} 个{mid}", file=sys.stderr)
