#!/usr/bin/env python3
"""各端同一套真机检查：E2B、HatchOS VM、Sprites、装在 Sprites 里的 HatchOS 各在真机器上跑一遍同样的用例。
    agent-backend/.venv/bin/python tools/machine_check.py            各端同时跑，一两分钟
    agent-backend/.venv/bin/python tools/machine_check.py microvm    只跑一端：microvm / sandbox / cloud / hatch_cloud

用的是各端在用的那台主机器，不另开。只在自己的临时文件夹里写，跑完删掉；会让机器睡一次，
还会留一版底再退回去（工作文件夹整个回到检查开始那一刻），所以别在有任务跑着的时候用。
只经 integrations/provider.py 的接口办事，不认识哪一家；换一家新的，加进 providers.py 就能跑。"""
import os
import pathlib
import subprocess
import sys
import time
import uuid
from concurrent.futures import ThreadPoolExecutor

BACKEND = pathlib.Path(__file__).resolve().parents[1] / "agent-backend"
sys.path.insert(0, str(BACKEND / "src"))
from integrations.provider import STOPPED  # noqa: E402

ENDS = ("microvm", "sandbox", "cloud", "hatch_cloud")


def load_env() -> None:
    for line in (BACKEND / ".env").read_text().splitlines():
        key, eq, value = line.partition("=")
        if eq and not key.startswith("#"):
            os.environ.setdefault(key.strip(), value.strip().strip("'\""))


class Check:
    """一端的机器，和页面那边看到的同一批文件。"""

    def __init__(self, end: str):
        from agent.compute import providers
        self.machine = providers.hatchos() if end == "sandbox" else providers.cloud(end)
        self.area = self.machine.files("sandbox")
        self.end, self.dir, self.bad = end, f"zz-jiancha-{uuid.uuid4().hex[:6]}", 0

    def expect(self, what: str, got, want=True) -> None:
        self.bad += got != want
        print(f"{self.end:8} {'过  ' if got == want else '不过'} {what}" + ("" if got == want else f"：{got!r}，应该是 {want!r}"), flush=True)

    def run(self, cmd: str, timeout: int = 60) -> dict:
        return self.machine.exec("sandbox", cmd, timeout=timeout)

    def out(self, cmd: str) -> str:
        r = self.run(cmd)
        return r.get("error") or r["output"].strip()

    def read(self, name: str) -> dict:
        return self.area.read(f"workspace/{self.dir}/{name}")

    def write(self, name: str, text: str, **how) -> None:
        self.area.write(f"workspace/{self.dir}/{name}", text, **how)

    # -- 用例：每条都从上一条留下的样子接着做 --
    def commands(self) -> None:
        r = self.run(f"mkdir -p {self.dir} && cd {self.dir} && echo 机器写的 > a.txt; echo 正常; echo 出错 >&2; exit 3")
        self.expect("退出码和两路输出分开给", (r["exit"], r["stdout"].strip(), r["stderr"].strip()), (3, "正常", "出错"))
        self.expect("命令从 /workspace 开始", self.out("pwd"), "/workspace")
        self.expect("输出太长会说截断了", self.run("seq 9000")["truncated"])

    def time_limit(self) -> None:
        t0, name = time.monotonic(), f"jiancha{self.dir[-6:]}"
        r = self.run(f"echo 开始; bash -c 'exec -a {name} sleep 300'", 3)
        self.expect("到时限就停，已有的输出还在", (r["timed_out"], "开始" in r["stdout"], time.monotonic() - t0 < 40), (True, True, True))
        self.expect("那个程序真的没了", self.running(name), False)

    def running(self, name: str) -> bool:
        return self.out(f"pgrep -f '[{name[0]}]{name[1:]}' || echo 没有") != "没有"

    def stop_command(self) -> None:
        name, run_id = f"tingzhi{self.dir[-6:]}", uuid.uuid4().hex
        sleeper = f"bash -c 'exec -a {name} sleep 300'"
        with ThreadPoolExecutor(1) as pool:
            going = pool.submit(self.machine.exec, "sandbox", f"echo 开始; {sleeper} & {sleeper}", session="jiancha", timeout=60, run_id=run_id)
            time.sleep(6)
            self.expect("停得下", self.machine.stop_command("sandbox", run_id))
            r = going.result()
        self.expect("说的是被停了，已有的输出还在", (r.get("error"), r["stdout"].strip(), r["exit"]), (STOPPED, "开始", None))
        self.expect("它起的程序也没了", self.running(name), False)
        self.expect("停过之后照常能用", self.machine.exec("sandbox", "echo 好", session="jiancha")["stdout"].strip(), "好")

    def listen(self) -> None:
        """同一个编号再来一次，就是断线之后接着听走的那条路。"""
        run_id, said = uuid.uuid4().hex, []
        cmd = f"echo x >> {self.dir}/once; for i in 1 2 3 4 5 6; do echo 第$i; sleep 1; done; cat {self.dir}/once"
        with ThreadPoolExecutor(1) as pool:
            going = pool.submit(self.machine.exec, "sandbox", cmd, timeout=60, run_id=run_id,
                                tell=lambda text: said.append((time.monotonic(), text)))
            time.sleep(4)
            again = self.machine.exec("sandbox", cmd, timeout=60, run_id=run_id)
            r = going.result()
        whole = "".join(f"第{i}\n" for i in range(1, 7)) + "x\n"
        self.expect("边跑边听得到，一句不漏", ("".join(text for _, text in said), said[-1][0] - said[0][0] > 3), (whole, True))
        self.expect("接着听的拿到全部输出，命令只跑了一次", (r["stdout"], again["stdout"], again["exit"]), (whole, whole, 0))

    def network(self) -> None:
        look = "curl -s -o /dev/null -m 15 -w '%{http_code}' "
        self.expect("名单里的网站上得去", self.out(look + "https://pypi.org/simple/six/"), "200")
        self.expect("名单外的上不去", self.out(look + "https://example.com") == "200", False)

    def files(self) -> None:
        found = self.read("a.txt")
        self.expect("机器写的，页面读得到", found["content"], "机器写的\n")
        self.write("a.txt", "页面改的\n", expected=found["sha256"])
        self.write("b.txt", "页面新建的\n", new=True)
        self.expect("页面写的，机器读得到", self.out(f"cat {self.dir}/a.txt {self.dir}/b.txt"), "页面改的\n页面新建的")

    def skill(self) -> None:
        self.machine.save_skill("sandbox", f"{self.dir}.sh", 'echo "技能收到 $1"')
        self.expect("技能存得进、列得出", f"{self.dir}.sh" in [s["name"] for s in self.machine.skills("sandbox")])
        self.expect("技能跑得了", self.machine.run_skill("sandbox", f"{self.dir}.sh", "一").get("output", "").strip(), "技能收到 一")

    def sleep(self) -> None:
        self.expect("睡得下", (self.machine.stop("sandbox"), self.machine.is_up("sandbox")), (None, False))
        if self.end == "sandbox":   # 这一端的睡醒由后台管，命令和文件自己不叫醒它
            self.expect("叫得醒", self.start(), None)
        self.write("asleep.txt", "睡着时写的\n", new=True)
        self.expect("醒来读得到睡着时写的", self.out(f"cat {self.dir}/asleep.txt"), "睡着时写的")

    def start(self) -> str | None:
        why, until = self.machine.start("sandbox"), time.monotonic() + 30
        while not why and "error" in (found := self.machine.probe("sandbox")):
            if time.monotonic() > until:
                return found["error"]
            time.sleep(0.5)
        return why

    def restore(self) -> None:
        kept = self.machine.checkpoint("sandbox", "真机检查")["id"]
        self.expect("留底列得出来", kept in [c["id"] for c in self.machine.list_checkpoints("sandbox")])
        self.run(f"echo 改坏 > {self.dir}/a.txt; rm {self.dir}/b.txt")
        if self.end == "sandbox":
            self.machine.stop("sandbox")
        self.machine.restore("sandbox", kept)
        if self.end == "sandbox":
            self.start()
        self.expect("退得回去", self.out(f"cat {self.dir}/a.txt {self.dir}/b.txt"), "页面改的\n页面新建的")

    def new_machine(self) -> None:
        """装个工具、放个登录文件，换一台机器，再从外面把机器删掉：都还在。"""
        hatchos = self.end == "sandbox"
        if not hatchos and not getattr(self.machine, "renewable", False):
            return
        made = (f"pip install -q --force-reinstall cowsay 2>&1 | grep -v notice; mkdir -p ~/.{self.dir} && echo 登录过 > ~/.{self.dir}/token && chmod 600 ~/.{self.dir}/token;"
                f"ln {self.dir}/a.txt {self.dir}/hard; touch /tmp/{self.dir}")
        seen = f"cowsay -t ok | grep -c ok; cat ~/.{self.dir}/token; stat -c %a ~/.{self.dir}/token; stat -c %h {self.dir}/hard; cat {self.dir}/a.txt"
        want = "1\n登录过\n600\n2\n页面改的"
        self.out(made)
        self.fresh_hatchos() if hatchos else self.machine.renew("sandbox")
        self.expect("换一台：~ 里装的工具、登录文件、权限、硬链接都在", self.out(seen), want)
        self.expect("真的是另一台：放在 ~ 外面的没了", self.out(f"ls /tmp/{self.dir} 2>/dev/null || echo 没了"), "没了")
        if not hatchos:
            self.expect("机器被删掉", self.machine.destroy("sandbox"), None)
            self.expect("下一条命令自己开一台新的，都还在", self.out(seen), want)
        self.out(f"rm -r ~/.{self.dir}; pip uninstall -qy cowsay")

    def fresh_hatchos(self) -> None:
        """HatchOS VM 换一台：两个容器和本地缓存全删掉重建，~ 只能从 R2 回来。"""
        from integrations.hatchos import docker_cli
        cache = next(v for v in docker_cli.run("volume", "ls", "-q").split() if v.endswith("_home_cache"))
        docker_cli.run("compose", "rm", "-sf", "sandbox", "home", timeout=150)
        docker_cli.run("volume", "rm", cache)
        docker_cli.run("compose", "up", "-d", "home", timeout=150)
        self.expect("全新的一台起得来", self.start(), None)

    def clean(self) -> None:
        self.area.delete(f"workspace/{self.dir}", recursive=True)
        self.area.delete(f"skills/{self.dir}.sh")
        self.expect("页面删掉的，机器里也没了", self.out(f"ls {self.dir} >/dev/null 2>&1 || echo 没了"), "没了")

    def all(self) -> int:
        why = self.machine.missing() or (self.start() if self.end == "sandbox" else "")
        if why:
            self.expect("能用", why, "")
            return self.bad
        try:
            for step in (self.commands, self.time_limit, self.stop_command, self.listen, self.network, self.files, self.skill, self.sleep, self.restore, self.new_machine):
                t0 = time.monotonic()
                try:
                    step()
                except Exception as exc:
                    self.expect(f"{step.__name__} 没跑完", f"{type(exc).__name__}: {exc}", "")
                print(f"{self.end:8}      （{step.__name__} {time.monotonic() - t0:.0f} 秒）", flush=True)
        finally:
            self.clean()
        return self.bad


def main() -> int:
    wanted = sys.argv[1:] or list(ENDS)
    if len(wanted) == 1:
        load_env()
        return Check(wanted[0]).all()
    runs = [subprocess.Popen([sys.executable, __file__, end]) for end in wanted]
    bad = [end for end, run in zip(wanted, runs, strict=True) if run.wait()]
    print("不过：" + "、".join(bad) if bad else "各端全过" if wanted == list(ENDS) else "全过")
    return bool(bad)


if __name__ == "__main__":
    sys.exit(main())
