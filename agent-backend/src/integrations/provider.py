"""一台能跑命令的机器要会做什么。E2B、Sprites、HatchOS VM 各实现一份，Agent 只认这里的方法。

约定：
- cell 是机器的名字："sandbox" 是主机器；复制出来的用 fork_handle 给的句柄。Agent 只存、只传回来，不解释。
- 检查点编号同样不解释，格式由各家自己认。
- start / stop 返回 None 是成功，字符串是失败原因（直接给人看）。其余没做成就抛异常。
- 各家的差别用属性和 files_apart 这类方法说明，Agent 不看它叫什么名字。
"""
import re


class VMProvider:
    name = "base"             # 记在审计里
    local_resources = False   # 复制出来的占本机内存：受数量上限约束，并纳入闲置休眠

    def missing(self) -> str:
        """没配好的原因，空 = 可以用。"""
        return ""

    # -- 开和停 --
    def start(self, cell: str) -> str | None:
        raise NotImplementedError

    def stop(self, cell: str) -> str | None:
        raise NotImplementedError

    def probe(self, cell: str) -> dict:
        """能不能用。没有 error 就是可以。"""
        raise NotImplementedError

    def is_up(self, cell: str) -> bool | None:
        """此刻开着没有，只看不动。None = 查不到。"""
        raise NotImplementedError

    def wake_host(self, cell: str) -> bool:
        """它所在的整台机器要是睡着，先叫醒；返回刚才是不是真的睡着。叫不醒抛 RuntimeError。"""
        return False

    def read_files(self, cell: str) -> str | None:
        """刚醒来时真的去读一次它的文件。读得到是 None；没有「挂没挂上」这回事的也是 None。"""
        return None

    # -- 命令 --
    def exec(self, cell: str, cmd: str, session: str | None = None, timeout: int = 15) -> dict:
        """→ {exit, output, stdout, stderr, truncated, timed_out, ms}，没跑成多一个 error。
        output 是两路合在一起的；到时限真的停掉。session 只有 HatchOS VM 认，另外两家每条命令独立。"""
        raise NotImplementedError

    # -- 脚本型技能 --
    def skills(self, cell: str) -> list[dict]:
        raise NotImplementedError

    def save_skill(self, cell: str, name: str, content: str) -> dict:
        raise NotImplementedError

    def run_skill(self, cell: str, name: str, args: str = "", timeout: int = 15) -> dict:
        raise NotImplementedError

    # -- 文件和留底 --
    def files_apart(self, cell: str) -> bool:
        """文件在 R2，不在机器里：看和改都不用叫醒它。"""
        return False

    def files_area(self, cell: str) -> str:
        """files_apart 的，文件在哪一处（files_client.AREAS 的名字）。"""
        raise NotImplementedError

    def release_files(self, cell: str) -> None:
        """整个文件夹要换成另一版之前，先让机器放开它。睡醒由 Agent 管的不用：那边已经先让它睡下了。"""

    def checkpoint(self, cell: str, name: str = "") -> dict:
        raise NotImplementedError

    def list_checkpoints(self, cell: str) -> list[dict]:
        raise NotImplementedError

    def restore(self, cell: str, checkpoint_id: str) -> dict:
        raise NotImplementedError

    # -- 复制一台。先要句柄再复制，Agent 才能先登记、后动机器 --
    _CHECKPOINT = re.compile(r"[0-9]{13}-[0-9a-f]{6}")   # 文件服务给的留底编号

    def fork_handle(self, fork_id: str) -> str:
        raise NotImplementedError

    def owns_handle(self, handle: str) -> bool:
        raise NotImplementedError

    def parse_checkpoint(self, raw: str) -> str:
        """把用户给的编号整理成 fork 用的；空 = 现在的样子。格式不对抛 ValueError。"""
        checkpoint_id = raw.strip()
        if checkpoint_id and not self._CHECKPOINT.fullmatch(checkpoint_id):
            raise ValueError("from_checkpoint 格式不对：从 list_checkpoints 取编号，或留空。")
        return checkpoint_id

    def fork(self, cell: str, handle: str, from_checkpoint: str = "") -> str:
        """复制 cell 成 handle 指的那台并启动。"""
        raise NotImplementedError

    def destroy_fork(self, handle: str) -> None:
        """删机器和它的全部数据；本来就不存在也算成功，可重复执行。"""
        raise NotImplementedError
