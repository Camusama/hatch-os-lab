# 用法: secb-probe.sh  —— 从公网网址与局域网地址各敲一遍，只发无凭据/错凭据请求
R=https://replica.896324.xyz A=https://api.896324.xyz V=https://voice.896324.xyz
code(){ curl -s -m 15 -o /dev/null -w '%{http_code}' "$@"; }
ws(){ code --http1.1 -m 5 -H 'Connection: Upgrade' -H 'Upgrade: websocket' -H 'Sec-WebSocket-Version: 13' -H 'Sec-WebSocket-Key: dGhlIHNhbXBsZSBub25jZQ==' "$@"; }
J='content-type: application/json'
echo "[公网] 前端"; for p in / /threads /login /api/hub/arch /api/vault /api/system /api/voice /api/threads/search /_next/mcp //_next/mcp /_next//mcp /%5Fnext/mcp /__nextjs_source-map /__nextjs_original-stack-frames; do echo "  GET $p $(code --path-as-is $R$p)"; done
echo "  POST /_next/mcp $(code -X POST -H "$J" -H 'accept: application/json, text/event-stream' -d '{"jsonrpc":"2.0","id":1,"method":"tools/list","params":{}}' $R/_next/mcp)"
echo "  WS HMR 无 Origin $(ws $R/_next/hmr) | 伪造本站 Origin $(ws -H "Origin: $R" "$R/_next/hmr?id=probe")"
echo "[公网] 后端"; for h in 'X-None: 1' 'Authorization: Bearer wrong' 'Authorization: Internal wrong'; do echo "  $h: /info $(code -H "$h" $A/info) | POST /threads/search $(code -X POST -H "$J" -H "$h" -d {} $A/threads/search) | POST /runs/wait $(code -X POST -H "$J" -H "$h" -d {} $A/runs/wait) | /hub/arch $(code -H "$h" $A/hub/arch) | /ok $(code -H "$h" $A/ok)"; done
echo "[公网] 语音"; for p in /twiml /call /stt /tts /; do echo "  POST $p 无凭据 $(code -X POST -d a=1 $V$p) | 错签名错口令 $(code -X POST -H 'X-Twilio-Signature: wrong' -H 'X-Voice-Token: wrong' -d a=1 $V$p)"; done; echo "  GET /health $(code $V/health)"
for p in /ws /ws/abc /ws-client /ws-client/x; do echo "  WS $p 无凭据 $(ws $V$p) | 错签名 $(ws -H 'X-Twilio-Signature: wrong' $V$p)"; done
IP=$(ipconfig getifaddr en0 || ipconfig getifaddr en1); echo "[局域网] 用本机局域网地址"; for p in 2024 3080 5002 8091 7860 3425 19090 18081 18082 18083 18088 2124; do echo "  :$p $(code -m 3 http://$IP:$p/)"; done
