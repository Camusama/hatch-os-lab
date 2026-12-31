"""把仓库的 docker-compose.yml（标准输入）改成 Dockge 里看的那一份（标准输出）。只改怎么显示，不影响部署。

文件服务在 hatch 上不是容器，是 Mac 上的一个进程（见 docs/storage-layer.md）。原文件里它和别的服务并排，
Dockge 照着列就看不出来，所以去掉那一段，在最前面放一个名字里写明「在 Mac 上」的条目。
它的状态由 honest_status.py 的补丁去探它的端口得来，名字要和 compose.yaml 里的 OUTSIDE_SERVICE 对上。
挂 R2 的那个容器写在 storage/r2.yml 里，这里补上，不然列表里看不到它。
"""
import re
import sys

NAME = "fileserver（在 Mac 上，不在 VM 里）"
HEAD = """\
# 计算 VM：这个页面管的这台。除 fileserver 外都在这里，没活干时整台休眠
# fileserver：Mac 上的一个小进程，直接读写 Cloudflare R2，一直开着；文件都在 R2，不在任何一台 VM 里
#
# 这是给 Dockge 看的副本，由 deploy/dockge/sync.sh 生成，改它没有用
"""
ENTRY = f"""\
  {NAME}:
    # 不是容器。这一行的状态是探它的端口得来的，页面上的按钮管不到它；它停了平台层会自动拉起来
    image: services/fileserver/r2api.py
  files:
    # 把 HatchOS VM 的文件从 R2 挂成普通文件夹，沙箱启动时接过去。完整定义在仓库的 storage/r2.yml
    image: hatchos/r2mount:1.0
"""


def view(text: str) -> str:
    # 一个服务 = 两格缩进的名字，加上后面缩进更深的行和空行
    out, n = re.subn(r"^  fileserver:\n(?:(?: {3,}.*)?\n)*", "", text, flags=re.M)
    if n != 1:
        sys.exit(f"docker-compose.yml 里应有 1 段 fileserver，实有 {n} 段")
    return HEAD + out.replace("\nservices:\n", "\nservices:\n" + ENTRY + "\n", 1)   # 放最前面，一打开就看到


if __name__ == "__main__":
    sys.stdout.write(view(sys.stdin.read()))
