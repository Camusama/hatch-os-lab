#!/usr/bin/env python3
"""上传的图片和 PDF 送给模型前的转换。不连模型和网络：
    cd agent-backend && env -i HOME=$HOME PATH=/usr/bin:/bin .venv/bin/python tests/attachments_tests.py
"""
import base64
import io
import os
import pathlib
import sys

os.environ["AGENT_LOOP_EVENTS_FILE"] = os.devnull
sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1] / "src"))
from langchain_core.language_models.fake_chat_models import GenericFakeChatModel  # noqa: E402
from langchain_core.messages import AIMessage, HumanMessage  # noqa: E402
from langchain_openai.chat_models.base import _convert_message_to_dict  # noqa: E402
from PIL import Image  # noqa: E402

from agent.nodes import attachments, compaction, engines  # noqa: E402

BAD = 0


def check(name, got, want=True):
    global BAD
    BAD += got != want
    print(("PASS  " if got == want else f"FAIL  {str(got)[:300]} != {want!r}  ") + name, flush=True)


def encoded(image, fmt="PNG", **options) -> str:
    out = io.BytesIO()
    image.save(out, fmt, **options)
    return base64.b64encode(out.getvalue()).decode()


def picture(data, mime="image/png", name="a.png"):
    """和界面 lib/attachments.ts 发来的一样"""
    return {"type": "image", "mimeType": mime, "data": data, "metadata": {"name": name}}


def pdf(data, name="a.pdf"):
    return {"type": "file", "mimeType": "application/pdf", "data": data, "metadata": {"filename": name}}


def text_pdf(*lines) -> str:
    """每行一页的最小 PDF"""
    kids = " ".join(f"{4 + 2 * i} 0 R" for i in range(len(lines)))
    objects = ["<</Type/Catalog/Pages 2 0 R>>", f"<</Type/Pages/Kids[{kids}]/Count {len(lines)}>>",
               "<</Type/Font/Subtype/Type1/BaseFont/Helvetica>>"]
    for i, line in enumerate(lines):
        body = f"BT /F1 24 Tf 40 100 Td ({line}) Tj ET"
        objects += [f"<</Type/Page/Parent 2 0 R/MediaBox[0 0 400 200]/Contents {5 + 2 * i} 0 R"
                    "/Resources<</Font<</F1 3 0 R>>>>>>", f"<</Length {len(body)}>>stream\n{body}\nendstream"]
    out, offsets = "%PDF-1.4\n", []
    for n, o in enumerate(objects, 1):
        offsets.append(len(out))
        out += f"{n} 0 obj{o}endobj\n"
    table = "".join(f"{o:010d} 00000 n \n" for o in offsets)
    out += (f"xref\n0 {len(objects) + 1}\n0000000000 65535 f \n{table}trailer<</Size {len(objects) + 1}/Root 1 0 R>>\n"
            f"startxref\n{out.index('xref') if 'xref' in out else len(out)}\n%%EOF")
    return base64.b64encode(out.encode()).decode()


def seen(*blocks):
    return attachments.for_model([HumanMessage(content=[{"type": "text", "text": "看看"}, *blocks], id="m1")])[0]


small = encoded(Image.new("RGB", (40, 30), "red"))
original = HumanMessage(content=[picture(small)], id="m1")
converted = attachments.for_model([original])[0]
check("图片换成标准格式，正文一字不差", converted.content, [{"type": "image", "base64": small, "mime_type": "image/png"}])
check("对话里存的原件没有被改", original.content, [picture(small)])
check("消息编号不变（压缩记录靠它对位）", converted.id, "m1")
check("经 OpenAI 客户端送出去是 image_url", _convert_message_to_dict(converted)["content"],
      [{"type": "image_url", "image_url": {"url": f"data:image/png;base64,{small}"}}])
plain = [HumanMessage(content="你好"), AIMessage(content="在")]
check("没有附件的消息原样返回", [a is b for a, b in zip(attachments.for_model(plain), plain)], [True, True])


def opened(block):
    return Image.open(io.BytesIO(base64.b64decode(block["base64"])))


photo = Image.new("RGB", (4000, 3000), "blue")
exif = Image.Exif()
exif[0x0112] = 6   # 手机竖着拍：横着存，标记「要转 90 度」
check("大照片缩小并按方向转正", opened(seen(picture(encoded(photo, "JPEG", exif=exif), "image/jpeg")).content[1]).size, (1176, 1568))
check("类型以内容为准，不信扩展名", seen(picture(small, "image/jpeg")).content[1]["mime_type"], "image/png")
broken = seen(picture(base64.b64encode(b"not an image").decode())).content[1]
check("坏图换成说明，不让整条对话从此报错", (broken["type"], "打不开" in broken["text"]), ("text", True))

two = seen(pdf(text_pdf("Invoice 7319", "Total 428"))).content
joined = "\n".join(b.get("text", "") for b in two)
check("PDF 每页的文字都在", ["Invoice 7319" in joined, "Total 428" in joined, "共 2 页" in joined], [True] * 3)
check("有文字的 PDF 不送图片", {b["type"] for b in two}, {"text"})
scan = io.BytesIO()
Image.new("RGB", (600, 800), "white").save(scan, "PDF", save_all=True,
                                           append_images=[Image.new("RGB", (600, 800), "white")] * 11)
scanned = seen(pdf(base64.b64encode(scan.getvalue()).decode())).content
check("扫描件给页面图片，到上限就停并说明",
      (sum(b["type"] == "image" for b in scanned), "只读了前 10 页" in scanned[1]["text"]), (10, True))
check("打不开的 PDF 换成说明", "打不开" in seen(pdf(base64.b64encode(b"junk").decode())).content[1]["text"])
long_pdf = seen(pdf(text_pdf(*["x" * 2000] * 40))).content
check("太长的 PDF 截到上限并说明", sum(len(b["text"]) for b in long_pdf) < 65_000 and "只读了前" in long_pdf[1]["text"])

noisy = picture("A" * 4_000_000, name="cat.png")
check("一张图不按 base64 长度算 token", compaction.estimate_tokens([HumanMessage(content=[noisy])]) < 2000)
check("摘要和事件里只写附件名", compaction.message_text(HumanMessage(content=[noisy])), '["[图片 cat.png]"]')

# ---- 三条循环送给模型的都是换过的
GOT = []


class Model(GenericFakeChatModel):
    def bind_tools(self, tools, **kw):
        return self

    def _generate(self, messages, *a, **kw):
        GOT.append(messages)
        return super()._generate(messages, *a, **kw)


def sent_to_model(engine, loop):
    os.environ["AGENT_LOOP"] = loop
    GOT.clear()
    graph = engines.ENGINES[engine].build(Model(messages=iter([AIMessage(content="好")])), [], "你是助手")
    out = graph.invoke({"messages": [{"type": "human", "content": [picture(small)]}]},
                       {"configurable": {"thread_id": "t"}})
    human = next(m for m in GOT[0] if m.type == "human")
    return human.content[0].get("base64") == small, out["messages"][0].content[0].get("data") == small


for engine, loop in (("langgraph", "omb"), ("toolcall", "omb"), ("langgraph", "legacy")):
    check(f"{engine}/{loop}：模型收到换过的，对话里留着原件", sent_to_model(engine, loop), (True, True))
print("失败", BAD, flush=True)
sys.exit(bool(BAD))
