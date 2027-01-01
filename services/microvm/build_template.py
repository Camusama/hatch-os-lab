"""建 E2B 沙箱模板：只装工具，不带任何密钥。改了这里才要重建（用 agent-backend/.env 里的 E2B_API_KEY，约半分钟）：
    cd agent-backend && .venv/bin/python ../services/microvm/build_template.py
挂家目录的 home_disk.py 不在模板里，改了不用重建。
"""
import os
import pathlib

from dotenv import load_dotenv
from e2b import Template

TEMPLATE = "hatch-home"   # 与 agent-backend/src/integrations/e2b/vm.py 一致
CPUS, MEMORY_MB = 1, 1024
JUICEFS = "juicefs-1.4.2-linux-amd64.tar.gz"
JUICEFS_URL = f"https://github.com/juicedata/juicefs/releases/download/v1.4.2/{JUICEFS}"
JUICEFS_SHA256 = "79648a0a67145bf42ca4e8336578c13a5bbc9a0bd34df340b3b93dac1e975247"
PIXI = "pixi-x86_64-unknown-linux-musl.tar.gz"   # 不用 root 就能装软件，连系统库一起放进 ~/.local
PIXI_URL = f"https://github.com/prefix-dev/pixi/releases/download/v0.87.0/{PIXI}"
PIXI_SHA256 = "8b101f60fcd7a3792e5788f92477f9e5d77ab7aa57f30ab25e244fbf7bac6aa7"
# 登录 shell 都会读：装软件默认装进 ~，换了机器还在
PROFILE = """export PIXI_HOME=$HOME/.local PATH=$HOME/.local/bin:$PATH NPM_CONFIG_PREFIX=$HOME/.local PIP_USER=1 PIP_BREAK_SYSTEM_PACKAGES=1
[ -d "$HOME/.local/envs/openjdk/lib/jvm" ] && export JAVA_HOME=$HOME/.local/envs/openjdk/lib/jvm
true
"""


def fetch(url: str, name: str, sha256: str, binary: str) -> str:
    return (f"cd /tmp && curl -fsSLO --retry 3 {url} && echo '{sha256}  {name}' | sha256sum -c && tar xzf {name} {binary} "
            f"&& install -m755 {binary} /usr/local/bin/{binary} && rm {name} {binary}")


if __name__ == "__main__":
    load_dotenv(pathlib.Path(__file__).resolve().parents[2] / "agent-backend/.env")
    template = (
        Template().from_image("python:3.13-slim-trixie").set_user("root")
        .run_cmd("apt-get update && apt-get install -y --no-install-recommends fuse3 e2fsprogs ca-certificates curl git jq unzip procps "
                 "openssh-client && rm -rf /var/lib/apt/lists/*")
        .run_cmd(fetch(JUICEFS_URL, JUICEFS, JUICEFS_SHA256, "juicefs"))
        .run_cmd(fetch(PIXI_URL, PIXI, PIXI_SHA256, "pixi"))
        .run_cmd("cat > /etc/profile.d/hatch-home.sh <<'END'\n" + PROFILE + "END"))
    print(Template.build(template, TEMPLATE, cpu_count=CPUS, memory_mb=MEMORY_MB, api_key=os.environ["E2B_API_KEY"]))
