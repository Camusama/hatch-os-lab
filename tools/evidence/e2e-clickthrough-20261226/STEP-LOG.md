# Live click-through E2E, 2026-12-26 22:23-22:30 PT (agent-browser on http://localhost:3080, backend :2024)
Stack found healthy: :2024 ok, :3080/:3081 200, replica.896324.xyz 200. Nothing restarted. Code not changed.
1 PASS health. 2 PASS tool message -> sandbox_exec -> real output (HATCH_E2E_OK, Linux ... aarch64).
3 PASS /sha256 hello -> 2cf24dba...9824 (exit=0). 4 PASS all 14 Settings pages render with data (note: 检查点库 shows 不可达).
5 PASS (via chat; UI has no checkpoint button) created 20261227-062711-edf582 e2e-click-verify, listed first of 8.
Finding: opening http://127.0.0.1:3080 renders but never hydrates (Send stays disabled); localhost:3080 works.
Finding: 检查点库 不可达 because /api/system defaults AGENT_BACKEND_DIR to ~/agent-backend (missing); real file ~/hatch-os-lab/agent-backend/data/checkpoints.db exists (1.7MB).
