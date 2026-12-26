import { NextRequest, NextResponse } from "next/server";

// 页面语音模式的服务端转发：浏览器只跟本路由说话，
// 令牌（VOICE_API_TOKEN）只存在于服务端环境变量，转发到本机语音服务 :8091。
const BASE = process.env.VOICE_API_URL ?? "http://localhost:8091";
const TOKEN = process.env.VOICE_API_TOKEN ?? "";

export async function POST(req: NextRequest) {
  const body = await req.json().catch(() => null);
  if (!body || (body.action !== "stt" && body.action !== "tts")) {
    return NextResponse.json({ error: "bad request" }, { status: 400 });
  }
  const path = body.action === "stt" ? "/stt" : "/tts";
  const payload =
    body.action === "stt"
      ? { audio_b64: body.audio_b64 ?? "" }
      : { text: body.text ?? "" };
  try {
    const r = await fetch(`${BASE}${path}`, {
      method: "POST",
      headers: {
        "Content-Type": "application/json",
        "X-Voice-Token": TOKEN,
      },
      body: JSON.stringify(payload),
    });
    const data = await r.json().catch(() => ({}));
    return NextResponse.json(data, { status: r.status });
  } catch {
    return NextResponse.json(
      { error: "语音服务未运行（localhost:8091）" },
      { status: 502 },
    );
  }
}
