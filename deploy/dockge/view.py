"""把仓库的 docker-compose.yml（标准输入）改成 Dockge 里看的那一份（标准输出）。只改怎么显示，不影响部署。

文件服务在 hatch 上不跑在这台 VM 里（见 docs/storage-layer.md）。原文件里它和别的服务并排，
Dockge 照着列就看不出来，所以去掉那一段，在最前面放一个名字里写明「在另一台 VM」的条目。
它的状态由 honest_status.py 的补丁去探那台的端口得来，名字要和 compose.yaml 里的 OTHER_VM_SERVICE 对上。
"""
import re
import sys

NAME = "fileserver（在另一台 VM）"
HEAD = """\
# 计算 VM：这个页面管的这台。除 fileserver 外都在这里，没活干时整台休眠
# 存储 VM：另一台，一直开着，只跑 fileserver
#
# 这是给 Dockge 看的副本，由 deploy/dockge/sync.sh 生成，改它没有用
"""
ENTRY = f"""\
  {NAME}:
    # 不在这台 VM 里。这一行的状态是探那台的 NFS 端口得来的，页面上的按钮管不到它，要重启用仓库里的 storage/up.sh
    image: hatchos/fileserver-storage:1.0
"""


def view(text: str) -> str:
    # 一个服务 = 两格缩进的名字，加上后面缩进更深的行和空行
    out, n = re.subn(r"^  fileserver:\n(?:(?: {3,}.*)?\n)*", "", text, flags=re.M)
    if n != 1:
        sys.exit(f"docker-compose.yml 里应有 1 段 fileserver，实有 {n} 段")
    return HEAD + out.replace("\nservices:\n", "\nservices:\n" + ENTRY + "\n", 1)   # 放最前面，一打开就看到


if __name__ == "__main__":
    sys.stdout.write(view(sys.stdin.read()))
