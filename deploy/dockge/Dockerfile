# 官方 Dockge 1.5.0 + 状态如实的补丁（改了什么、为什么，见 honest_status.py）
FROM python:3.12-alpine AS patch
COPY --from=louislam/dockge:1.5.0 /app/backend/stack.ts /stack.ts
COPY honest_status.py /
RUN python3 /honest_status.py /stack.ts

FROM louislam/dockge:1.5.0
COPY --from=patch /stack.ts /app/backend/stack.ts
