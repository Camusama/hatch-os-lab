#!/usr/bin/env python3
"""技能示例：用 Hugging Face 上的真分词器在沙箱里分词。
用法：run_skill hf_tokenize.py <要分词的文本>
分词器（gpt2 的 tokenizer.json 等）首次运行从 Hub 下载，
缓存在 /workspace/.hfcache（HF_HOME），之后离线可用。
边界如实说：沙箱镜像是 alpine，PyTorch 没有 musl 轮子，
所以这里跑的是分词这一步真活，不是模型前向推理。"""
import os
import sys

os.environ.setdefault("TRANSFORMERS_NO_TORCH", "1")
from transformers import AutoTokenizer  # noqa: E402

text = " ".join(sys.argv[1:]) or "Bellevue is a city in Washington."
tok = AutoTokenizer.from_pretrained("gpt2")
ids = tok.encode(text)
print(f"文本： {text}")
print(f"词元： {tok.convert_ids_to_tokens(ids)}")
print(f"编号： {ids}")
print(f"共 {len(ids)} 个 token（分词器来自 huggingface.co/gpt2）")
