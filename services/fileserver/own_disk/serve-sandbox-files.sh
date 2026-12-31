#!/bin/bash
# 看着沙箱文件的接口：断了就拉起来。
while true; do
  env -u R2_ACCESS_KEY_ID -u R2_SECRET_ACCESS_KEY python3 /app/sandboxapi.py /export/sandbox || true
  echo "[sandbox-files] 接口断了，重新起"; sleep 1
done
