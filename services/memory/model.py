"""机上小模型：一句话 → 384 个数。multilingual-e5-small 的 8 位量化版（MIT），中英文都认，CPU 上一次几毫秒到几十毫秒。"""
import numpy as np
import onnxruntime
from tokenizers import Tokenizer

BATCH = 8


class Model:
    def __init__(self, folder):
        options = onnxruntime.SessionOptions()
        options.intra_op_num_threads = 2
        options.enable_cpu_mem_arena = False   # 不占着用过的内存不还
        self._net = onnxruntime.InferenceSession(f"{folder}/model_quantized.onnx", options, providers=["CPUExecutionProvider"])
        self._wants = {i.name for i in self._net.get_inputs()}
        self._words = Tokenizer.from_file(f"{folder}/tokenizer.json")
        self._words.enable_truncation(512)
        self._words.enable_padding(pad_id=1, pad_token="<pad>")

    def query(self, text):
        return self._embed([f"query: {text}"])[0]

    def passages(self, texts):
        parts = [self._embed([f"passage: {t}" for t in texts[i:i + BATCH]]) for i in range(0, len(texts), BATCH)]
        return np.concatenate(parts) if parts else np.zeros((0, 384), np.float32)

    def _embed(self, texts):
        encoded = self._words.encode_batch(texts)
        mask = np.array([e.attention_mask for e in encoded], np.int64)
        ids = np.array([e.ids for e in encoded], np.int64)
        given = {"input_ids": ids, "attention_mask": mask, "token_type_ids": np.zeros_like(ids)}
        hidden = self._net.run(None, {k: v for k, v in given.items() if k in self._wants})[0]
        mean = (hidden * mask[..., None]).sum(1) / mask.sum(1, keepdims=True)
        return (mean / np.linalg.norm(mean, axis=1, keepdims=True)).astype(np.float32)
