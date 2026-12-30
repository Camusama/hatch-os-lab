"""守门：把连接原样接到 VM 里的服务。只搬字节、数字节，不认协议，不看内容。

一段字节在这里只会经历三件事：读出来、数长度、写出去（tests.py 用语法树查这一条）。
VM 睡着时先把连接留住，叫醒后再接上。发送方等不及先走了的，它的字节一个都不送：
它多半会自己重试，再送一遍就成了两次。
"""
import asyncio
import itertools
import time

CHUNK = 65536
HOLD_MAX = 16 * 1024 * 1024   # 等 VM 醒的时候最多替一个连接留这么多，再多就断开，让发送方重试
_ids = itertools.count(1)


class Gone(Exception):
    """连接没有接到 VM：原因写在消息里，此时一个字节都没有送进去。"""


class Service:
    """一个入口。wakes=False 是观察口：不叫醒 VM，也不算「有人在用」，给面板轮询用。"""

    def __init__(self, name, listen, upstream, wakes, gate, log):
        self.name, self.listen, self.upstream, self.wakes = name, listen, upstream, wakes
        self.gate, self.log = gate, log

    async def start(self):
        return await asyncio.start_server(self._accept, "127.0.0.1", self.listen, limit=CHUNK)

    async def _accept(self, reader, writer):
        conn, t0, sent, got = next(_ids), time.monotonic(), 0, 0
        held_ms, end = 0, "closed"
        if self.wakes:
            self.gate.enter()
        try:
            if not self.wakes and not self.gate.is_awake():
                raise Gone("asleep")
            held = await self._hold(reader)
            held_ms = round((time.monotonic() - t0) * 1000)
            up_reader, up_writer = await asyncio.open_connection("127.0.0.1", self.upstream, limit=CHUNK)
            try:
                for chunk in held:
                    up_writer.write(chunk)
                    sent += len(chunk)
                await up_writer.drain()
                more, got = await self._both_ways(reader, writer, up_reader, up_writer)
                sent += more
            finally:
                up_writer.close()
        except Gone as why:
            end = str(why)
        except OSError as exc:
            end = type(exc).__name__
        finally:
            writer.close()
            if self.wakes:
                self.gate.leave()
            self.log("conn", id=conn, service=self.name, bytes_in=sent, bytes_out=got, held_ms=held_ms,
                     ms=round((time.monotonic() - t0) * 1000), end=end)

    async def _hold(self, reader):
        """等 VM 醒，同时留住已经到了的字节。返回留住的那几段；没等到就抛 Gone。"""
        if self.gate.is_awake():
            return []
        held, size = [], 0
        ready = asyncio.ensure_future(self.gate.ensure_awake(f"traffic:{self.name}"))
        read = asyncio.ensure_future(reader.read(CHUNK))
        try:
            while True:
                await asyncio.wait({ready, read}, return_when=asyncio.FIRST_COMPLETED)
                if read.done():   # 先看它：醒来的同一刻对方已经走了，也不能送
                    chunk = read.result()
                    if not chunk:
                        raise Gone("sender left while waiting")
                    held.append(chunk)
                    size += len(chunk)
                    if size > HOLD_MAX:
                        raise Gone("too much to hold")
                    read = asyncio.ensure_future(reader.read(CHUNK))
                    continue
                failed = ready.exception()
                if failed:
                    raise Gone("vm did not wake")
                return held
        finally:
            ready.cancel()
            read.cancel()
            await asyncio.gather(ready, read, return_exceptions=True)

    @staticmethod
    async def _both_ways(reader, writer, up_reader, up_writer):
        async def pump(source, sink):
            total = 0
            try:
                while True:
                    chunk = await source.read(CHUNK)
                    if not chunk:
                        break
                    sink.write(chunk)
                    total += len(chunk)
                    await sink.drain()
                if sink.can_write_eof():
                    sink.write_eof()
            except OSError:   # 一头断了，另一头也收掉
                sink.close()
            return total
        return await asyncio.gather(pump(reader, up_writer), pump(up_reader, writer))
