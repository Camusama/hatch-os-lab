"""极小 R2（S3 SigV4）客户端，只用标准库。凭据只从环境变量 R2_* 读。
命令行：python3 r2.py ls  列出 VOL_PREFIX 下的全部对象（只读）。
"""
import datetime, hashlib, hmac, http.client, os, sys, time
import xml.etree.ElementTree as ET
from urllib.parse import quote, urlsplit

PREFIX = os.environ.get("VOL_PREFIX", "live-vol-v0/")
_u = urlsplit(os.environ["R2_ENDPOINT"])
HOST, BUCKET = _u.netloc, os.environ["R2_BUCKET"]
KEY_ID, SECRET = os.environ["R2_ACCESS_KEY_ID"], os.environ["R2_SECRET_ACCESS_KEY"]


class R2Error(Exception):
    pass


def _headers(method, path, query, body):
    now = datetime.datetime.now(datetime.timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    day, digest = now[:8], hashlib.sha256(body).hexdigest()
    names = "host;x-amz-content-sha256;x-amz-date"
    canon = (f"{method}\n{path}\n{query}\nhost:{HOST}\nx-amz-content-sha256:{digest}\n"
             f"x-amz-date:{now}\n\n{names}\n{digest}")
    scope = f"{day}/auto/s3/aws4_request"
    to_sign = f"AWS4-HMAC-SHA256\n{now}\n{scope}\n{hashlib.sha256(canon.encode()).hexdigest()}"
    k = ("AWS4" + SECRET).encode()
    for part in (day, "auto", "s3", "aws4_request"):
        k = hmac.new(k, part.encode(), hashlib.sha256).digest()
    sig = hmac.new(k, to_sign.encode(), hashlib.sha256).hexdigest()
    return {"x-amz-content-sha256": digest, "x-amz-date": now, "Content-Length": str(len(body)),
            "Authorization": f"AWS4-HMAC-SHA256 Credential={KEY_ID}/{scope}, "
                             f"SignedHeaders={names}, Signature={sig}"}


class R2:
    """单连接复用，非线程安全（插件本来就是全串行）。"""

    def __init__(self):
        self.conn = None

    def _request(self, method, key="", params=None, body=b""):
        path = "/" + quote(f"{BUCKET}/{key}" if key else BUCKET, safe="/-_.~")
        query = "&".join(f"{quote(k, safe='-_.~')}={quote(v, safe='-_.~')}"
                         for k, v in sorted((params or {}).items()))
        err = None
        for attempt in range(5):
            if attempt:
                time.sleep(0.3 * 2 ** attempt)
            try:
                if self.conn is None:
                    self.conn = http.client.HTTPSConnection(HOST, timeout=30)
                self.conn.request(method, path + ("?" + query if query else ""), body=body,
                                  headers=_headers(method, path, query, body))
                r = self.conn.getresponse()
                data = r.read()
            except (OSError, http.client.HTTPException) as e:
                err, self.conn = repr(e), None
                continue
            if r.status < 500 and r.status != 429:
                return r.status, data
            err = f"HTTP {r.status}"
        raise R2Error(f"{method} {key}: 重试用尽: {err}")

    def get(self, key):
        """返回 bytes；对象不存在返回 None。NoSuchBucket 等别的 404 必须报错，不能当成零块。"""
        status, data = self._request("GET", key)
        if status == 200:
            return data
        if status == 404 and b"<Code>NoSuchKey</Code>" in data:
            return None
        raise R2Error(f"GET {key}: HTTP {status} {data[:200]!r}")

    def put(self, key, body):
        status, data = self._request("PUT", key, body=body)
        if status != 200:
            raise R2Error(f"PUT {key}: HTTP {status} {data[:200]!r}")

    def ls(self, prefix):
        token = None
        while True:
            params = {"list-type": "2", "prefix": prefix}
            if token:
                params["continuation-token"] = token
            status, data = self._request("GET", params=params)
            if status != 200:
                raise R2Error(f"LIST: HTTP {status} {data[:200]!r}")
            root = ET.fromstring(data)
            ns = {"s": root.tag[1:].split("}")[0]}
            for c in root.findall("s:Contents", ns):
                yield (c.findtext("s:Key", namespaces=ns), int(c.findtext("s:Size", namespaces=ns)),
                       c.findtext("s:LastModified", namespaces=ns))
            token = root.findtext("s:NextContinuationToken", namespaces=ns)
            if not token:
                return


if __name__ == "__main__" and sys.argv[1:] == ["ls"]:
    n = total = 0
    for key, size, mtime in R2().ls(PREFIX):
        print(f"{key}\t{size}\t{mtime}")
        n, total = n + 1, total + size
    print(f"# {n} objects, {total} bytes")
