"""建 E2B 沙箱模板：只装工具，不带任何密钥。改了这里才要重建（用 agent-backend/.env 里的 E2B_API_KEY，约半分钟）：
    cd agent-backend && .venv/bin/python ../services/microvm/build_template.py
挂载工具 hatch_fs.py 不在模板里，改了不用重建。
"""
import os

from dotenv import load_dotenv
from e2b import Template

TEMPLATE = "hatch-sandbox"   # 与 agent-backend/src/agent/compute/vm_microvm.py 一致
CPUS, MEMORY_MB = 1, 1024
RCLONE = "rclone-v1.76.1-linux-amd64"
RCLONE_URL = f"https://downloads.rclone.org/v1.76.1/{RCLONE}.zip"
RCLONE_SHA256 = "76e009a1d5d9325eeec3f9e0f6140c48f7b06a8cc66cec4d8ce8f1024ffa6c31"

if __name__ == "__main__":
    load_dotenv()
    template = (
        Template().from_image("python:3.13-slim-trixie").set_user("root")
        .run_cmd("apt-get update && apt-get install -y --no-install-recommends fuse3 psmisc ca-certificates curl git jq unzip procps "
                 "&& rm -rf /var/lib/apt/lists/*")
        .run_cmd(f"cd /tmp && curl -fsSLO {RCLONE_URL} && echo '{RCLONE_SHA256}  {RCLONE}.zip' | sha256sum -c "
                 f"&& unzip -q {RCLONE}.zip && install -m755 {RCLONE}/rclone /usr/local/sbin/rclone && rm -rf {RCLONE}*"))
    print(Template.build(template, TEMPLATE, cpu_count=CPUS, memory_mb=MEMORY_MB, api_key=os.environ["E2B_API_KEY"]))
