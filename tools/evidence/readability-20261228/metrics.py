"""可读性数字：文件行数、函数行数、嵌套层数。用法：python3 metrics.py <仓库根>（TS 部分要该仓库装过前端依赖）"""
import ast, json, pathlib, subprocess, sys
ROOT = pathlib.Path(sys.argv[1]).resolve()
AREAS = {"后端 agent-backend/src": ["agent-backend/src"], "语音 agent-backend/voice": ["agent-backend/voice"],
         "服务 services/": ["services"], "工具 tools/": ["tools"], "前端 agent-chat-ui/src": ["agent-chat-ui/src"]}
NEST = (ast.If, ast.For, ast.AsyncFor, ast.While, ast.With, ast.AsyncWith, ast.Try)
FN = (ast.FunctionDef, ast.AsyncFunctionDef)

def depth(n, d=0):
    best = d
    for c in ast.iter_child_nodes(n):
        if isinstance(c, FN + (ast.ClassDef, ast.Lambda)): continue
        elif_ = isinstance(n, ast.If) and isinstance(c, ast.If) and n.orelse == [c]
        best = max(best, depth(c, d + (isinstance(c, NEST) and not elif_)))
    return best

def py(f):
    return [(n.end_lineno - n.lineno + 1, depth(n), n.name) for n in ast.walk(ast.parse((ROOT / f).read_text())) if isinstance(n, FN)]

TS = r"""
const ts=require('@typescript/typescript6'),fs=require('fs');const out={};
for(const f of process.argv.slice(1)){const s=ts.createSourceFile(f,fs.readFileSync(f,'utf8'),ts.ScriptTarget.Latest,true,f.endsWith('x')?ts.ScriptKind.TSX:ts.ScriptKind.TS);
const r=[];const L=p=>s.getLineAndCharacterOfPosition(p).line;
const isF=n=>ts.isFunctionDeclaration(n)||ts.isFunctionExpression(n)||ts.isArrowFunction(n)||ts.isMethodDeclaration(n);
const nest=n=>ts.isIfStatement(n)||ts.isForStatement(n)||ts.isForOfStatement(n)||ts.isWhileStatement(n)||ts.isTryStatement(n)||ts.isSwitchStatement(n);
const d=(n,k)=>{let b=k;ts.forEachChild(n,c=>{if(isF(c))return;const e=ts.isIfStatement(n)&&n.elseStatement===c;b=Math.max(b,d(c,k+(nest(c)&&!e?1:0)))});return b};
(function v(n){if(isF(n)&&n.body)r.push([L(n.end)-L(n.getStart())+1,d(n,0),(n.name||(n.parent&&n.parent.name)||{getText:()=>'(匿名)'}).getText()]);ts.forEachChild(n,v)})(s);out[f]=r}
console.log(JSON.stringify(out))"""

for area, dirs in AREAS.items():
    files = [f for f in subprocess.check_output(["git", "ls-files", *dirs], cwd=ROOT, text=True).split()
             if f.endswith((".py", ".ts", ".tsx")) and "/evidence/" not in f and (ROOT / f).exists()]
    lens = sorted(((len((ROOT / f).read_text().splitlines()), f) for f in files), reverse=True)
    if "chat-ui" in area:
        ui = ROOT / "agent-chat-ui"
        rel = [f.removeprefix("agent-chat-ui/") for f in files]
        fns = [(*x, f) for f, xs in json.loads(subprocess.check_output(["node", "-e", TS, *rel], cwd=ui)).items() for x in xs]
    else:
        fns = [(*x, f) for f in files for x in py(f)]
    fns.sort(key=lambda x: -x[0])
    print(f"\n## {area}\n文件 {len(files)} 个，共 {sum(l for l, _ in lens)} 行；函数 {len(fns)} 个，"
          f"超过 50 行 {sum(x[0] > 50 for x in fns)} 个、超过 80 行 {sum(x[0] > 80 for x in fns)} 个，嵌套 5 层及以上 {sum(x[1] >= 5 for x in fns)} 个")
    print("最长文件：" + "；".join(f"{f.split('/', 1)[1]} {l}" for l, f in lens[:5]))
    print("最长函数：" + "；".join(f"{n} {l}（{f.rsplit('/', 1)[1]}）" for l, _, n, f in fns[:8]))
    deep = sorted(fns, key=lambda x: -x[1])[:3]
    print("嵌套最深：" + "；".join(f"{n} {d} 层（{f.rsplit('/', 1)[1]}）" for _, d, n, f in deep))
