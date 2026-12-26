"""fsync 基准 2：先写 N 个小文件（不 fsync），停 S 秒让后台预传追上，
再测一次 sync 的耗时。后台上传有没有用，看这个数。"""
import os, sys, time
d, n, s = sys.argv[1], int(sys.argv[2]), float(sys.argv[3])
os.makedirs(d, exist_ok=True)
for i in range(n):
    with open(f"{d}/b{i:04d}", "wb") as f:
        f.write(os.urandom(20000 + i))
print(f"写完 {n} 个文件，等 {s}s", flush=True)
time.sleep(s)
t0 = time.time()
os.sync()
print(f"sync 耗时 {time.time() - t0:.3f}s")
