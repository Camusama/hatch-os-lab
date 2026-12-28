# 「安全存储」改成普通增删改查：报告（2026-12-27）

**结论：已在 :3080 主实例上线，五条要求都做了，页面验收项都通过。结论交派单方定。**

## 与派单描述不同的地方
- **revoked 旧条目实际是 7 条，不是 3 条**（截图只露出 3 条）。7 条都是 bestbuy.com、同一个打码账号
  `m***88@e***.com`，与 `demo-vault.sh` 每次运行写入的假账号吻合。按「页面最后是干净的」全部清掉。
- **有效条目有 4 条，不止 peer-link**：另有 bestbuy.com（`d***er@…`）、costco.com（`d***co@…`）两条登录和 `alice-link`。
  全部没动，清理前后和验收结束后逐条记录的 sha256 一致（`entries-before.txt`、`entries-after-purge.txt`、`entries-final.txt`）。

## 做了什么
| 要求 | 结果 |
|---|---|
| 1 只显示有效条目 | 删除 = 条目连同密文和 DEK 从 `entries.json` 移除，不留 revoked 行；审计里保留墓碑 `entry_deleted`。「通用」页的条目数也只算有效条目 |
| 2 增 | 标签 / 绑定站点 / 账号 / 密码。路径不变：页面 → 服务端路由 → authd 写入面，不经过 agent |
| 3 改 | 标签、绑定站点、账号可改；密码重新输入覆盖，留空不变 |
| 4 删 | 点了就删，没有二次确认；已发出的使用令牌同时作废 |
| 5 peer-link 为什么空 | **数据本身就是空的，不是渲染问题**，见下 |

authd 原来没有更新和删除接口，这次按 `docs/secure-vault-spec.md` 5.1 的 `UpdateEntry` / `DeleteEntry` 补上
（`/admin/entries/update`、`/admin/entries/delete`），替换原来的 `/admin/revoke`。
改站点、账号或密码时，authd 在盒内重新密封并换新 DEK，明文不出盒。
规格里删除前的 `pending_delete` 过渡状态没有做，是直接删除。

**peer-link**：它是 authd 首次启动时自动生成的连接密钥（`connection_secret`），用来给 agent 之间的投递签名，
不是网站登录，创建时账号和站点就写成空字符串。`alice-link` 同理。
页面改为一句说明，不再显示两个空栏，也不给编辑和删除按钮；服务端同样拒绝改动它们。

## 验收（:3080，内置浏览器真实点击）
| 项 | 结果 | 证据 |
|---|---|---|
| 清理后的列表 | 4 条有效条目，没有 revoked | `1-list-clean.png` |
| 新增测试条目 | 出现；页面里搜不到密码和完整账号。先故意填错站点格式，被拒且没有新增 | `2-added.png` |
| 改标签 | 生效，刷新后仍在；同时改了站点和密码 | `3-edited-after-reload.png`、`live-overwrite-check.txt` |
| 删除 | 刷新后消失 | `5-deleted-after-reload.png` |
| 深色 | 列表和编辑表单可读 | `4-dark-edit-form.png` |

其他检查：
- authd 新逻辑先在一次性容器、空卷里测，18 项全过（`authd-isolated-test.txt`）。
- `demo-vault.sh` 第 1–7 步在线上全过（`demo-vault.txt`）；它自己写入的假条目现在会删干净，不会再堆出 revoked。
- 测试用的假密码和假账号，在 hatch 容器日志、密钥卷、runtime 家目录、前端开发日志里都是零命中（`plaintext-search.txt`）。
- 审计哈希链完整；类型检查通过。改动文件剩余的 lint 报错是原有代码的，没有顺手改。

没有跑：`demo-vault.sh` 第 8 步（`demo.sh` + `agent.py` 回归），它会往生产家目录写文件。

## 需要知道的
1. **先不要存真密码。** authd 用的是教学版加密，管理口令是写在 compose 里的占位值（README 早已声明）。
   现在页面看起来像正式的密码管理器，更容易误用。
2. **:3080 监听所有网卡，`/api/vault` 没有登录校验。** 按代码看，能连到这台 Mac 该端口的人都能增删改条目（读不到密码）。
   没有从别的设备实测。以前就能新增和撤销，这次多了编辑和删除。没有改，留给派单方决定。
3. VPS 没有部署这次的改动。

## 部署与回滚
只重建了 `hatch-authd` 一个容器，其余容器没动。旧镜像标签 `hatchos/authd:pre-vault-crud-20261227`；
回滚时把它 `docker tag` 回 `hatchos/authd:2.0`，再 `docker compose up -d --no-deps --no-build authd`，前端代码要一起退回。
已删的 7 条假条目不可恢复，上线前的临时备份也已删除。

没有碰 homelab、kuma.db、`livedisk/`、公司电脑；没有读取或打印任何已存条目的密码；没有在用户的对话里发消息。
