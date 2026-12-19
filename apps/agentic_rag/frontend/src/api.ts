import type {
  A2AEnvelope,
  AgentCard,
  CollectionsResponse,
  ReasoningEvent,
  ReasoningStrategy,
  SettingsResponse,
  SourceChunk,
  SystemStatus,
  CollectionKey,
} from "./types";

async function errorDetail(response: Response): Promise<string> {
  const fallback = `Request failed (${response.status})`;
  try {
    const text = await response.text();
    if (!text) return fallback;
    try {
      const parsed = JSON.parse(text) as { detail?: unknown };
      if (typeof parsed.detail === "string") return parsed.detail;
      if (parsed.detail) return JSON.stringify(parsed.detail);
    } catch {
      return text.slice(0, 300) || fallback;
    }
    return text.slice(0, 300) || fallback;
  } catch {
    return fallback;
  }
}

async function apiJson<T>(path: string, init?: RequestInit): Promise<T> {
  const response = await fetch(path, init);
  if (!response.ok) throw new Error(await errorDetail(response));
  return (await response.json()) as T;
}

export function getSystemStatus(): Promise<SystemStatus> {
  return apiJson<SystemStatus>("/v1/system/status");
}

export function getCollections(): Promise<CollectionsResponse> {
  return apiJson<CollectionsResponse>("/v1/collections");
}

export function getSettings(): Promise<SettingsResponse> {
  return apiJson<SettingsResponse>("/v1/settings");
}

export function updateModel(
  modelName: string
): Promise<{ success: boolean; current_model: string }> {
  return apiJson("/v1/settings/model", {
    method: "PUT",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ model_name: modelName }),
  });
}

export function testModel(modelName: string): Promise<{ success: boolean; response: string }> {
  return apiJson("/v1/settings/test-model", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ model_name: modelName }),
  });
}

export function pullModel(modelName: string): Promise<{ success: boolean; message: string }> {
  return apiJson("/v1/settings/pull", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ model_name: modelName }),
  });
}

export function getReasoningStrategies(): Promise<{
  available: boolean;
  strategies: ReasoningStrategy[];
}> {
  return apiJson("/v1/reasoning/strategies");
}

export async function uploadPdf(
  file: File
): Promise<{ message: string; document_id?: string; chunks_processed?: number }> {
  const form = new FormData();
  form.append("file", file);
  return apiJson("/upload/pdf", { method: "POST", body: form });
}

export function ingestUrl(url: string): Promise<{
  success: boolean;
  message: string;
  chunks_processed: number;
  source: string;
}> {
  return apiJson("/v1/documents/url", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ url }),
  });
}

export function ingestRepo(repoPath: string): Promise<{
  success: boolean;
  message: string;
  chunks_processed: number;
  document_id?: string;
  source: string;
}> {
  return apiJson("/v1/documents/repo", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ repo_path: repoPath }),
  });
}

export async function a2a<T = Record<string, unknown>>(
  method: string,
  params: Record<string, unknown>
): Promise<T> {
  const response = await fetch("/a2a", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({
      jsonrpc: "2.0",
      method,
      params,
      id: `${method}-${Date.now()}`,
    }),
  });
  if (!response.ok) throw new Error(await errorDetail(response));
  const envelope = (await response.json()) as A2AEnvelope;
  if (envelope.error) {
    const message =
      typeof envelope.error === "string"
        ? envelope.error
        : (envelope.error.message ?? "A2A request failed");
    throw new Error(message);
  }
  const result = envelope.result ?? {};
  if (result && typeof result === "object" && "error" in result && result.error) {
    throw new Error(String(result.error));
  }
  return result as T;
}

export async function discoverAgentCards(): Promise<AgentCard[]> {
  const result = await a2a<{ agents?: AgentCard[] }>("agent.discover", {});
  return result.agents ?? [];
}

export async function getA2AHealth(): Promise<Record<string, unknown>> {
  const response = await fetch("/a2a/health");
  if (!response.ok) throw new Error(await errorDetail(response));
  const payload = (await response.json()) as A2AEnvelope & Record<string, unknown>;
  if (payload.result && typeof payload.result === "object") {
    return payload.result as Record<string, unknown>;
  }
  return payload as Record<string, unknown>;
}

export async function getMainAgentCard(): Promise<AgentCard> {
  return apiJson<AgentCard>("/agent_card");
}

export interface ReasoningRequest {
  query: string;
  strategies: string[];
  use_rag: boolean;
  collection: CollectionKey;
  model?: string;
  tot_depth?: number;
  consistency_samples?: number;
  reflection_turns?: number;
}

export async function streamReasoning(
  request: ReasoningRequest,
  onEvent: (event: ReasoningEvent) => void
): Promise<void> {
  const response = await fetch("/v1/reasoning/stream", {
    method: "POST",
    headers: {
      "Content-Type": "application/json",
      Accept: "text/event-stream",
    },
    body: JSON.stringify(request),
  });
  if (!response.ok || !response.body) {
    throw new Error(await errorDetail(response));
  }
  const reader = response.body.getReader();
  const decoder = new TextDecoder();
  let buffer = "";
  while (true) {
    const { value, done } = await reader.read();
    if (done) break;
    buffer += decoder.decode(value, { stream: true });
    let boundary = buffer.indexOf("\n\n");
    while (boundary !== -1) {
      const raw = buffer.slice(0, boundary);
      buffer = buffer.slice(boundary + 2);
      for (const line of raw.split("\n")) {
        if (!line.startsWith("data:")) continue;
        const data = line.slice(5).trim();
        if (!data) continue;
        try {
          onEvent(JSON.parse(data) as ReasoningEvent);
        } catch {
          // Ignore malformed SSE frames.
        }
      }
      boundary = buffer.indexOf("\n\n");
    }
  }
}

export function normalizeSourceChunk(raw: unknown, collection?: string): SourceChunk | null {
  if (!raw || typeof raw !== "object" || Array.isArray(raw)) return null;
  if (!("content" in raw) || typeof raw.content !== "string") return null;
  const metadata =
    "metadata" in raw &&
    raw.metadata &&
    typeof raw.metadata === "object" &&
    !Array.isArray(raw.metadata)
      ? (raw.metadata as Record<string, unknown>)
      : undefined;
  const score = "score" in raw && typeof raw.score === "number" ? raw.score : undefined;
  const distance =
    "distance" in raw && typeof raw.distance === "number" ? raw.distance : undefined;
  const rawCollection =
    "collection" in raw && typeof raw.collection === "string" ? raw.collection : undefined;
  return {
    content: raw.content,
    metadata,
    score,
    distance,
    collection: rawCollection ?? collection,
  };
}
