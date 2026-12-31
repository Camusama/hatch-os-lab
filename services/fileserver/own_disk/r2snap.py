"""家目录快照的离机副本：tar + 元数据放在 R2（S3 兼容对象存储）。

对象键：snapshots/<snap_id>.tar.gz 与 snapshots/<snap_id>.json。
桶里还有别的前缀（活盘卷 vol/、cf-fs/），本模块只碰 snapshots/。
打包与恢复复用 checkpoints.Store，本模块只管搬运、列表和保留份数。
"""
import hashlib
import json
import os

import checkpoints

PREFIX = "snapshots/"
KEEP = 7
ENV = ("R2_ENDPOINT", "R2_BUCKET", "R2_ACCESS_KEY_ID", "R2_SECRET_ACCESS_KEY")


def configured():
    return all(os.environ.get(k) for k in ENV)


def _sha256(path):
    with open(path, "rb") as f:
        return hashlib.file_digest(f, "sha256").hexdigest()


class R2:
    def __init__(self):
        import boto3   # 没配 R2 时不需要装它
        from botocore.config import Config
        endpoint, self.bucket, key, secret = (os.environ[k] for k in ENV)
        self.s3 = boto3.client(
            "s3", endpoint_url=endpoint, region_name="auto",
            aws_access_key_id=key, aws_secret_access_key=secret,
            config=Config(connect_timeout=10, read_timeout=60,
                          retries={"max_attempts": 4, "mode": "standard"},
                          request_checksum_calculation="when_required",
                          response_checksum_validation="when_required"))

    @staticmethod
    def _keys(sid):
        if not checkpoints.ID_OK.match(sid):
            raise checkpoints.NotFound(sid)
        return f"{PREFIX}{sid}.tar.gz", f"{PREFIX}{sid}.json"

    def _get_json(self, sid):
        try:
            obj = self.s3.get_object(Bucket=self.bucket, Key=self._keys(sid)[1])
        except self.s3.exceptions.NoSuchKey:
            raise checkpoints.NotFound(sid) from None
        return json.loads(obj["Body"].read())

    def _ids(self):
        """有元数据的快照编号，新的在前（编号以 UTC 时间开头）。"""
        ids = []
        for page in self.s3.get_paginator("list_objects_v2").paginate(
                Bucket=self.bucket, Prefix=PREFIX):
            for o in page.get("Contents", []):
                sid, ext = o["Key"][len(PREFIX):].partition(".")[::2]
                if ext == "json" and checkpoints.ID_OK.match(sid):
                    ids.append(sid)
        return sorted(ids, reverse=True)

    def list(self):
        return [self._get_json(sid) for sid in self._ids()]

    def upload(self, store, meta, source):
        """先传归档，元数据最后传：列得出来的快照，归档一定已在桶里。"""
        sid = meta["id"]
        tar_key, meta_key = self._keys(sid)
        tar_path = store.paths(sid)[0]
        out = {"id": sid, "name": meta["name"], "created_at": meta["created_at"],
               "size_bytes": meta["size_bytes"], "files": meta["files"],
               "source": source, "sha256": _sha256(tar_path)}
        self.s3.upload_file(tar_path, self.bucket, tar_key,
                            ExtraArgs={"ContentType": "application/gzip"})
        self.s3.put_object(Bucket=self.bucket, Key=meta_key,
                           Body=json.dumps(out, ensure_ascii=False).encode(),
                           ContentType="application/json")
        return out

    def download(self, store, sid):
        """归档落到 store 的目录里，和本地检查点同名同形，可直接 restore。"""
        meta = self._get_json(sid)
        tar_path, meta_path = store.paths(sid)
        self.s3.download_file(self.bucket, self._keys(sid)[0], tar_path)
        if _sha256(tar_path) != meta["sha256"]:
            raise ValueError(f"sha256 mismatch for {sid}")
        with open(meta_path, "w", encoding="utf-8") as f:
            json.dump(meta, f, ensure_ascii=False)

    def prune(self):
        """只留最近 KEEP 份。先删元数据，中途失败也不会列出没有归档的快照。"""
        gone = self._ids()[KEEP:]
        for sid in gone:
            tar_key, meta_key = self._keys(sid)
            self.s3.delete_object(Bucket=self.bucket, Key=meta_key)
            self.s3.delete_object(Bucket=self.bucket, Key=tar_key)
        return gone
