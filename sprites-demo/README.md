# sprites-demo — Fly.io Sprites 本尊参考实现

高策《为什么 Agent 需要持久化运行环境，从 Fly.io Sprites 说起》
（https://gaocegege.com/Blog/genai/fly-sprites）里讲的持久化运行环境，
其商业本尊就是 Fly.io Sprites。这个目录把本尊在用户自己的 Fly.io 账号上
真实跑一遍：创建 → 干活 → 检查点 → 恢复 → 冷启动持久性 → Fork，
每一步的真实输出和耗时都落在 `evidence/` 里，作为我们自研两条线
（本地 livedisk、云端 DO+R2）的对照基准。

## 当前状态（2026-12-26 21:21 PT）：已开通，全流程实测跑通

用户在 dashboard 处理好开通后，当晚重跑全流程一次通过（evidence/run-20261226-212124.log）：

- 账号：`<主人的邮箱>`（`fly auth whoami`）；创建输出里的组织名为 `ranciere`
- flyctl：`fly v0.5.42 darwin/arm64`
- 结果：创建 → 写文件记哈希 → 检查点 v1 → 破坏 → 恢复逐字节验（a/b 哈希一致、c.txt 消失）
  → stop --cold / start 冷启后文件完好 → Fork 验独立（Fork 机与检查点一致、改动不回流原机）
  → 两台均销毁，`fly sprites list` 为空，零计费残留
- 全程 35 秒（21:21:24 → 21:21:59），全部断言 PASS

此前两轮卡在 401（org 未开通）的留痕在 evidence/2026-12-26-preflight.log
和 evidence/create-retry-20261226-210746.log，开通生效后同一脚本未改一行直接跑通。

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
| 检查点 | 平台原生；实测 CLI 全程 1s（官方称约 300ms） | manifest 世代 + head CAS | DO 里记世代 |
| 休眠/唤醒 | 原生：闲置自动停、请求唤醒；实测冷停 2s、冷启 3s | 靠容器启停模拟 | 无常驻进程，API 按需 |
| Fork | 原生 `fork` 子命令 | 子对话 Fork 是另一套实现 | 未做 |
| 单写者 | 平台保证 | 租约 + flock 自保 | DO 单线程串行，天生解决 |
| 成本 | 按秒算力 + $0.50/GB·月（醒）等 | 只有 R2 请求/存储费 | Worker/DO/R2 用量费 |
| 可控性 | 黑盒，内部实现不公开 | 全白盒 | 全白盒（托管层除外） |

一句话：本尊强在生命周期（休眠唤醒、检查点、Fork 全是原生），
我们强在治理层和白盒；这个 demo 的意义是拿本尊当基准量差距。

## 实测限制（只写跑过的）

2026-12-26 实测（脚本秒级计时，evidence/run-20261226-212124.log）：

- 创建：CLI 自报 2.7s，脚本计时 3s
- 检查点 create：脚本计时 1s。官方称约 300ms——脚本是秒级粒度，
  分辨不到亚秒，只能确认「含网络往返全程约 1s」，300ms 本身未独立验。
- 恢复 restore：4s，恢复后 a.txt / b.txt 的 sha256 与检查点前逐字节一致，
  检查点后新建的 c.txt 消失
- stop --cold：2s；start 冷启动：3s，启动后文件完好。
  官方口径的 warm 唤醒约 1 秒未验——这次测的是冷停后启动，不是 warm 唤醒。
- Fork：2s，Fork 机文件与检查点一致，在 Fork 里的改动不回流原机
- 销毁：原机与 Fork 各 2s，销毁后 list 为空
- CLI 形态已实测确认：Sprites 已并入 flyctl 的 `fly sprites` 子命令
  （create / exec / checkpoint / restore / fork / stop / start / destroy），
  不必装独立 `sprite` CLI；本机 flyctl v0.5.42 的 `--help` 逐条核过。
- 计费提醒（官方文档口径）：算力按秒、盘醒着 $0.50/GB·月；
  所以脚本默认跑完销毁，`--wait` 等删净后名额才释放。
