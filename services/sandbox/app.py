#!/usr/bin/env python3
"""Sandbox cell：给主 agent 干活的隔离执行面（对照 E2B 的 envd + microVM）。

原图与业界做法（E2B / OpenAI Sandbox Agents）的共同形状：
- harness（编排、审批、审计）在沙箱外，compute（跑命令、改文件）在沙箱内
- 沙箱里有个守护进程（E2B 叫 envd），命令、文件、技能都经它
- 会话是持久的 shell 进程：cwd、环境变量、起的进程都跨调用活着
- 技能（skill）是存在持久存储里的脚本，拿出来就能在沙箱里跑
- 每次执行都被外面的 sentinel 审计（请求只能从 sentinel 进来）

对应 Muse 的 runtime cell：镜像只读，命令写的进可写层；工具盘 /opt/tools 只读；/tmp 在内存里；
装过的软件记账、换机器后装回来（software.py）；上网只有出口门一条路，改环境变量绕不过去。
差别如实标注：这里是 Docker 容器（独立网络、只留装软件要的几项权限、限内存/CPU），不是 systemd-nspawn，
里面的 root 没有再映射成普通账号。
/workspace 和 /skills 是 R2 上的目录，由旁边的 hatch-files 容器挂过来，沙箱停掉就放掉；留底、历史版本也归
那边管（services/fileserver/），所以沙箱睡着也能看、能改、能恢复。
本服务只在 sandboxzone 网络里：谁想执行命令，都要先过 sentinel 的
scope 与审计（见 sentinel 的 /call 转发）。fork 出来的沙箱也在这张网上，
所以守护进程只认 sentinel 来的连接，别的沙箱直连一律拒绝。

本文件只装路由和技能库；命令怎么跑在 runner.py，按编号接着听和停在 runs.py。
"""
import os
import re
import socket
import subprocess
import time
from http.server import ThreadingHTTPServer

import processes
import runner
import runs
import software
from httpjson import JsonHandler

SKILLS_DIR = "/skills"
NAME_OK = re.compile(r"^[A-Za-z0-9_.-]+$")
JOURNAL_DEFAULT, JOURNAL_MAX = 50, 200


def from_sentinel(ip):
    """只放行 sentinel 与本容器回环。cap 全丢，同网的沙箱伪造不了源地址。
    每次现解析：sentinel 重建后会换 IP。解析不出来就拒绝。"""
    if ip == "127.0.0.1":
        return True
    for _ in range(3):   # Colima 的容器 DNS 会间歇性失败，重试即好
        try:
            return ip in socket.gethostbyname_ex("sentinel")[2]
        except OSError:
            time.sleep(0.3)
    return False


def list_skills():
    if not os.path.isdir(SKILLS_DIR):
        return []
    paths = [(name, os.path.join(SKILLS_DIR, name)) for name in sorted(os.listdir(SKILLS_DIR))]
    return [{"name": name, "bytes": os.path.getsize(path)}
            for name, path in paths if os.path.isfile(path)]


def journal_limit(path):
    """/journal?limit=N，夹在 1–200；没写或写得不对用默认值。"""
    if "limit=" not in path:
        return JOURNAL_DEFAULT
    try:
        return max(1, min(int(path.split("limit=")[1].split("&")[0]), JOURNAL_MAX))
    except ValueError:
        return JOURNAL_DEFAULT


class Handler(JsonHandler):
    def parse_request(self):
        # 所有方法的公共入口，路由之前先验来源
        if not super().parse_request():
            return False
        if from_sentinel(self.client_address[0]):
            return True
        self.send_json(403, {"error": "only sentinel may call this sandbox"})
        return False

    def do_GET(self):
        if self.path == "/health":
            self.send_json(200, {"service": "sandbox", "ok": True, "sessions": runner.alive_sessions(),
                                 "software": software.describe()})
        elif self.path == "/skills":
            self.send_json(200, {"skills": list_skills()})
        elif self.path == "/journal" or self.path.startswith("/journal?"):
            self.send_json(200, {"entries": runner.recent_journal(journal_limit(self.path))})
        elif self.path == "/sessions":
            self.send_json(200, {"sessions": runner.describe_sessions()})
        elif self.path == "/processes":
            self.send_json(200, {"processes": processes.everything()})
        elif self.path.startswith("/files"):
            self._list_files()
        else:
            self.send_json(404, {"error": "not found"})

    def do_POST(self):
        data = self.read_json()
        if self.path in ("/exec", "/skills/run"):
            software.wait_checked()
        if self.path == "/exec":
            cmd = data.get("cmd", "")
            self._run(data, cmd, lambda heard: runner.run_command(
                cmd, data.get("session"), data.get("timeout", runner.DEFAULT_TIMEOUT_S), heard=heard))
        elif self.path == "/output":
            run = runs.find(data.get("run_id"))
            self.send_json(*(200, run.tell(int(data.get("at", 0)), int(data.get("timeout", 0)))) if run else
                           (404, {"error": "no such run"}))
        elif self.path == "/stop":
            self.send_json(200, {"stopped": runs.stop(data.get("run_id"))})
        elif self.path == "/skills":
            self._save_skill(data)
        elif self.path == "/skills/run":
            self._run_skill(data)
        else:
            self.send_json(404, {"error": "not found"})

    def _list_files(self):
        relative = self.path.split("path=", 1)[-1] if "path=" in self.path else ""
        target = os.path.realpath(os.path.join(runner.WORKSPACE, relative))
        inside = target == runner.WORKSPACE or target.startswith(runner.WORKSPACE + os.sep)
        if not inside or not os.path.isdir(target):
            self.send_json(400, {"error": "bad path"})
            return
        self.send_json(200, {"path": relative or "/", "entries": sorted(os.listdir(target))})

    def _save_skill(self, data):
        name = data.get("name", "")
        if not NAME_OK.match(name) or name.startswith("."):
            self.send_json(400, {"error": "bad skill name"})
            return
        os.makedirs(SKILLS_DIR, exist_ok=True)
        with open(os.path.join(SKILLS_DIR, name), "w", encoding="utf-8") as f:
            f.write(data.get("content", ""))
        self.send_json(200, {"saved": name})

    def _run_skill(self, data):
        name = data.get("name", "")
        if not NAME_OK.match(name):
            self.send_json(400, {"error": "bad skill name"})
            return
        path = os.path.join(SKILLS_DIR, name)
        if not os.path.isfile(path) and os.path.isfile(path + ".py"):
            # 调用方（前端斜杠技能、主 agent 工具）用的是不带后缀的名字
            path += ".py"
            name += ".py"
        if not os.path.isfile(path):
            self.send_json(404, {"error": f"no such skill: {name}"})
            return
        # -P: 脚本目录不进 sys.path，防 uuid.py 这类与标准库同名的技能自撞
        interpreter = "python3 -P" if name.endswith(".py") else "sh"
        args = data.get("args", "")
        self._run(data, f"{name} {args}", lambda heard: runner.run_command(
            f"{interpreter} {path} {args}", data.get("session"), data.get("timeout", runner.DEFAULT_TIMEOUT_S),
            label=f"skill:{name} {args}".strip(), heard=heard))

    def _run(self, data, cmd, work):
        """给了 run_id：最多等 wait_s 秒就先回，没跑完的拿着编号来 /output 接着听。没给：一直等到跑完。"""
        if not data.get("run_id"):
            self.send_json(200, finished(cmd, work(runner.Heard())))
            return
        run = runs.start(data["run_id"], lambda heard: finished(cmd, work(heard)))
        self.send_json(200, run.tell(0, float(data.get("wait_s", 1))))


def finished(cmd, result):
    """命令跑完之后：装过的软件记账，太长的输出截短。"""
    try:
        software.note(cmd)
    except (OSError, ValueError, subprocess.SubprocessError) as exc:   # 命令已经跑完了，记账失败不能算它失败
        print(f"[software] 没记上：{exc}", flush=True)
    clipped = runner.clip(result)
    return {**clipped, "output": clipped["output"] + software.remark()}


if __name__ == "__main__":
    os.makedirs(runner.WORKSPACE, exist_ok=True)
    os.makedirs(SKILLS_DIR, exist_ok=True)
    software.start()
    print("sandbox up", flush=True)
    try:
        ThreadingHTTPServer(("0.0.0.0", 8009), Handler).serve_forever()
    except KeyboardInterrupt:   # 停容器发的就是它，见 Dockerfile 的 STOPSIGNAL
        print("sandbox down", flush=True)
