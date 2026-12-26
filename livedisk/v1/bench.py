"""fsync 基准：顺序写 N 个小文件，每个 write+fsync(文件)+fsync(目录)，报中位/最大。
与 writer.py stream 模式同口径（上一轮 2.68s 就是这个口径）。"""
import hashlib, os, sys, time
d, n = sys.argv[1], int(sys.argv[2])
os.makedirs(d, exist_ok=True)
dfd = os.open(d, os.O_RDONLY)
lat = []
for i in range(n):
    data = os.urandom(20000 + i)
    t0 = time.time()
    with open(f"{d}/b{i:04d}", "wb") as f:
        f.write(data); f.flush(); os.fsync(f.fileno())
    os.fsync(dfd)
    lat.append(time.time() - t0)
lat.sort()
print(f"n={len(lat)} 中位 {lat[len(lat)//2]:.3f}s 最大 {lat[-1]:.3f}s 最小 {lat[0]:.3f}s")
