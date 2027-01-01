export type CollectionKey = "PDF" | "Web" | "Repository" | "General";

export type AskMode = "a2a" | "cot" | "standard" | "ensemble";

export type StageStatus = "idle" | "running" | "done" | "error";

export interface CollectionCount {
  key: string;
  name: string;
  chunks: number;
}

export interface CollectionsResponse {
  vector_store: string;
  oracle_active: boolean;
  total_chunks: number;
  collections: CollectionCount[];
}

export interface SystemStatus {
  service: string;
  version: string;
  vector_store: string;
  oracle_active: boolean;
  model: string;
  specialized_agent_model: string;
  ollama_available: boolean;
  agent_memory_enabled: boolean;
  agent_memory_active: boolean;
  langgraph_enabled: boolean;
  reasoning_ensemble_available: boolean;
  event_logging_enabled: boolean;
  file_handler_available: boolean;
}

export interface SettingsResponse {
  model: {
    model_name: string;
    description?: string;
  };
  available_models: string[];
}

export interface SourceChunk {
  content: string;
  metadata?: Record<string, unknown>;
  score?: number;
  distance?: number;
  collection?: string;
}

/** One JSON-RPC call the browser made to /a2a while running a stage. */
export interface A2AExchange {
  method: string;
  agentId?: string;
  params: Record<string, unknown>;
  result?: Record<string, unknown>;
  error?: string;
  durationMs: number;
}

export interface TraceStage {
  key: string;
  name: string;
  agentId?: string;
  status: StageStatus;
  detail?: string;
  output?: string;
  items?: string[];
  chunks?: SourceChunk[];
  note?: string;
  exchanges?: A2AExchange[];
}

export interface AgentCard {
  agent_id: string;
  name: string;
  version: string;
  description: string;
  capabilities?: Array<{ name: string; description?: string }>;
  endpoints?: { base_url?: string };
  metadata?: Record<string, unknown>;
}

export interface ReasoningStrategy {
  key: string;
  name: string;
}

export interface ReasoningResponseItem {
  strategy?: string;
  response?: string;
  duration_ms?: number;
  /** True when the strategy failed; `response` then holds the reason. */
  error?: boolean;
}

export interface ReasoningResult {
  winner?: {
    strategy?: string;
    response?: string;
    vote_count?: number;
    duration_ms?: number;
  };
  all_responses?: ReasoningResponseItem[];
  rag_context?: {
    chunks?: SourceChunk[];
    sources?: string[];
    avg_score?: number;
  } | null;
  total_duration_ms?: number;
  voting_details?: unknown;
}

export interface ReasoningEvent {
  type: "event" | "result" | "error";
  timestamp?: string;
  event_type?: string;
  message?: string;
  result?: ReasoningResult;
}

export interface EnsembleStrategyState {
  key: string;
  name: string;
  status: StageStatus;
  response?: string;
  durationMs?: number;
  isWinner?: boolean;
}

export interface RunState {
  id: string;
  mode: AskMode;
  query: string;
  collection: CollectionKey;
  taskId: string;
  userId: string;
  status: "running" | "done" | "error";
  stages: TraceStage[];
  answer: string;
  reasoningSteps: string[];
  plan: string;
  sources: SourceChunk[];
  recalledMemories: string[];
  memoryThreadId?: string;
  orchestration?: string;
  checkpointBackend?: string;
  error?: string;
  durationMs?: number;
  ensemble?: {
    events: Array<{ timestamp?: string; eventType?: string; message: string }>;
    strategies: EnsembleStrategyState[];
    winner?: string;
  };
  startedAt: number;
}

export interface A2AEnvelope {
  jsonrpc?: string;
  result?: Record<string, unknown> | null;
  error?: { code?: number; message?: string; details?: string } | string | null;
  id?: string | number;
}
