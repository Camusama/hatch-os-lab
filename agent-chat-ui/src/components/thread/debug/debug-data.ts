/** 一轮运行记录的形状，与后端 agent/debug_view.py 对应。没有记录的字段后端不返回。 */
type Raw = Record<string, unknown>;
export interface Run {
  run_id: string;
  status?: string;
  outcome?: string;
  started_at?: string;
  finished_at?: string;
  duration_ms?: number;
  engine?: string;
  loop?: string;
  model?: string;
  resume?: boolean;
  paused_for_approval?: boolean;
  replica?: string;
  attempt?: number;
  langgraph_version?: string;
  subconversation_id?: string;
  raw?: Raw;
}
export interface LlmCall {
  message_id: string;
  model?: string;
  finish_reason?: string;
  usage?: {
    input_tokens?: number;
    output_tokens?: number;
    input_token_details?: { cache_read?: number };
  };
  step?: number;
  input_messages?: number;
  duration_ms?: number;
  tool_calls?: string[];
}
export interface ToolRun {
  tool_call_id: string;
  name: string;
  args?: Raw;
  result?: unknown;
  status?: string;
  duration_ms?: number;
  attempts?: number;
}
export interface DebugData {
  thread_id: string;
  message: Raw & { id: string; type: string };
  turn_messages: Raw[];
  runs: Run[];
  llm_calls: LlmCall[];
  tools: ToolRun[];
  totals: Record<string, number>;
  gates: (Raw & {
    at: string;
    action?: string;
    verdict?: string;
    level?: string;
    reason?: string;
  })[];
  approvals: { kind: string; checkpoint_id: string; value: unknown }[];
  errors: { at?: string; source: string; tool?: string; error: unknown }[];
  pace: { at: string; from?: string | null; to: string; reason?: string }[];
  checkpoints: (Raw & { checkpoint_id: string })[];
  events: {
    id: number;
    at: string;
    kind: string;
    step?: number;
    payload: Raw;
  }[];
}
