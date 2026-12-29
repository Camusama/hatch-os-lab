#!/usr/bin/env python3
"""Voice 子 agent（Pipecat 1.19）：主 agent 的电话手，快慢脑双层。

快慢脑逻辑（电话场景的核心，不是单纯的语音输入输出）：
- 快脑：低延迟模型（magpie 的 haiku 档）坐在实时管道里，负责接话、垫场、
  闲聊和简单问答，要求是「立刻出声、不让对方等沉默」。
- 慢脑：主 agent（LangGraph，:2024，带沙箱/peer/全部工具，客户端在 slow_brain.py）是需要查证、
  精确计算、用工具、多步推理时的后台大脑。快脑判断一件事需要慢脑时，
  调 consult_slow_brain 把任务原样交出去，自己先垫一句话继续聊；
  慢脑办完把结果注入快脑上下文，通话空闲时快脑主动播报，
  正忙着说话就等下一轮自然带出——对方永远不会对着沉默等一个慢系统。

管道：transport → Whisper STT（本地 MLX）→ 上下文聚合 → 快脑 LLM
      → Piper TTS（本地）→ transport。
耳朵和嘴都不出本机；快脑的模型调用走 magpie；慢脑就是主 agent 本人。

传输：浏览器测试走 runner 自带 SmallWebRTC 页（http://localhost:7860/client/）；
电话走 twilio 传输（序列化器已接好，凭据在本目录 .env，见 callserver.py 与 README）。

运行：.venv/bin/python bot.py（开发 runner 只绑本机，勿直接暴露公网）。
"""
import asyncio
import os
import time
from pathlib import Path

from dotenv import load_dotenv

_HERE = Path(__file__).resolve().parent
load_dotenv(_HERE / ".env")  # 本目录的 Twilio 等配置优先
load_dotenv(_HERE.parent / ".env")  # 主后端的 LLM_* 兜底（不覆盖已有的）

from pipecat.adapters.llm.schemas.function_schema import FunctionSchema
from pipecat.adapters.llm.schemas.tools_schema import ToolsSchema
from pipecat.audio.vad.silero import SileroVADAnalyzer
from pipecat.frames.frames import LLMRunFrame, TranscriptionFrame
from pipecat.pipeline.pipeline import Pipeline
from pipecat.pipeline.worker import PipelineParams, PipelineWorker
from pipecat.processors.aggregators.llm_context import LLMContext
from pipecat.processors.aggregators.llm_response_universal import (
    LLMAssistantAggregatorParams,
    LLMContextAggregatorPair,
    LLMUserAggregatorParams,
)
from pipecat.processors.frame_processor import FrameProcessor
from pipecat.runner.types import RunnerArguments
from pipecat.runner.utils import create_transport
from pipecat.serializers.twilio import TwilioFrameSerializer
from pipecat.services.llm_service import FunctionCallParams
from pipecat.services.openai.llm import OpenAILLMService
from pipecat.services.piper.tts import PiperTTSService
from pipecat.services.whisper.stt import WhisperSTTService
from pipecat.transcriptions.language import Language
from pipecat.transports.base_transport import BaseTransport, TransportParams
from pipecat.transports.websocket.fastapi import FastAPIWebsocketParams
from pipecat.workers.runner import WorkerRunner

import call_prep
from slow_brain import SlowBrain
from twilio_gate import TwilioOnlyWebSockets

FAST_MODEL = os.getenv("FAST_BRAIN_MODEL", "claude/claude-haiku-5-5")
QUIET_S = 2.5   # 对方停嘴这么久，才算空闲、可以主动播报慢脑结果

FAST_PROMPT = """你是一通电话里的中文语音助理，你是「快脑」：负责即时对话，反应要快、话要短。
你背后还有一个「慢脑」——能查数据、用工具、做多步推理的主 agent，但它办事需要时间。
规则：
- 打招呼、闲聊、简单常识：你自己立刻回答，一两句口语，不要啰嗦，不用 markdown、不用列表。
- 凡是需要查证、精确计算、调用工具或多步处理的事（查订单、算账、问别人、查实时数据等），立刻调用 consult_slow_brain 把事情原样交出去，然后用一句话垫场（比如「好的，我帮您查一下，稍等」），继续和对方聊，不要沉默干等，更不要自己编答案。
- 收到【慢脑结果】开头的系统消息时，用一句简短口语把结果告诉对方。
- 没听清就请对方再说一遍。数字用适合朗读的说法。"""


CONSULT_TOOL = FunctionSchema(
    name="consult_slow_brain",
    description=(
        "把需要查证、精确计算、调用工具或多步处理的事情交给慢脑"
        "（主 agent）后台办理，它办完会把结果发回来。闲聊、打招呼"
        "和简单常识问答不要调用。"
    ),
    properties={
        "task": {
            "type": "string",
            "description": "要办的事情，用一句完整的话描述，带上对方提到的关键信息",
        }
    },
    required=["task"],
)


class VoiceBrain:
    """快慢脑的接头：快脑的委派工具 + 慢脑结果的回注与播报。"""

    def __init__(self, context: LLMContext, brief: str = ""):
        self.context = context
        self.brief = brief
        self.slow = SlowBrain()
        self.last_user_ts = 0.0
        self.events = []  # ("delegated", task) / ("slow_result", text)，供验收

    async def consult(self, params: FunctionCallParams):
        task = str(params.arguments.get("task", "")).strip()
        self.events.append(("delegated", task))
        asyncio.create_task(self._run_slow(task, params))
        await params.result_callback(
            {
                "status": "已交给慢脑后台处理",
                "instruction": "先用一句话告诉对方你正在帮他处理（如『好的，我帮您查一下』），然后继续正常聊天，不要沉默等待；结果回来后你会收到【慢脑结果】系统消息，到时把结果告诉对方。",
            }
        )

    async def _run_slow(self, task: str, params: FunctionCallParams):
        try:
            result = await self.slow.ask(task, brief=self.brief)
        except Exception as e:
            result = (
                f"慢脑那边处理失败了（{type(e).__name__}），"
                "请向对方致歉并请他稍后再试。"
            )
        self.events.append(("slow_result", result))
        self.context.add_message(
            {
                "role": "system",
                "content": f"【慢脑结果】{result} 请用简短口语把这个结果告诉对方。",
            }
        )
        # 通话空闲（对方没在说话）时主动播报；正忙就等下一轮，对方说话时不抢话
        if time.time() - self.last_user_ts > QUIET_S:
            try:
                await params.pipeline_worker.queue_frames([LLMRunFrame()])
            except Exception:
                pass   # 通话刚好挂断；结果已在上下文里，不用再播


class ActivityProbe(FrameProcessor):
    """记录对方最近一次说话的时间，供慢脑结果判断能不能主动播报。"""

    def __init__(self, brain: VoiceBrain):
        super().__init__()
        self.brain = brain

    async def process_frame(self, frame, direction):
        await super().process_frame(frame, direction)
        if isinstance(frame, TranscriptionFrame):
            self.brain.last_user_ts = time.time()
        await self.push_frame(frame, direction)


def build_brain(goal: str = "", brief: str = ""):
    """组装快脑（带委派工具的 LLM 服务）+ 上下文 + 快慢脑接头。
    goal/brief 来自通话前的准备（聊天页里先谈好的上下文）：两者开场就进快脑
    上下文，brief 还会在每次委派慢脑时随任务一起带过去。"""
    fast = OpenAILLMService(
        api_key=os.environ["LLM_API_KEY"],
        base_url=os.environ["LLM_BASE_URL"],
        model=FAST_MODEL,
    )
    opening = [FAST_PROMPT]
    if goal:
        opening.append(f"本次通话的目标：{goal}。围绕这个目标交谈，办完后礼貌道别并挂断。")
    if brief:
        opening.append(f"通话背景（对方和事情的来龙去脉，供你参考，不要主动复述）：{brief}")
    context = LLMContext(
        messages=[{"role": "system", "content": text} for text in opening],
        tools=ToolsSchema(standard_tools=[CONSULT_TOOL]),
    )
    brain = VoiceBrain(context, brief=brief)
    fast.register_function(CONSULT_TOOL.name, brain.consult)
    return fast, context, brain


def transport_params(runner_args: RunnerArguments) -> dict:
    """两种接入：浏览器测试页走 webrtc，电话走 twilio 的媒体流。"""
    audio = dict(audio_in_enabled=True, audio_out_enabled=True)
    return {
        "webrtc": lambda: TransportParams(**audio, vad_analyzer=SileroVADAnalyzer()),
        "twilio": lambda: FastAPIWebsocketParams(
            **audio,
            vad_analyzer=SileroVADAnalyzer(),
            serializer=TwilioFrameSerializer(
                stream_sid=runner_args.websocket.stream_sid,
                call_sid=runner_args.websocket.call_sid,
                account_sid=os.getenv("TWILIO_ACCOUNT_SID", ""),
                auth_token=os.getenv("TWILIO_AUTH_TOKEN", ""),
            ),
        ),
    }


def build_pipeline(transport: BaseTransport, fast, context: LLMContext, brain: VoiceBrain) -> Pipeline:
    aggregators = LLMContextAggregatorPair(
        context,
        user_params=LLMUserAggregatorParams(),
        assistant_params=LLMAssistantAggregatorParams(),
    )
    return Pipeline(
        [
            transport.input(),
            WhisperSTTService(model="medium", language=Language.ZH),
            ActivityProbe(brain),
            aggregators.user(),
            fast,
            PiperTTSService(voice_id="zh_CN-huayan-medium"),
            transport.output(),
            aggregators.assistant(),
        ]
    )


async def bot(runner_args: RunnerArguments):
    """一次会话从接入到挂断。函数名与签名是 Pipecat runner 约定的入口。"""
    transport = await create_transport(runner_args, transport_params(runner_args))
    # 只有电话会话（websocket）才带上拨号前准备好的目标与背景；浏览器测试会话不带，避免串话
    is_phone_call = getattr(runner_args, "websocket", None) is not None
    goal, brief = call_prep.current() if is_phone_call else ("", "")
    fast, context, brain = build_brain(goal, brief)
    pipeline = build_pipeline(transport, fast, context, brain)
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
    from pipecat.runner.run import app, main

    app.add_middleware(TwilioOnlyWebSockets)
    main()
