"""家目录那块盘的登记，一端一块：归哪台机器用、第几代、给那台机器的临时凭证。在文件服务里（services/fileserver/homedisks.py）。"""
import os

from integrations.r2.files_client import Area


class DiskClient(Area):
    def look(self) -> dict:
        """{volume, machine, generation, host}。machine 是现在拿着它的那台，没有是空串。"""
        return self.call("/disk", timeout=10)

    def claim(self, machine: str, force: bool = False) -> dict:
        """归这台用 → 挂它要的全部：凭证、盘名、第几代、从哪一版元数据接着写。别的机器拿着就抛 Conflict。
        force：已经查实那台没了。"""
        return self.call("/claim", {"machine": machine, "force": force}, timeout=30)

    def attached(self, generation: int) -> None:
        self.call("/attached", {"generation": generation}, timeout=30)

    def renew(self, machine: str) -> dict:
        return self.call("/renew", {"machine": machine}, timeout=30)


e2b_home = DiskClient(lambda: os.environ.get("E2B_HOME_DISK_URL", "http://localhost:18085"))
hatchos_home = DiskClient(lambda: os.environ.get("HATCHOS_HOME_DISK_URL", "http://localhost:18086"))
