# Custom Agent 种子

`agents/<name>/AGENT.md` 是 Custom Agent 的定义格式：头部
`name:` / `description:` 两行，一行 `---`，其后是人格提示词。
运行时主 agent 从家目录 `agents/` 读它们（见
docs/agent-layer/05-agent-memory-continuity.md）。

本目录是仓库内的种子副本（researcher、summarizer，与线上
家目录里的现行版本一致）。装到家目录的方法：把每个
`<name>/AGENT.md` 通过家目录 API 写到 `agents/<name>/AGENT.md`
（POST /write，带 X-Home-Token；VM 停机时走暂存、开机落盘），
并建好 `agents/<name>/memory/notes.md`、`skills/`、`threads/`
三个子目录。改人格只改家目录里的现行版；改完同步回本目录，
让仓库始终留一份可复现的种子。
