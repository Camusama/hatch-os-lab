"""文件服务的规矩：收多大、给多大、哪些不算用户的文件、怎么拒绝。直接读写 R2 的和放在自己盘上的（own_disk/）都照它。"""
import re

READ_MAX = 512 * 1024        # 字节；再长只回前面这些，并写明 truncated
WRITE_MAX = 256 * 1024       # 字节；再长拒收
HASH_MAX = 64 * 1024 * 1024  # 再大的不算哈希，也就不能带哈希改
HIDDEN = {"lost+found", ".vm-alive"}   # 文件系统自己的和早先的心跳，不是用户的文件

# ---- 历史版本 ----
KEEP = 300                   # 最多留多少个版本
TREE_MAX = 20000             # 条目再多就不记了，免得每一轮都卡在这里
CACHES = {".hfcache", ".cache", "node_modules", "__pycache__", ".venv", "venv", ".outputs"}
ID_OK = re.compile(r"\d{13}-[0-9a-f]{6}")


class Refused(Exception):
    """现在不能做，code 与 obj 就是要回给调用方的响应。"""

    def __init__(self, code, obj):
        super().__init__(obj["error"])
        self.code, self.obj = code, obj


def refuse(code, error, **more):
    return Refused(code, {"error": error, **more})
