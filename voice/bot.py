#!/usr/bin/env python3
"""Voice 子 agent（Pipecat 1.19）：主 agent 的电话手。

形状（对照市面主流做法，Pipecat 的管道模型）：
  transport（WebRTC / Twilio 媒体流） → STT → 上下文聚合 → LLM → TTS → transport
- 大脑：复用主后端的 magpie 网关（OpenAI 兼容接口），配置读 ../.env 的 LLM_*，
  本目录不另存一份密钥。
- 耳朵：Whisper 本地跑（Apple Silicon 走 MLX），不把音频送任何云。
- 嘴：Piper 本地合成（中文语音 zh_CN-huayan-medium），同样不出本机。
- 浏览器测试：Pipecat 自带 runner 的 SmallWebRTC 页面（http://localhost:7860/client/）。
- 电话：runner 的 twilio 传输已按官方形状接好序列化器；拿到 Twilio 凭据后，
  在本目录 .env 填 TWILIO_ACCOUNT_SID / TWILIO_AUTH_TOKEN，并让 Twilio 的
  媒体流 wss 能到达本机（例如经 Cloudflare 隧道加一个主机名），即可拨打/接听
  真实电话，agent 本体不用改。

运行：.venv/bin/python bot.py（开发 runner 只绑本机，勿直接暴露公网）。
"""
import os
from pathlib import Path

from dotenv import load_dotenv

_HERE = Path(__file__).resolve().parent
load_dotenv(_HERE / ".env")  # 本目录的 Twilio 等配置优先
load_dotenv(_HERE.parent / ".env")  # 主后端的 LLM_* 兜底（不覆盖已有的）

from pipecat.audio.vad.silero import SileroVADAnalyzer
from pipecat.frames.frames import LLMRunFrame
from pipecat.pipeline.pipeline import Pipeline
from pipecat.pipeline.worker import PipelineParams, PipelineWorker
from pipecat.processors.aggregators.llm_context import LLMContext
from pipecat.processors.aggregators.llm_response_universal import (
    LLMAssistantAggregatorParams,
    LLMContextAggregatorPair,
    LLMUserAggregatorParams,
)
from pipecat.runner.types import RunnerArguments
from pipecat.runner.utils import create_transport
from pipecat.serializers.twilio import TwilioFrameSerializer
from pipecat.services.openai.llm import OpenAILLMService
from pipecat.services.piper.tts import PiperTTSService
from pipecat.services.whisper.stt import WhisperSTTService
from pipecat.transcriptions.language import Language
from pipecat.transports.base_transport import BaseTransport
from pipecat.transports.websocket.fastapi import FastAPIWebsocketParams
from pipecat.transports.base_transport import TransportParams
from pipecat.workers.runner import WorkerRunner

SYSTEM_PROMPT = """你是一个中文电话语音助理，正在和对方进行实时语音通话。
说话规则（语音场景，和打字完全不同）：
- 只说简短的口语短句，一次最多两三句；不用列表、不用 markdown、不用括号补充。
- 数字和时间用适合朗读的说法。
- 没听清就直接请对方再说一遍，不要猜。
- 对方交代的事情先复述确认，再答应去办；办不到的事直说。
- 通话结束时简短道别。"""


async def bot(runner_args: RunnerArguments):
    transport_params = {
        "webrtc": lambda: TransportParams(
            audio_in_enabled=True,
            audio_out_enabled=True,
            vad_analyzer=SileroVADAnalyzer(),
        ),
        "twilio": lambda: FastAPIWebsocketParams(
            audio_in_enabled=True,
            audio_out_enabled=True,
            vad_analyzer=SileroVADAnalyzer(),
            serializer=TwilioFrameSerializer(
                stream_sid=runner_args.websocket.stream_sid,
                call_sid=runner_args.websocket.call_sid,
                account_sid=os.getenv("TWILIO_ACCOUNT_SID", ""),
                auth_token=os.getenv("TWILIO_AUTH_TOKEN", ""),
            ),
        ),
    }
    transport: BaseTransport = await create_transport(
        runner_args, transport_params
    )

    stt = WhisperSTTService(model="medium", language=Language.ZH)
    llm = OpenAILLMService(
        api_key=os.environ["LLM_API_KEY"],
        base_url=os.environ["LLM_BASE_URL"],
        model=os.environ.get("LLM_MODEL", "claude/claude-opus-5-6"),
    )
    tts = PiperTTSService(voice_id="zh_CN-huayan-medium")

    messages = [{"role": "system", "content": SYSTEM_PROMPT}]
    # 电话外呼时，callserver 会把本次通话目标落在 state/latest-call.json；
    # websocket（电话）会话开场时把它注入上下文（浏览器测试会话不注入）
    if getattr(runner_args, "websocket", None) is not None:
        try:
            import json as _json
            import time as _time

            latest = _json.loads(
                (Path(__file__).resolve().parent / "state" / "latest-call.json")
                .read_text()
            )
            if _time.time() - latest.get("ts", 0) < 600 and latest.get("goal"):
                messages.append(
                    {
                        "role": "system",
                        "content": f"本次通话的目标：{latest['goal']}。围绕这个目标交谈，办完后礼貌道别并挂断。",
                    }
                )
        except Exception:
            pass
    context = LLMContext(messages=messages)
    aggregators = LLMContextAggregatorPair(
        context,
        user_params=LLMUserAggregatorParams(),
        assistant_params=LLMAssistantAggregatorParams(),
    )

    pipeline = Pipeline(
        [
            transport.input(),
            stt,
            aggregators.user(),
            llm,
            tts,
            transport.output(),
            aggregators.assistant(),
        ]
    )

    worker = PipelineWorker(pipeline, params=PipelineParams(allow_interruptions=True))

    @transport.event_handler("on_client_connected")
    async def on_client_connected(transport, client):
        context.add_message(
            {
                "role": "user",
                "content": "通话刚接通，请先用一句简短的中文向对方打招呼并自我介绍。",
            }
        )
        await worker.queue_frames([LLMRunFrame()])

    runner = WorkerRunner(handle_sigint=runner_args.handle_sigint)
    await runner.add_workers(worker)
    await runner.run()


if __name__ == "__main__":
    from pipecat.runner.run import main

    main()
