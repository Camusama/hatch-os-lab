#!/usr/bin/env python3
"""Voice 子 agent（Pipecat 1.19）：主 agent 的电话手，快慢脑双层。

快慢脑逻辑（电话场景的核心，不是单纯的语音输入输出）：
- 快脑：低延迟模型（magpie 的 haiku 档）坐在实时管道里，负责接话、垫场、
  闲聊和简单问答，要求是「立刻出声、不让对方等沉默」。
- 慢脑：主 agent（LangGraph，:2024，带沙箱/peer/全部工具）是需要查证、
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
import json
import os
import time
from pathlib import Path

from dotenv import load_dotenv

_HERE = Path(__file__).resolve().parent
load_dotenv(_HERE / ".env")  # 本目录的 Twilio 等配置优先
load_dotenv(_HERE.parent / ".env")  # 主后端的 LLM_* 兜底（不覆盖已有的）

import aiohttp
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

FAST_MODEL = os.getenv("FAST_BRAIN_MODEL", "claude/claude-haiku-5-5")
SLOW_BRAIN_URL = os.getenv("SLOW_BRAIN_URL", "http://localhost:2024").rstrip("/")
# 慢脑接口要鉴权，本栈进程互调用内部令牌（见 src/agent/auth.py）
SLOW_BRAIN_AUTH = {"Authorization": f"Internal {os.getenv('INTERNAL_API_TOKEN', '')}"}

FAST_PROMPT = """你是一通电话里的中文语音助理，你是「快脑」：负责即时对话，反应要快、话要短。
你背后还有一个「慢脑」——能查数据、用工具、做多步推理的主 agent，但它办事需要时间。
规则：
- 打招呼、闲聊、简单常识：你自己立刻回答，一两句口语，不要啰嗦，不用 markdown、不用列表。
- 凡是需要查证、精确计算、调用工具或多步处理的事（查订单、算账、问别人、查实时数据等），立刻调用 consult_slow_brain 把事情原样交出去，然后用一句话垫场（比如「好的，我帮您查一下，稍等」），继续和对方聊，不要沉默干等，更不要自己编答案。
- 收到【慢脑结果】开头的系统消息时，用一句简短口语把结果告诉对方。
- 没听清就请对方再说一遍。数字用适合朗读的说法。"""


class SlowBrain:
    """慢脑客户端：主 agent（LangGraph）。语音通道共用一个持久线程，
    线程 id 存在 state/slow-thread.json，跨通话保留上下文。"""

    def __init__(self):
        self._thread_id = None

    def _ensure_thread(self) -> str:
        if self._thread_id:
            return self._thread_id
        state_file = _HERE / "state" / "slow-thread.json"
        try:
            self._thread_id = json.loads(state_file.read_text())["thread_id"]
            return self._thread_id
        except Exception:
            pass
        import urllib.request

        req = urllib.request.Request(
            SLOW_BRAIN_URL + "/threads",
            method="POST",
            data=json.dumps({"metadata": {"graph_id": "agent"}}).encode(),
            headers={"Content-Type": "application/json", **SLOW_BRAIN_AUTH},
        )
        with urllib.request.urlopen(req, timeout=15) as r:
            self._thread_id = json.loads(r.read())["thread_id"]
        state_file.parent.mkdir(exist_ok=True)
        state_file.write_text(json.dumps({"thread_id": self._thread_id}))
        return self._thread_id

    async def ask(self, task: str, brief: str = "") -> str:
        thread_id = self._ensure_thread()
        brief_part = f"【通话背景】{brief}\n" if brief else ""
        prompt = (
            brief_part
            + f"【来自电话语音通道】对方在电话里提出：{task}\n"
            "请办妥后用一两句简短的口语中文给出最终结果（电话里要念出来，"
            "不要 markdown、不要列表、不要解释过程）。"
        )
        payload = {
            "assistant_id": "agent",
            "input": {"messages": [{"type": "human", "content": prompt}]},
        }
        timeout = aiohttp.ClientTimeout(total=240)
        async with aiohttp.ClientSession(timeout=timeout) as sess:
            async with sess.post(
                f"{SLOW_BRAIN_URL}/threads/{thread_id}/runs/wait", json=payload,
                headers=SLOW_BRAIN_AUTH,
            ) as r:
                data = await r.json()
        texts = []
        for m in data.get("messages", []):
            if m.get("type") != "ai":
                continue
            c = m.get("content")
            if isinstance(c, str) and c.strip():
                texts.append(c.strip())
            elif isinstance(c, list):
                t = "".join(
                    b.get("text", "")
                    for b in c
                    if isinstance(b, dict) and b.get("type") == "text"
                ).strip()
                if t:
                    texts.append(t)
        return texts[-1] if texts else "（慢脑没有给出结果）"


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
        if time.time() - self.last_user_ts > 2.5:
            try:
                await params.pipeline_worker.queue_frames([LLMRunFrame()])
            except Exception:
                pass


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


def load_call_brief():
    """读 callserver 落盘的最近一次外呼准备（目标 + 背景简报），10 分钟内有效。"""
    try:
        latest = json.loads((_HERE / "state" / "latest-call.json").read_text())
        if time.time() - latest.get("ts", 0) < 600:
            return {
                "goal": latest.get("goal", ""),
                "brief": latest.get("brief", ""),
            }
    except Exception:
        pass
    return {"goal": "", "brief": ""}


def build_brain(goal: str = "", brief: str = ""):
    """组装快脑（带委派工具的 LLM 服务）+ 上下文 + 快慢脑接头。
    goal/brief 来自通话前的准备（3000 页面里先谈好的上下文）：goal 在开场就
    进快脑上下文，brief 则在每次委派慢脑时随任务一起带过去。"""
    fast = OpenAILLMService(
        api_key=os.environ["LLM_API_KEY"],
        base_url=os.environ["LLM_BASE_URL"],
        model=FAST_MODEL,
    )
    tools = ToolsSchema(
        standard_tools=[
            FunctionSchema(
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
        ]
    )
    context = LLMContext(
        messages=[{"role": "system", "content": FAST_PROMPT}], tools=tools
    )
    if goal:
        context.add_message(
            {
                "role": "system",
                "content": f"本次通话的目标：{goal}。围绕这个目标交谈，办完后礼貌道别并挂断。",
            }
        )
    if brief:
        context.add_message(
            {
                "role": "system",
                "content": f"通话背景（对方和事情的来龙去脉，供你参考，不要主动复述）：{brief}",
            }
        )
    brain = VoiceBrain(context, brief=brief)
    fast.register_function("consult_slow_brain", brain.consult)
    return fast, context, brain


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
    # 电话会话（websocket）开场前，先把 3000 页面里准备好的目标与背景读进来；
    # 浏览器测试会话不带，避免串话
    call_info = (
        load_call_brief()
        if getattr(runner_args, "websocket", None) is not None
        else {"goal": "", "brief": ""}
    )
    llm, context, brain = build_brain(
        goal=call_info["goal"], brief=call_info["brief"]
    )
    tts = PiperTTSService(voice_id="zh_CN-huayan-medium")

    aggregators = LLMContextAggregatorPair(
        context,
        user_params=LLMUserAggregatorParams(),
        assistant_params=LLMAssistantAggregatorParams(),
    )

    pipeline = Pipeline(
        [
            transport.input(),
            stt,
            ActivityProbe(brain),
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
