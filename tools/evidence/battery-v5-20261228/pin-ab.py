"""假默认 context 对照：默认 context 指向一个只计数的假 socket，分别带/不带 DOCKER_HOST 跑设置页那几条命令。不接触 homelab。"""
import json, os, pathlib, socket, subprocess, threading, hashlib, re, shutil
d=pathlib.Path("/tmp/pinab/cfg"); shutil.rmtree(d,ignore_errors=True)
sock="/tmp/pinab/fake-default.sock"
if os.path.exists(sock): os.unlink(sock)
hits=[0]; s=socket.socket(socket.AF_UNIX); s.bind(sock); s.listen(50)
def serve():
    while True:
        c,_=s.accept(); hits[0]+=1; c.close()
threading.Thread(target=serve,daemon=True).start()
m=d/"contexts/meta"/hashlib.sha256(b"fake").hexdigest(); m.mkdir(parents=True)
(m/"meta.json").write_text(json.dumps({"Name":"fake","Metadata":{},"Endpoints":{"docker":{"Host":"unix://"+sock,"SkipTLSVerify":False}}}))
(d/"config.json").write_text(json.dumps({"currentContext":"fake","cliPluginsExtraDirs":["/opt/homebrew/lib/docker/cli-plugins"]}))
lab=os.path.expanduser("~/hatch-os-lab")
src=open(lab+"/agent-chat-ui/src/app/api/system/route.ts").read()
rel=re.search(r'DOCKER_HOST:\s*process\.env\.DOCKER_HOST \|\|\s*`unix://\$\{path\.join\(os\.homedir\(\), "([^"]+)"\)\}`',src).group(1)
base={k:v for k,v in os.environ.items() if not k.startswith("DOCKER_")}; base["DOCKER_CONFIG"]=str(d)
cmds=[["compose","ps","--format","json"],["volume","ls","--format","{{json .}}"],["logs","--tail","1","hatch-edge"]]
for name,env in (("改前：不带落点",base),("改后：带 route.ts 里的落点",{**base,"DOCKER_HOST":"unix://"+os.path.expanduser("~/"+rel)})):
    for c in cmds:
        hits[0]=0; p=subprocess.run(["docker",*c],cwd=lab,env=env,capture_output=True,text=True)
        print(f"{name} | docker {' '.join(c[:2])} | 退出码 {p.returncode} | 输出 {len(p.stdout.splitlines())} 行 | 碰默认 context {hits[0]} 次")
