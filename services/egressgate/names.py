"""执行间的域名解析：不管问什么名字，都答出口门自己的地址。

Muse 的做法：容器里的 DNS 只给保留段的假 IP，流量全被引到 Sentinel 的代理。
这里假 IP 就是出口门在 198.18.0.0/15（测速用的保留段）里的那一个，所以程序不用设代理，也绕不开它；
真正的地址只有出口门知道。能不能去由出口门在连接时看名字决定，这里不拦。
"""
import socket
import struct
import threading

TTL_S = 30
A, IN = 1, 1


def answer(query, ip):
    """一个 DNS 查询 → 应答。只答 A 记录；别的类型答「有这个名字，没有这种记录」。看不懂的返回 None。"""
    if len(query) < 17 or query[2] & 0x80:
        return None
    end = 12
    while end < len(query) and query[end]:
        end += query[end] + 1
    question = query[12:end + 5]
    if len(question) != end + 5 - 12:
        return None
    kind, family = struct.unpack("!HH", question[-4:])
    found = kind == A and family == IN
    head = query[:2] + struct.pack("!HHHHH", 0x8580, 1, int(found), 0, 0)
    record = b"\xc0\x0c" + struct.pack("!HHIH", A, IN, TTL_S, 4) + socket.inet_aton(ip) if found else b""
    return head + question + record


def serve(ip):
    sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    sock.bind((ip, 53))

    def loop():
        while True:
            query, client = sock.recvfrom(512)
            reply = answer(query, ip)
            if reply:
                sock.sendto(reply, client)
    threading.Thread(target=loop, daemon=True).start()
