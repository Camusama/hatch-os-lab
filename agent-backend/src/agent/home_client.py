"""家目录文件服务的 HTTP 客户端（services/fileserver）。不经过 VM，VM 睡着也能用。"""
import json
import logging
import os
import urllib.error
import urllib.parse
import urllib.request

_log = logging.getLogger(__name__)
DEFAULT_URL = "http://localhost:18083"
_BROKEN = "家目录 API 出错"


def request(path_qs: str, body: dict | None = None, timeout: float = 15) -> str:
    """原样返回响应正文；HTTP 报错与连不上都抛。"""
    req = urllib.request.Request(
        os.environ.get("HOME_API_URL", DEFAULT_URL).rstrip("/") + path_qs,
        data=None if body is None else json.dumps(body).encode(),
        headers={"Content-Type": "application/json",
                 "X-Home-Token": os.environ.get("HOME_API_TOKEN", "")})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return r.read().decode("utf-8", "replace")


def fetch(op: str, path: str = "") -> str:
    """op = read / list / staged。不抛：出错时返回服务的报错原文或一句说明，用 ok() 判断。"""
    try:
        return request(f"/{op}" + (f"?path={urllib.parse.quote(path)}" if path else ""))
    except urllib.error.HTTPError as e:
        try:
            return e.read().decode("utf-8", "replace")
        except Exception:
            return f"{_BROKEN}：HTTP {e.code}"
    except Exception as e:
        return f"{_BROKEN}：{e}"


def ok(raw: str) -> bool:
    return not raw.startswith(('{"error"', _BROKEN))


def is_missing_file(raw: str) -> bool:
    """文件还没有（不是文件服务出了问题）。"""
    return raw.startswith('{"error": "not a file"')


def write(path: str, content: str, expected_sha256: str | None = None) -> str:
    """交给文件服务排队写入，返回登记号；真正写进去要看 /staged 里的状态。
    给了 expected_sha256，落盘时现有内容对不上就记冲突、不覆盖。"""
    body = {"path": path, "content": content}
    if expected_sha256:
        body["expected_sha256"] = expected_sha256
    return json.loads(request("/write", body))["staged_id"]


def archive(path: str, content: str) -> None:
    """存一份档，不等写完；失败不影响调用方的正事。"""
    try:
        write(path, content)
    except Exception as exc:
        _log.warning("存档 %s 没写进家目录：%s", path, exc)
