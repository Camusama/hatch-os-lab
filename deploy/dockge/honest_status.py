"""给官方 Dockge 1.5.0 的 backend/stack.ts 打补丁，构建镜像时跑一次。某处对不上就让构建失败，不悄悄漏改。

原版两处会说假话：
- 整栈：有一个容器停了就算「已退出」，哪怕其余都在跑。改成：有在跑的就算在跑，全停了才算已退出。
- 单个服务：不列停着的容器，页面上看不出谁停了。改成连停着的一起列。

再加一处：查看、日志、终端、启停改为按项目名找容器，不再解析 stacks 里的 compose 副本。
副本里口令是空缺的（没有 .env），解析会失败；而「部署」「更新」仍要解析它，于是会被拒绝，
不会拿副本重建线上容器。部署只在仓库里做。

最后一处：文件服务直接跑在 Mac 上，这里的 docker 查不到它。去连一下它的端口，连得上就算在跑（OUTSIDE_SERVICE）。
"""
import pathlib
import sys

path = pathlib.Path(sys.argv[1])
text = path.read_text(encoding="utf-8")


def swap(old: str, new: str, count: int = 1) -> None:
    global text
    if text.count(old) != count:
        sys.exit(f"stack.ts 里应有 {count} 处、实有 {text.count(old)} 处：{old!r}")
    text = text.replace(old, new)


swap('        if (status.startsWith("created")) {',
     '        if (/\\brunning\\(/.test(status)) {\n'
     '            return RUNNING;\n'
     '        } else if (status.startsWith("created")) {')
PS = '[ "compose", "ps", "--format", "json" ], {\n'
CWD = "cwd: this.path,"
for indent in (" " * 12, " " * 16):   # ps() 与 getServiceStatusList()
    swap(PS + indent + CWD,
         '[ "compose", "-p", this.name, "ps", "--all", "--format", "json" ], {\n'
         + indent + "cwd: this.server.stacksDir,")
for verb in ('"stop" ]', '"restart" ]', '"logs", ', '"exec", '):
    swap(f'[ "compose", {verb}', f'[ "compose", "-p", this.name, {verb}')

# 「启动」原来是 up（会按副本重建容器），改成只把已有的容器开起来
head, start, tail = text.partition("    async start(socket: DockgeSocket) {")
if not start:
    sys.exit("stack.ts 里找不到 start()")
text = tail
swap_from = '[ "compose", "up", "-d", "--remove-orphans" ]'
if swap_from not in text.split("    async stop(", 1)[0]:
    sys.exit("start() 里找不到 compose up")
text = head + start + text.replace(swap_from, '[ "compose", "-p", this.name, "start" ]', 1)
# 不在这台 VM 里的服务：探端口。两秒连不上就算没在跑
swap("            return statusList;\n        } catch (e) {\n            log.error(\"getServiceStatusList\", e);",
     "            const [ other, host, port ] = (process.env.OUTSIDE_SERVICE ?? \"\").split(\"|\");\n"
     "            if (other && statusList.size > 0) {\n"
     "                statusList.set(other, await portOpen(host, Number(port)) ? \"running\" : \"exited\");\n"
     "            }\n"
     "            return statusList;\n        } catch (e) {\n            log.error(\"getServiceStatusList\", e);")
swap('import { Settings } from "./settings";\n',
     'import { Settings } from "./settings";\n'
     'import net from "net";\n\n'
     'const portOpen = (host: string, port: number) => new Promise<boolean>((resolve) => {\n'
     '    const s = net.connect({ host, port, timeout: 2000 });\n'
     '    const done = (ok: boolean) => { s.destroy(); resolve(ok); };\n'
     '    s.on("connect", () => done(true)).on("timeout", () => done(false)).on("error", () => done(false));\n'
     '});\n')
path.write_text(text, encoding="utf-8")
