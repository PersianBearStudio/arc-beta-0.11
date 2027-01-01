/** Shapes returned by the A.R.C local API. */

export type ViewId =
  | "command"
  | "chat"
  | "voice"
  | "missions"
  | "plan"
  | "tools"
  | "memory"
  | "models"
  | "settings"
  | "security"
  | "projects"
  | "reports";

export type Risk = "low" | "medium" | "high" | "critical";
export type TaskStatus = "pending" | "blocked" | "ready" | "running" | "done" | "failed" | "skipped" | "awaiting_approval";

export interface StreamEvent {
  seq: number;
  kind: string;
  ts: number;
  session_id?: string | null;
  mission_id?: string | null;
  data: Record<string, any>;
}

export interface Health {
  ok: boolean;
  app: string;
  version: string;
  started: boolean;
  tools: number;
  providers: string[];
  engine?: string;
}

export interface KernelStatus {
  app: string;
  version: string;
  started: boolean;
  tools: number;
  providers: string[];
  memory: { mode: string; backend: string; dim: number; semantic_quality: string; note: string };
  active_missions: number;
  security: { approval_threshold: string; pending_approvals: number };
}

export interface Capability {
  state: "ready" | "degraded" | "unverified" | "missing_dependency" | "unconfigured" | "unsupported";
  label: string;
  detail: string;
  hint: string;
}

export interface DoctorReport {
  generated_at?: number;
  environment?: Record<string, any>;
  capabilities: Record<string, Capability>;
  database?: Record<string, any>;
  providers?: Array<Record<string, any>>;
  tools?: Record<string, any>;
  suggestions?: string[];
  blockers?: string[];
  can_run_missions?: boolean;
  rendered?: string;
}

export interface Session {
  id: string;
  title: string;
  summary: string;
  active_model?: string | null;
  message_count: number;
  archived: number;
  created_at: number;
  updated_at: number;
}

export interface Message {
  id: string;
  session_id: string;
  role: string;
  content: string;
  reasoning: string;
  mission_id?: string | null;
  tool_name?: string | null;
  model?: string | null;
  tokens_in: number;
  tokens_out: number;
  created_at: number;
  meta: Record<string, any>;
}

export interface Mission {
  id: string;
  goal: string;
  intent: string;
  kind: string;
  status: string;
  phase: string;
  complexity: string;
  plan: Record<string, any>;
  rationale: string;
  summary: string;
  iterations: number;
  tool_calls: number;
  tokens_in: number;
  tokens_out: number;
  cost_usd: number;
  error?: string | null;
  created_at: number;
  started_at?: number | null;
  finished_at?: number | null;
  updated_at: number;
}

export interface TaskRow {
  id: string;
  mission_id: string;
  seq: number;
  title: string;
  description: string;
  tool?: string | null;
  args: Record<string, any>;
  depends_on: any[];
  acceptance: string;
  status: TaskStatus;
  attempts: number;
  result?: string | null;
  evidence: string;
  error?: string | null;
  artifacts: Array<Record<string, any>>;
  started_at?: number | null;
  finished_at?: number | null;
}

export interface MissionDetail {
  mission: Mission;
  steps: TaskRow[];
  progress: Record<string, number>;
  observations: Array<Record<string, any>>;
  tool_calls: Array<Record<string, any>>;
  artifacts: Array<Record<string, any>>;
  cancellable?: boolean;
}

export interface ToolInfo {
  name: string;
  summary: string;
  risk: Risk;
  reversibility: string;
  requires: string[];
  timeout_s: number;
  tags: string[];
  parameters: Record<string, any>;
  model_visible: boolean;
  available: boolean;
  approval_required: boolean;
  stats: { calls: number; successes: number; failures: number; blocked: number; success_rate: number; avg_ms: number };
}

export interface ToolCallRow {
  id: string;
  tool: string;
  mission_id?: string | null;
  task_id?: string | null;
  args: Record<string, any>;
  ok: number;
  risk: string;
  output: string;
  error?: string | null;
  duration_ms: number;
  approved?: number | null;
  created_at: number;
}

export interface Note {
  id: string;
  kind: string;
  scope: string;
  title: string;
  content: string;
  tags: string[];
  salience: number;
  source: string;
  pinned: number;
  archived: number;
  use_count: number;
  last_used_at?: number | null;
  created_at: number;
  updated_at: number;
}

export interface RecallHit {
  note: Note;
  score: number;
  similarity: number;
  reasons: string[];
}

export interface Approval {
  id: string;
  tool: string;
  risk: Risk;
  summary: string;
  args: Record<string, any>;
  mission_id?: string | null;
  task_id?: string | null;
  requested_at: number;
  expires_at?: number | null;
  context?: string;
  preview?: string;
}

export interface ModelRow {
  id: string;
  label: string;
  roles: string[];
  context_window: number;
  supports_tools: boolean;
  supports_vision: boolean;
  quality: number;
  cost_in: number;
  cost_out: number;
  enabled: boolean;
}

export interface ProviderRow {
  id: string;
  label: string;
  kind: string;
  base_url: string;
  enabled: boolean;
  has_credentials: boolean;
  models: ModelRow[];
}

export interface PolicyAudit {
  capabilities: Record<string, { enabled: boolean; description: string }>;
  approval_threshold: string;
  require_approval: boolean;
  autonomous_mode: boolean;
  sandbox_roots: string[];
  denied_paths: string[];
  denied_commands: string[];
  limits: Record<string, number>;
  invariants: string[];
}

export interface Project {
  id: string;
  name: string;
  path: string;
  kind: string;
  stack: string[];
  description: string;
  meta: Record<string, any>;
  created_at: number;
  updated_at: number;
  last_opened?: number | null;
}

export interface ActivityItem {
  id: string;
  kind: "tool" | "phase" | "mission" | "approval" | "error" | "info";
  title: string;
  detail?: string;
  ok?: boolean;
  risk?: Risk;
  ts: number;
}

/** What a turn actually did, attached to the assistant message. */
export interface TraceStep {
  id?: string;
  title: string;
  description?: string;
  tool?: string | null;
  args?: Record<string, any>;
  status: string;
  result?: string | null;
  error?: string | null;
  duration_ms?: number;
  attempts?: number;
  /** Raw tool arguments streamed live while the model is still writing them. */
  stream?: string;
  artifacts?: Array<{ id?: string; kind: string; label: string; path: string }>;
}

export interface TraceReasoning {
  phase: string;
  text: string;
  /** Index of the step this thought led to (absent for understand/plan/verify/answer). */
  step?: number;
}

export interface LiveStatus {
  stage: string;
  role?: string;
  provider?: string;
  model?: string;
  ref?: string;
  tool?: string;
  attempt?: number;
  tools?: number;
  payload_bytes?: number;
  elapsed_s?: number;
  first_token_s?: number;
  from?: string;
  to?: string;
  reason?: string;
  error?: string;
  detail?: string;
  candidates?: string[];
  at?: number;
}

export interface Trace {
  phases?: string[];
  duration_s?: number;
  model?: string;
  usage?: { in?: number; out?: number; cost_usd?: number };
  reasoning?: TraceReasoning[];
  plan?: { rationale?: string; success_criteria?: string; tasks?: Array<Record<string, any>> };
  steps?: TraceStep[];
  artifacts?: Array<{ id?: string; kind: string; label: string; path: string }>;
  verdict?: { kind?: string; reason?: string; evidence?: string[] };
  intent?: { kind?: string; goal?: string };
}

export interface QuestionOption {
  label: string;
  description?: string;
}

export interface QuestionItem {
  header?: string;
  question: string;
  options?: QuestionOption[];
  multiple?: boolean;
}

export interface QuestionRequest {
  id: string;
  questions: QuestionItem[];
  session_id?: string | null;
  mission_id?: string | null;
  requested_at: number;
  expires_at?: number | null;
}