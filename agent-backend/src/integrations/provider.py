"""一台能跑命令的机器要会做什么。E2B、Sprites、HatchOS VM 各实现一份，Agent 只认这里的方法。

约定：
- cell 是机器的名字："sandbox" 是主机器；复制出来的用 fork_handle 给的句柄。Agent 只存、只传回来，不解释。
- 检查点编号同样不解释，格式由各家自己认。列出来的每一个至少有 id、name、created_at。
- start / stop 返回 None 是成功，字符串是失败原因（直接给人看）。其余没做成就抛异常。
- 各家的差别用属性和 files_apart 这类方法说明，Agent 不看它叫什么名字。
"""
import re
import secrets
import time
import uuid
from collections.abc import Callable

STOPPED = "用户点了停止，命令已经停下"


def new_run_id() -> str:
    return uuid.uuid4().hex


def new_save_id() -> str:
    """留底的编号，先后就是时间先后。"""
    return f"{int(time.time() * 1000)}-{secrets.token_hex(3)}"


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
    # run_id 是这条命令的编号，由 Agent 给（字母数字）：同一个编号只跑一次，停也按它停；不给就随便起一个。
    # tell(文字) 边跑边告诉说了什么，两路合在一起，只管给人看，不保证全。
    # 和机器的连接断了，命令照跑，这里接上去听到它结束；机器没了才算断（结果里 lost=True）。
    def exec(self, cell: str, cmd: str, session: str | None = None, timeout: int = 15,
             run_id: str = "", tell: Callable[[str], None] | None = None) -> dict:
        """→ {exit, output, stdout, stderr, truncated, timed_out, ms}，没跑成多一个 error。
        output 是两路合在一起的；到时限连它起的程序一起停掉。session 只有 HatchOS VM 认，另外两家每条命令独立。"""
        raise NotImplementedError

    def stop_command(self, cell: str, run_id: str) -> bool:
        """停掉正在跑的那条，连它起的程序一起；还没跑起来的，以后也不会跑。返回是不是真停了（已经跑完的是 False）。
        不会为了停它去叫醒机器。"""
        raise NotImplementedError

    # -- 脚本型技能 --
    def skills(self, cell: str) -> list[dict]:
        raise NotImplementedError

    def save_skill(self, cell: str, name: str, content: str) -> dict:
        raise NotImplementedError

    def run_skill(self, cell: str, name: str, args: str = "", timeout: int = 15,
                  run_id: str = "", tell: Callable[[str], None] | None = None) -> dict:
        raise NotImplementedError

    # -- 文件和留底 --
    def files_apart(self, cell: str) -> bool:
        """文件不跟着机器没：机器坏了、删了，新起来的一台接着用同一份。"""
        return False

    def checkpoint(self, cell: str, name: str = "") -> dict:
        raise NotImplementedError

    def list_checkpoints(self, cell: str) -> list[dict]:
        raise NotImplementedError

    def restore(self, cell: str, checkpoint_id: str) -> dict:
        raise NotImplementedError

    # -- 整套 HatchOS 都装在那台机器里的才有：记忆索引、同伴、代登录，和自己的审批那一关。别的端用 HatchOS VM 里的（agent/compute/hatch.py）--
    whole_hatchos = False

    def ask_edge(self, path: str, body: dict | None, timeout: int = 15) -> dict:
        raise NotImplementedError

    def fill_login(self, site: str) -> dict:
        raise NotImplementedError

    def search_memory(self, query: str, limit: int, among: str, timeout: float) -> list[dict]:
        raise NotImplementedError

    # -- 复制一台。先要句柄再复制，Agent 才能先登记、后动机器 --
    _CHECKPOINT = re.compile(r"[0-9]{13}-[0-9a-f]{6}")   # new_save_id 给的编号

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
