# Voice 子 agent（Pipecat）

主 agent 的电话手：一个 Pipecat 1.19 管道
`transport → Whisper STT → 上下文聚合 → LLM → Piper TTS → transport`。

- 大脑：magpie 网关（配置读 `../.env` 的 `LLM_*`，本目录不存密钥副本）
- 耳朵：Whisper medium 本地跑（Apple Silicon 走 MLX），音频不出本机
- 嘴：Piper 中文语音 `zh_CN-huayan-medium` 本地合成
- 打断/轮次：Silero VAD + Pipecat 的 turn 策略

## 运行

```sh
.venv/bin/python bot.py          # 语音本体 + 浏览器测试页，:7860
.venv/bin/python callserver.py   # 外呼面（TwiML + Twilio REST），127.0.0.1:8091
```

浏览器打开 http://localhost:7860/client/ 就能直接和它说话（麦克风在本机浏览器授权）。
主 agent 侧有 `voice_agent` 工具：`status` 查状态，`call` 发起外呼。

## 接 Twilio（拿到账号后照这个清单接）

1. 买一个 Twilio 号码（支持 Voice），在本目录建 `.env`：
   `TWILIO_ACCOUNT_SID` / `TWILIO_AUTH_TOKEN` / `TWILIO_NUMBER` / `VOICE_PUBLIC_BASE`
2. `VOICE_PUBLIC_BASE` 是 Twilio 能到达的公网 https 地址，需要两个入口：
   - `POST /twiml` 与 `POST /call` → 本机 :8091（callserver）
   - `wss /ws`（媒体流）→ 本机 :7860（bot runner 的 twilio 传输）
   用现有 Cloudflare 隧道加一个主机名即可（按路径分流或两个主机名）。
3. 重启 callserver 与 bot；主 agent 调 `voice_agent(action="call", number="+1...", goal="...")` 即外呼。
   通话目标经 TwiML 的 `<Parameter>` 与 `state/latest-call.json` 双路传给 bot。

注意：Pipecat 的开发 runner 只应绑本机/内网，不要裸奔暴露公网（2026 年有过 runner 暴露的
安全公告）；对公网只开隧道分流后的 /twiml 与 /ws 两个路径。
