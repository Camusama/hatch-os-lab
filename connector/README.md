# 本机连接器

原理、安全和边界见 [docs/local-connector.md](../docs/local-connector.md)。

```sh
sudo bash connector/root/install.sh                 # 一次性：建低权限账号、装执行器，要管理员密码
/usr/bin/python3 connector/hatch_connector.py pair  # 贴设置页「本地电脑」里的配对码
/usr/bin/python3 connector/hatch_connector.py run   # 常驻，Ctrl-C 停
/usr/bin/python3 connector/hatch_connector.py status
sudo bash connector/root/install.sh --uninstall     # 全部撤掉，工作文件夹留着
```

测试绝不能以主人的账号「停掉本账号全部进程」：2026-12-29 有一版执行器带了这样一条清理命令，测试时停掉了主人的所有程序。那条命令已删，不要加回来；`connector_tests.py` 会先扫代码，再起进程。
