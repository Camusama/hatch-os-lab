#!/usr/bin/env python3
"""独立校验：不用任何守护进程代码，只凭桶证明它自描述。

head.json → 它指名的 manifest（核对 ETag / MD5 / 规范块清单哈希）→ 每个块对象拉下来算 sha256。
每个检查点那一代也同样验。只发 GET / LIST，不写任何东西。
用法：verify_bucket.py <卷名>（需要 boto3；凭据取环境变量 R2_*）
"""
import concurrent.futures, hashlib, json, os, sys
import boto3
from botocore.config import Config

vol = sys.argv[1]
prefix, bucket = f"vol/{vol}/", os.environ["R2_BUCKET"]
s3 = boto3.client("s3", endpoint_url=os.environ["R2_ENDPOINT"], region_name="auto",
                  aws_access_key_id=os.environ["R2_ACCESS_KEY_ID"],
                  aws_secret_access_key=os.environ["R2_SECRET_ACCESS_KEY"],
                  config=Config(max_pool_connections=8, retries={"max_attempts": 6, "mode": "standard"}))


def get(key):
    r = s3.get_object(Bucket=bucket, Key=prefix + key)
    return r["Body"].read(), r["ETag"].strip('"')


def load(gen, etag=None):
    raw, tag = get(f"manifests/{gen:020d}.json")
    assert hashlib.md5(raw).hexdigest() == tag, f"第 {gen} 代 manifest 的 MD5 与 ETag 不符"
    assert etag in (None, tag), f"第 {gen} 代 manifest 的 ETag 与 head 所记不符"
    m = json.loads(raw)
    canon = "".join(f"{i}:{m['blocks'][str(i)]}\n" for i in sorted(map(int, m["blocks"])))
    assert hashlib.sha256(canon.encode()).hexdigest() == m["sha256_of_canonical_block_list"], "块清单哈希不符"
    assert m["generation"] == gen and m["volume"] == vol
    return m


def check(item):
    want, size = item
    body, _ = get(f"blocks/{want[:2]}/{want}")
    return want, len(body) == size and hashlib.sha256(body).hexdigest() == want


head = json.loads(get("head.json")[0])
print("head.json:", json.dumps(head))
gens = {"head": load(head["generation"], head["manifest_etag"])}
for page in s3.get_paginator("list_objects_v2").paginate(Bucket=bucket, Prefix=prefix + "checkpoints/"):
    for o in page.get("Contents", []):
        c = json.loads(get(o["Key"][len(prefix):])[0])
        gens["checkpoint " + c["name"]] = load(c["generation"])

need = {}
for name, m in gens.items():
    hs = {h.removeprefix("sha256:") for h in m["blocks"].values()}
    print(f"{name}: generation {m['generation']}，{len(m['blocks'])} 个已分配块，{len(hs)} 个不同对象，"
          f"卷 {m['volume_bytes']} 字节，manifest 自校验通过")
    need.update((h, m["block_size"]) for h in hs)

with concurrent.futures.ThreadPoolExecutor(8) as ex:
    res = list(ex.map(check, need.items()))
bad = [h for h, ok in res if not ok]
print(f"块对象：下载 {len(res)} 个，sha256 吻合 {len(res) - len(bad)}，不符 {len(bad)}")
sys.exit(f"不符: {bad}" if bad else 0)
