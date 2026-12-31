"""主沙箱的家目录 ~（/root）：在虚拟机的数据盘上，盘坏了就没了，所以打个包存一份到 R2。

打包和解开都在一个临时容器里做，不联网，只挂这一个卷；沙箱睡着、醒着都行。包先落在这台 Mac 上一个没有名字的临时文件里，
用完自己消失。存在哪、留几份见 services/fileserver/homebackups.py。
"""
import hashlib
import shutil
import tempfile

from integrations.hatchos import docker_cli
from integrations.r2 import files_client

_BOX = "hatch-sandbox"
SIZE_MAX = 500 * 1024 * 1024   # 和 services/fileserver/homebackups.py 一致
_TIMEOUT_S = 900
_SKIP = ".cache", ".npm/_cacache", ".hatch-restore"   # 下载过的缓存，丢了会自己重新下；恢复到一半断了留下的

# 次序、时间戳都定死：内容没变，打出来的包就一字不差。tar 退出码 1 是「打包时有文件正在变」，照收；141 是超了大小被掐断
_PACK = ("tar -C /home-disk --sort=name --numeric-owner {skip} -I 'gzip -n' -cf - . | head -c {most}; "
         "code=${{PIPESTATUS[0]}}; [ $code -le 1 ] || [ $code = 141 ]").format(
             skip=" ".join(f"--exclude=./{d}" for d in _SKIP), most=SIZE_MAX + 1)
# 先整个解到旁边，解得开才换。缓存不在包里，留着不动
_UNPACK = ("set -e; cd /home-disk; rm -rf .hatch-restore; mkdir .hatch-restore; "
           "tar -C .hatch-restore --numeric-owner -xpzf -; "
           "find . -mindepth 1 -maxdepth 1 ! -name .hatch-restore ! -name .cache -exec rm -rf {} +; "
           "find .hatch-restore -mindepth 1 -maxdepth 1 -exec mv -t . {} +; "
           "chmod --reference=.hatch-restore .; rmdir .hatch-restore")


def _in_helper(script: str, access: str, **streams) -> None:
    image, volume = docker_cli.run(
        "inspect", "-f", '{{.Config.Image}} {{range .Mounts}}{{if eq .Destination "/root"}}{{.Name}}{{end}}{{end}}', _BOX).split()
    docker_cli.run("run", "--rm", "-i", "--network", "none", "-v", f"{volume}:/home-disk:{access}",
                   image, "bash", "-c", script, timeout=_TIMEOUT_S, **streams)


def _fingerprint(package) -> str:
    package.seek(0)
    sha256 = hashlib.file_digest(package, "sha256").hexdigest()
    package.seek(0)
    return sha256


def back_up() -> dict | None:
    """现在就存一份。和最近那份一模一样就不存，返回 None。"""
    with tempfile.TemporaryFile() as package:
        _in_helper(_PACK, "ro", save_to=package)
        size = package.seek(0, 2)
        if size > SIZE_MAX:
            raise RuntimeError(f"家目录打包后超过 {SIZE_MAX // 1024 ** 2} MB，没有备份")
        sha256 = _fingerprint(package)
        last = next(iter(files_client.sandbox.home_backups()), None)
        if last and last["sha256"] == sha256:
            return None
        return files_client.sandbox.save_home_backup(package, size, sha256)


def restore(backup_id: str) -> None:
    """把家目录换成那一份的样子。换之前先把现在的存一份。调用方要先让沙箱睡下并按住它。"""
    with tempfile.TemporaryFile() as package:
        with files_client.sandbox.home_backup(backup_id) as kept:   # 先取下来：再存一份时，最旧的会被清掉
            shutil.copyfileobj(kept, package)
        if _fingerprint(package) != backup_id.partition("-")[2]:
            raise RuntimeError("取回来的备份和存的时候对不上，家目录没有动")
        back_up()
        _in_helper(_UNPACK, "rw", stdin=package)
