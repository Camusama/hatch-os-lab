# Voice 子 agent（Pipecat）

主 agent 的电话手：一个 Pipecat 1.19 管道
`transport → Whisper STT → 上下文聚合 → LLM → Piper TTS → transport`。

快慢脑（电话场景的核心）：
- 快脑：低延迟模型（默认 claude/claude-haiku-5-5，env FAST_BRAIN_MODEL 可换），负责即时接话、垫场、闲聊、简单问答，不让对方对着沉默等。
- 慢脑：主 agent 本人（LangGraph :2024，env SLOW_BRAIN_URL 可换），语音通道共用一个持久线程（state/slow-thread.json）。需要查证、精确计算、用工具、多步处理的事，快脑调 consult_slow_brain 委派出去、先垫一句话继续聊；慢脑结果以【慢脑结果】系统消息回注快脑上下文，对方没在说话时主动播报，正说话就等下一轮带出。
- 验收：.venv/bin/python test_fast_slow.py（无音频端到端：委派→垫话→算准→播报）。

- 模型网关：magpie（配置读 `../.env` 的 `LLM_*`，本目录不存密钥副本）
- 耳朵：Whisper medium 本地跑（Apple Silicon 走 MLX），音频不出本机
- 嘴：Piper 中文语音 `zh_CN-huayan-medium` 本地合成
- 打断/轮次：Silero VAD + Pipecat 的 turn 策略

## 文件

| 文件 | 装什么 |
|---|---|
| `bot.py` | 通话管道与快脑：委派、垫场、播报 |
| `slow_brain.py` | 慢脑客户端：把事交给主 agent，拿回一句话 |
| `callserver.py` | 本机语音服务：识别、朗读、Twilio 拨号 |
| `twilio_gate.py` | 公网入口的门：`/twiml`、`/ws` 只认 Twilio 签名，没配好一律拒绝 |
| `call_prep.py` | 一次外呼的准备，callserver 写、bot 读 |
| `test_fast_slow.py` | 快慢脑端到端验收（要主后端在跑） |

## 运行

```sh
.venv/bin/python bot.py          # 语音本体 + 浏览器测试页，:7860
.venv/bin/python callserver.py   # 外呼面（TwiML + Twilio REST），127.0.0.1:8091
```

浏览器打开 http://localhost:7860/client/ 就能直接和它说话（麦克风在本机浏览器授权）。
主 agent 侧有 `voice_agent` 工具：`status` 查状态，`call` 发起外呼。

## 从聊天页发起外呼（上下文先行）

1. 在聊天页里先和主 agent 把背景谈好（对方是谁、要办什么、已确认的点）。
2. 让主 agent 打电话：它调 `voice_agent(action="call", number, goal, brief)`，
   brief 是它从当前线程整理出的背景简报。
3. callserver 把 goal+brief 落盘到 `state/latest-call.json`（`call_prep.py`，10 分钟内有效）；Twilio 接通后
   媒体流进来，bot 开场即把 goal+brief 注入快脑上下文；快脑每次委派慢脑时
   任务里都带着 brief，慢脑不用对方在电话里重说背景。
4. 公网入口 `voice.896324.xyz` 在 2026-12-29 撤下了（Twilio 还没接）。接的时候按下一节加回。

## 接 Twilio（拿到账号后照这个清单接）

1. 买一个 Twilio 号码（支持 Voice），在本目录建 `.env`：
   `TWILIO_ACCOUNT_SID` / `TWILIO_AUTH_TOKEN` / `TWILIO_NUMBER` / `VOICE_PUBLIC_BASE`
2. `VOICE_PUBLIC_BASE` 是 Twilio 能到达的公网 https 地址，需要两个入口：
   - `POST /twiml` → 本机 :8091（callserver）
   - `wss /ws`（媒体流）→ 本机 :7860（bot runner 的 twilio 传输）
   在 `~/.cloudflared/config.yml` 的最后一条 404 规则之前加回这两条，再重启隧道：
   ```yaml
   - hostname: voice.896324.xyz
     path: "^/ws$"
     service: http://127.0.0.1:7860
   - hostname: voice.896324.xyz
     path: "^/twiml$"
     service: http://127.0.0.1:8091
   ```
   域名记录用 `cloudflared tunnel route dns muse-replica voice.896324.xyz` 建。
   只放行这两个准确路径；`/call`、`/stt`、`/tts` 只在本机用。两个入口都验 Twilio 签名（`twilio_gate.py`），
   签名按 `VOICE_PUBLIC_BASE` 算，这个值要和 Twilio 实际访问的网址一字不差。
3. 重启 callserver 与 bot；主 agent 调 `voice_agent(action="call", number="+1...", goal="...")` 即外呼。
   通话目标经 TwiML 的 `<Parameter>` 与 `state/latest-call.json` 双路传给 bot。

注意：Pipecat 的开发 runner 只应绑本机/内网，不要裸奔暴露公网（2026 年有过 runner 暴露的
安全公告）；对公网只开隧道分流后的 /twiml 与 /ws 两个路径。
