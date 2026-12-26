"""崩溃测试写入器：每个文件 fsync（文件+目录）成功之后才打印一行「sha256  路径」。
打印出来的 = 已向应用承诺持久的；守护进程被杀后，这些必须一个不少。"""
import hashlib, os, sys

d = sys.argv[1]
os.makedirs(d, exist_ok=True)
p = os.open(os.path.dirname(d), os.O_RDONLY)
os.fsync(p)
dfd = os.open(d, os.O_RDONLY)
for i in range(100000):
    data, path = os.urandom(20000 + i), f"{d}/f{i:05d}"
    try:
        fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o644)
        os.write(fd, data)
        os.fsync(fd)
        os.close(fd)
        os.fsync(dfd)
    except OSError as e:
        print(f"writer stopped at f{i:05d}: {e}", file=sys.stderr)
        break
    print(f"{hashlib.sha256(data).hexdigest()}  {path}", flush=True)
