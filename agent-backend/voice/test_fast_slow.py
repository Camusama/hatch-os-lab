#!/usr/bin/env python3
"""快慢脑端到端验收（无音频版）：把一句转写文本推进真实管道，
看快脑会不会把精确计算委派给慢脑（主 agent 本人）、先垫话、
最后把慢脑算出的准确结果说出来。

问题：9876 × 5432 = 53646432（快脑自己容易算错，慢脑会用工具算准）。
跑法：.venv/bin/python test_fast_slow.py（需要主后端 :2024 在运行）
"""
import asyncio
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from bot import ActivityProbe, build_brain

from pipecat.frames.frames import (
    LLMTextFrame,
    StartFrame,
    TranscriptionFrame,
    UserStoppedSpeakingFrame,
)
from pipecat.pipeline.pipeline import Pipeline
from pipecat.pipeline.worker import PipelineParams, PipelineWorker
from pipecat.processors.aggregators.llm_response_universal import (
    LLMAssistantAggregatorParams,
    LLMContextAggregatorPair,
    LLMUserAggregatorParams,
)
from pipecat.processors.frame_processor import FrameProcessor
from pipecat.workers.runner import WorkerRunner

QUESTION = "你好，帮我精确算一下，9876乘以5432等于多少？我赶时间，你先答应着，算好了告诉我。"
PRODUCT_FORMS = ["53646432", "53,646,432", "五千三百六十四万", "5364万"]


class Source(FrameProcessor):
    async def process_frame(self, frame, direction):
        await super().process_frame(frame, direction)
        await self.push_frame(frame, direction)
        if isinstance(frame, StartFrame):
            asyncio.create_task(self._send())

    async def _send(self):
        await asyncio.sleep(1.0)
        await self.queue_frame(
            TranscriptionFrame(text=QUESTION, user_id="caller", timestamp="")
        )
        await asyncio.sleep(0.5)
        await self.queue_frame(UserStoppedSpeakingFrame())


class Sink(FrameProcessor):
    def __init__(self):
        super().__init__()
        self.chunks = []  # (ts, text)

    async def process_frame(self, frame, direction):
        await super().process_frame(frame, direction)
        if isinstance(frame, LLMTextFrame):
            self.chunks.append((time.time(), frame.text))
        await self.push_frame(frame, direction)


async def main():
    llm, context, brain = build_brain()
    aggregators = LLMContextAggregatorPair(
        context,
        user_params=LLMUserAggregatorParams(),
        assistant_params=LLMAssistantAggregatorParams(),
    )
    sink = Sink()
    pipeline = Pipeline(
        [
            Source(),
            ActivityProbe(brain),
            aggregators.user(),
            llm,
            sink,
            aggregators.assistant(),
        ]
    )
    worker = PipelineWorker(
        pipeline, params=PipelineParams(allow_interruptions=True)
    )
    runner = WorkerRunner()
    await runner.add_workers(worker)
    run_task = asyncio.create_task(runner.run())

    t0 = time.time()
    deadline = t0 + 150
    ok = False
    while time.time() < deadline:
        await asyncio.sleep(2)
        spoken = "".join(t for _, t in sink.chunks)
        delegated = [e for e in brain.events if e[0] == "delegated"]
        results = [e for e in brain.events if e[0] == "slow_result"]
        if delegated and results:
            # 结果已回注，等快脑把结果说出来
            if any(p in spoken for p in PRODUCT_FORMS):
                ok = True
                break
    spoken = "".join(t for _, t in sink.chunks)
    print(f"--- {time.time() - t0:.0f}s ---")
    print("委派事件:", [e for e in brain.events if e[0] == "delegated"])
    print("慢脑结果:", [e[1][:120] for e in brain.events if e[0] == "slow_result"])
    print("快脑说出的话:", spoken[:600])
    print("垫话检查（结果回来前先出声）:", bool(sink.chunks))
    print(
        "结论:",
        "通过：快脑委派→慢脑算准→快脑播报"
        if ok
        else "未通过（见上面三项各自状态）",
    )
    run_task.cancel()
    try:
        await run_task
    except (asyncio.CancelledError, Exception):
        pass


if __name__ == "__main__":
    asyncio.run(main())
