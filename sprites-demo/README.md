# sprites-demo — Fly.io Sprites 本尊参考实现

高策《为什么 Agent 需要持久化运行环境，从 Fly.io Sprites 说起》
（https://gaocegege.com/Blog/genai/fly-sprites）里讲的持久化运行环境，
其商业本尊就是 Fly.io Sprites。这个目录把本尊在用户自己的 Fly.io 账号上
真实跑一遍：创建 → 干活 → 检查点 → 恢复 → 冷启动持久性 → Fork，
每一步的真实输出和耗时都落在 `evidence/` 里，作为我们自研两条线
（本地 livedisk、云端 DO+R2）的对照基准。

## 当前状态（2026-12-26）：卡在开通，不是卡在代码

demo 脚本已写好并通过预检门，但**全流程还没跑通**，原因是账号侧未开通：

- 账号：`<主人的邮箱>`，org `marquez-yang`（personal）
- flyctl：`fly v0.5.42 darwin/arm64`，`fly auth whoami` 正常
- 账单：Billing status Current、Card on file、Legacy Hobby Plan
- 报错（`fly sprites list` 和 `fly sprites create` 都是这一条）：

  > sprites not enabled for this organization. Visit
  > https://fly.io/dashboard/marquez-yang/sprites to review Sprites
  > eligibility and setup. (status 401)

- 原始输出见 `evidence/2026-12-26-preflight.log`

开通动作只能在网页 dashboard 完成（CLI 没有 enable 子命令）。
用户在 https://fly.io/dashboard/marquez-yang/sprites 开通后，
直接重跑下面的脚本即可，脚本的预检门会自动放行。

## 怎么重跑

```bash
cd ~/hatch-os-lab/sprites-demo
./run-demo.sh            # 全流程，结束默认销毁 Sprite 止损
KEEP=1 ./run-demo.sh     # 跑完保留（注意：醒着按秒计费，盘按 GB/月计费）
SPRITE_NAME=别的名 ./run-demo.sh
```

流程（脚本自动计时，每步输出进 `evidence/run-<时间>.log`）：

1. 预检：fly 版本、登录账号、Sprites 是否开通
2. `fly sprites create --skip-console hatch-sprites-demo`
3. 在机内写 `a.txt`（固定内容）和 `b.txt`（seq 1..5000），记录 sha256；
   跑一句 Python 证明是能干活的真机
4. `fly sprites checkpoint create --comment "demo baseline"`，解析出版本号
5. 破坏：删 a.txt、改 b.txt、新建 c.txt
6. `fly sprites restore --yes <版本>`，再比哈希：a/b 必须与第 3 步一致、c 必须消失
7. `fly sprites stop --cold` 后 `start`，验冷启动后文件完好
8. `fly sprites fork --checkpoint <版本> --name hatch-sprites-demo-fork`，
   验 Fork 机文件与检查点一致、且在 Fork 里的改动不回流原机
9. 默认销毁原机与 Fork 机（`destroy --yes --wait`）

## 与自研两条线的对照

| | Sprites 本尊（本目录） | livedisk（`livedisk/v1/`） | DO + R2（`livedisk/cf/`） |
|---|---|---|---|
| 定位 | 商业成品，租来用 | 本地 Mac 自研复刻 | 云端 API 层自研 |
| 盘的后端 | Fly 的对象存储（SBD：NBD → ext4） | 自己的 R2 桶，内容寻址块 | R2 存块，DO 管元数据/世代 |
| 检查点 | 平台原生，官方称约 300ms | manifest 世代 + head CAS | DO 里记世代 |
| 休眠/唤醒 | 原生：闲置自动停、请求唤醒 | 靠容器启停模拟 | 无常驻进程，API 按需 |
| Fork | 原生 `fork` 子命令 | 子对话 Fork 是另一套实现 | 未做 |
| 单写者 | 平台保证 | 租约 + flock 自保 | DO 单线程串行，天生解决 |
| 成本 | 按秒算力 + $0.50/GB·月（醒）等 | 只有 R2 请求/存储费 | Worker/DO/R2 用量费 |
| 可控性 | 黑盒，内部实现不公开 | 全白盒 | 全白盒（托管层除外） |

一句话：本尊强在生命周期（休眠唤醒、检查点、Fork 全是原生），
我们强在治理层和白盒；这个 demo 的意义是拿本尊当基准量差距。

## 实测限制（只写跑过的）

- 创建/检查点/恢复/Fork 的耗时：**尚未实测**（卡在开通，见上）。
  官方口径（文档转述，未验）：检查点约 300ms、warm 唤醒约 1 秒。
- CLI 形态已实测确认：Sprites 已并入 flyctl 的 `fly sprites` 子命令
  （create / exec / checkpoint / restore / fork / stop / start / destroy），
  不必装独立 `sprite` CLI；本机 flyctl v0.5.42 的 `--help` 逐条核过。
- 计费提醒（官方文档口径）：算力按秒、盘醒着 $0.50/GB·月；
  所以脚本默认跑完销毁，`--wait` 等删净后名额才释放。
