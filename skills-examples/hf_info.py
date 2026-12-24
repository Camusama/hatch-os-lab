#!/usr/bin/env python3
"""技能示例（stdlib 零依赖）：查 Hugging Face Hub 上一个模型的公开信息。
用法：run_skill hf_info.py <model_id>（默认 gpt2）
数据来自 https://huggingface.co/api/models/<id>，公开接口、无需 token。"""
import json
import sys
import urllib.request

model = sys.argv[1] if len(sys.argv) > 1 else "gpt2"
req = urllib.request.Request(
    f"https://huggingface.co/api/models/{model}",
    headers={"User-Agent": "hatch-sandbox-skill"})
with urllib.request.urlopen(req, timeout=15) as r:
    d = json.loads(r.read())
files = [s["rfilename"] for s in d.get("siblings", [])]
print(f"模型： {d['id']}")
print(f"任务： {d.get('pipeline_tag')}  库： {d.get('library_name')}")
print(f"下载： {d.get('downloads')}  点赞： {d.get('likes')}")
print(f"文件： {len(files)} 个，例如 {', '.join(files[:5])}")
