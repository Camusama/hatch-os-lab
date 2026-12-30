#!/usr/bin/env python3
"""被邀方的客户端：接受邀请、自己算出核对短码、确认、查看、结束。真系统里这是对方主人手里的 App。

    python3 tools/peer_side.py accept          邀请串从标准输入读；算出短码，念给邀请方听
    python3 tools/peer_side.py confirm carol 123456    填邀请方念来的短码
    python3 tools/peer_side.py state carol
    python3 tools/peer_side.py end carol

短码用自己手里的数算，不向控制面要：先核对邀请方亮出的随机数与邀请里的承诺一致，再算。
自己那一侧的口令存在 ~/.hatch-peer/<同伴>.json（只有本人可读），不打印。
"""
import json
import os
import pathlib
import sys
import urllib.error
import urllib.request

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1] / "controlplane"))
import pairing  # noqa: E402

URL = os.environ.get("CONTROLPLANE_URL", "http://127.0.0.1:19090")
HOME = pathlib.Path(os.environ.get("HATCH_PEER_HOME", "~/.hatch-peer")).expanduser()


class Refused(Exception):
    pass


def post(path, body):
    req = urllib.request.Request(URL + path, data=json.dumps(body).encode(),
                                 headers={"Content-Type": "application/json"})
    try:
        with urllib.request.urlopen(req, timeout=15) as r:
            return json.loads(r.read())
    except urllib.error.HTTPError as e:
        raise Refused(json.loads(e.read() or b"{}").get("error", e.code)) from e


def _file(peer):
    return HOME / f"{peer}.json"


def _load(peer):
    return json.loads(_file(peer).read_text())


def accept(invite_text):
    """返回 (同伴名, 自己算出的短码)。承诺对不上说明邀请方的数被人换过，当场放弃。"""
    invite = pairing.unpack_invite(invite_text)
    nonce = pairing.new_nonce()
    got = post("/peer/accept", {"connection": invite["connection"], "token": invite["token"], "nonce": nonce})
    connection, generation = invite["connection"], invite["generation"]
    if (got["generation"] != generation
            or pairing.commitment_of(connection, generation, got["inviter_nonce"]) != invite["commitment"]):
        raise Refused("commitment mismatch, do not confirm")
    code = pairing.short_code(connection, generation, got["inviter_nonce"], nonce)
    peer = connection[:-len("-link")]
    HOME.mkdir(mode=0o700, parents=True, exist_ok=True)
    with open(os.open(_file(peer), os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600), "w") as f:
        json.dump({"connection": connection, "generation": generation, "token": got["side_token"], "code": code}, f)
    return peer, code


def confirm(peer, heard):
    """先在自己这边比：听来的和自己算的不一样，根本不送出去。"""
    held = _load(peer)
    if not pairing.same_code(heard, held["code"]):
        raise Refused("code differs from the one computed here, not confirmed")
    return post("/peer/confirm", {**held, "code": held["code"]})


def state(peer):
    held = _load(peer)
    return post("/peer/state", {"connection": held["connection"], "token": held["token"]})


def end(peer):
    held, now = _load(peer), state(peer)
    return post("/peer/end", {"connection": held["connection"], "token": held["token"],
                              "generation": held["generation"], "version": now["version"]})


def main(argv):
    if argv[:1] == ["accept"]:
        peer, code = accept(sys.stdin.read())
        print(f"已接受，等双方核对。{peer} 这边的核对码：{code}")
    elif len(argv) == 3 and argv[0] == "confirm":
        print("状态：", confirm(argv[1], argv[2])["status"])
    elif len(argv) == 2 and argv[0] in ("state", "end"):
        view = {"state": state, "end": end}[argv[0]](argv[1])
        print(json.dumps({k: view.get(k) for k in ("id", "status", "generation", "version", "confirmed")},
                         ensure_ascii=False))
    else:
        print(__doc__, file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    try:
        sys.exit(main(sys.argv[1:]))
    except Refused as refused:
        print(f"没有办成：{refused}", file=sys.stderr)
        sys.exit(1)
