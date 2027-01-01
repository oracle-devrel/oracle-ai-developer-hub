import { a2a, normalizeSourceChunk, streamReasoning } from "./api";
import { plainText } from "./text";
import type {
  A2AExchange,
  AgentCard,
  AskMode,
  CollectionKey,
  ReasoningResult,
  ReasoningStrategy,
  RunState,
  SourceChunk,
  TraceStage,
} from "./types";

export type RoleKey = "planner" | "researcher" | "reasoner" | "synthesizer";

// Keep recall across reloads without sharing the demo's identity across browsers.
function sessionUserId(): string {
  const key = "agentic-rag.user";
  const existing = sessionStorage.getItem(key);
  if (existing) return existing;
  const bytes = crypto.getRandomValues(new Uint8Array(16));
  const id = "web-" + Array.from(bytes, (b) => b.toString(16).padStart(2, "0")).join("");
  sessionStorage.setItem(key, id);
  return id;
}

export const USER_ID = sessionUserId();

const ROLE_ORDER: RoleKey[] = ["planner", "researcher", "reasoner", "synthesizer"];
const ROLE_NAMES: Record<RoleKey, string> = {
  planner: "Planner",
  researcher: "Researcher",
  reasoner: "Reasoner",
  synthesizer: "Synthesizer",
};
const DEFAULT_AGENT_IDS: Record<RoleKey, string> = {
  planner: "planner_agent_v1",
  researcher: "researcher_agent_v1",
  reasoner: "reasoner_agent_v1",
  synthesizer: "synthesizer_agent_v1",
};

export interface ExecuteOptions {
  mode: AskMode;
  query: string;
  collection: CollectionKey;
  model?: string;
  useLanggraph?: boolean;
  strategies?: ReasoningStrategy[];
  selectedStrategies?: string[];
  useRag?: boolean;
  totDepth?: number;
  consistencySamples?: number;
  reflectionTurns?: number;
  onUpdate: (run: RunState) => void;
}

function newTaskId(prefix = "ui"): string {
  const time = Date.now().toString(36);
  const rand = Math.random().toString(36).slice(2, 6);
  return `${prefix}-${time}-${rand}`;
}

function cleanMessage(message?: string): string {
  return (message ?? "")
    .replace(/[\p{Extended_Pictographic}\uFE0F]/gu, "")
    .replace(/\s+/g, " ")
    .trim();
}

export function idleStages(
  mode: AskMode,
  agents?: Partial<Record<RoleKey, AgentCard>>,
  strategies?: ReasoningStrategy[],
  selectedStrategies?: string[]
): TraceStage[] {
  if (mode === "standard") {
    return [
      { key: "retrieve", name: "Retrieve", status: "idle", detail: "Selected collection" },
      { key: "synthesize", name: "Synthesize", status: "idle", detail: "Answer from context" },
    ];
  }
  if (mode === "ensemble") {
    const names = new Map((strategies ?? []).map((item) => [item.key, item.name]));
    const selected = selectedStrategies?.length ? selectedStrategies : ["cot"];
    const stages: TraceStage[] = [
      { key: "retrieve", name: "Retrieve", status: "idle", detail: "RAG context" },
    ];
    for (const key of selected) {
      stages.push({
        key: `strategy-${key}`,
        name: names.get(key) ?? key,
        status: "idle",
        detail: "Strategy",
      });
    }
    if (selected.length > 1) {
      stages.push({ key: "vote", name: "Vote", status: "idle", detail: "Cluster responses" });
    }
    return stages;
  }
  return ROLE_ORDER.map((role) => ({
    key: role,
    name: ROLE_NAMES[role],
    agentId: agents?.[role]?.agent_id,
    status: "idle",
  }));
}

function baseRun(mode: AskMode, query: string, collection: CollectionKey): RunState {
  return {
    id: newTaskId(),
    mode,
    query,
    collection,
    taskId: newTaskId("web"),
    userId: USER_ID,
    status: "running",
    stages: [],
    answer: "",
    reasoningSteps: [],
    plan: "",
    sources: [],
    recalledMemories: [],
    startedAt: Date.now(),
  };
}

function emit(run: RunState, onUpdate: (run: RunState) => void): void {
  onUpdate({
    ...run,
    stages: run.stages.map((stage) => ({
      ...stage,
      items: stage.items ? [...stage.items] : undefined,
      chunks: stage.chunks ? [...stage.chunks] : undefined,
    })),
    sources: [...run.sources],
    reasoningSteps: [...run.reasoningSteps],
    recalledMemories: [...run.recalledMemories],
    ensemble: run.ensemble
      ? {
          ...run.ensemble,
          events: [...run.ensemble.events],
          strategies: run.ensemble.strategies.map((item) => ({ ...item })),
        }
      : undefined,
  });
}

function patchStage(run: RunState, key: string, patch: Partial<TraceStage>): void {
  run.stages = run.stages.map((stage) => (stage.key === key ? { ...stage, ...patch } : stage));
}

/** Calls /a2a and records the request and response on the stage that made it. */
async function relay(
  run: RunState,
  stageKey: string,
  method: string,
  params: Record<string, unknown>
): Promise<Record<string, unknown>> {
  const started = performance.now();
  const agentId = typeof params.agent_id === "string" ? params.agent_id : undefined;
  const record = (exchange: Omit<A2AExchange, "method" | "agentId" | "params" | "durationMs">) => {
    const entry: A2AExchange = {
      method,
      agentId,
      params,
      durationMs: performance.now() - started,
      ...exchange,
    };
    run.stages = run.stages.map((stage) =>
      stage.key === stageKey ? { ...stage, exchanges: [...(stage.exchanges ?? []), entry] } : stage
    );
  };
  try {
    const result = await a2a<Record<string, unknown>>(method, params);
    record({ result });
    return result;
  } catch (error) {
    record({ error: error instanceof Error ? error.message : String(error) });
    throw error;
  }
}

function failRun(run: RunState, error: unknown, onUpdate: (run: RunState) => void): void {
  const message = error instanceof Error ? error.message : String(error);
  run.status = "error";
  run.error = message;
  run.stages = run.stages.map((stage) =>
    stage.status === "running" ? { ...stage, status: "error", detail: message } : stage
  );
  emit(run, onUpdate);
}

function captureThread(run: RunState, result: Record<string, unknown>): void {
  const thread = result.memory_thread_id;
  if (typeof thread === "string" && thread.trim()) {
    run.memoryThreadId = thread;
  }
}

function sourceKey(chunk: SourceChunk): string {
  const metadata = chunk.metadata ?? {};
  const source = metadata.source ?? metadata.title ?? metadata.document_id ?? "";
  const pages = Array.isArray(metadata.page_numbers) ? metadata.page_numbers.join(",") : "";
  return `${String(source)}|${pages}|${chunk.content.slice(0, 100)}`;
}

function appendUniqueSources(target: SourceChunk[], incoming: SourceChunk[]): void {
  const seen = new Set(target.map(sourceKey));
  for (const chunk of incoming) {
    const key = sourceKey(chunk);
    if (!seen.has(key)) {
      seen.add(key);
      target.push(chunk);
    }
  }
}

function extractSources(raw: unknown, collection: CollectionKey): SourceChunk[] {
  if (!Array.isArray(raw)) return [];
  const normalized = raw
    .map((item) => normalizeSourceChunk(item, collection))
    .filter((item): item is SourceChunk => item !== null);
  const unique: SourceChunk[] = [];
  appendUniqueSources(unique, normalized);
  return unique;
}

async function discoverRole(role: RoleKey): Promise<{ id: string; name: string; note?: string }> {
  const fallback = DEFAULT_AGENT_IDS[role];
  try {
    const result = await a2a<{ agents?: AgentCard[] }>("agent.discover", {});
    const cards = (result.agents ?? []).filter((card) =>
      String(card.agent_id ?? "").startsWith(`${role}_agent`)
    );
    if (!cards.length) {
      return {
        id: fallback,
        name: fallback,
        note: `No ${role} agent discovered; using ${fallback}`,
      };
    }
    const card = cards.find((item) => String(item.agent_id).endsWith("_v1")) ?? cards[0];
    return { id: card.agent_id, name: card.name || card.agent_id };
  } catch (error) {
    const message = error instanceof Error ? error.message : String(error);
    return {
      id: fallback,
      name: fallback,
      note: `Discovery failed (${message}); using ${fallback}`,
    };
  }
}

async function executeA2AChain(
  query: string,
  collection: CollectionKey,
  onUpdate: (run: RunState) => void
): Promise<void> {
  const run = baseRun("a2a", query, collection);
  run.stages = idleStages("a2a");
  const started = Date.now();
  patchStage(run, "planner", { status: "running", detail: "Discovering agent" });
  emit(run, onUpdate);

  try {
    const planner = await discoverRole("planner");
    patchStage(run, "planner", {
      agentId: planner.id,
      note: planner.note,
      detail: "Planning the query",
    });
    emit(run, onUpdate);

    let plan = "";
    let steps: string[] = [];
    let lastError: unknown = null;
    for (let attempt = 1; attempt <= 3; attempt += 1) {
      try {
        const result = await relay(run, "planner", "agent.query", {
          agent_id: planner.id,
          query,
          context: [],
          task_id: run.taskId,
          user_id: run.userId,
        });
        captureThread(run, result);
        plan = String(result.plan ?? result.response ?? "");
        const rawSteps = Array.isArray(result.steps) ? result.steps : plan.split("\n");
        steps = rawSteps
          .map((item) => String(item).trim())
          .filter(Boolean)
          .slice(0, 4);
        if (steps.length) break;
      } catch (error) {
        lastError = error;
      }
    }
    if (!steps.length) {
      throw lastError instanceof Error ? lastError : new Error("Planner returned no steps");
    }
    patchStage(run, "planner", {
      status: "done",
      detail: undefined,
      output: plan || steps.join("\n"),
      items: steps,
    });
    emit(run, onUpdate);

    patchStage(run, "researcher", { status: "running", detail: "Discovering agent" });
    emit(run, onUpdate);
    const [researcher, reasoner] = await Promise.all([
      discoverRole("researcher"),
      discoverRole("reasoner"),
    ]);
    patchStage(run, "researcher", {
      agentId: researcher.id,
      note: researcher.note,
    });
    patchStage(run, "reasoner", {
      agentId: reasoner.id,
      note: reasoner.note,
    });

    const allFindings: SourceChunk[] = [];
    const reasoningSteps: string[] = [];

    for (let index = 0; index < steps.length; index += 1) {
      const step = steps[index];
      const stepLabel = `${index + 1}/${steps.length}`;
      patchStage(run, "researcher", {
        status: "running",
        detail: `Step ${stepLabel}: searching ${collection}`,
      });
      emit(run, onUpdate);

      const research = await relay(run, "researcher", "agent.query", {
        agent_id: researcher.id,
        query,
        step,
        context: [],
        collection,
        task_id: run.taskId,
        user_id: run.userId,
      });
      captureThread(run, research);
      const findings = extractSources(research.findings, collection);
      appendUniqueSources(allFindings, findings);
      patchStage(run, "researcher", {
        status: "running",
        detail: `Step ${stepLabel}: ${findings.length} chunks`,
        chunks: [...allFindings],
      });

      patchStage(run, "reasoner", {
        status: "running",
        detail: `Step ${stepLabel}: reasoning`,
      });
      emit(run, onUpdate);

      const reason = await relay(run, "reasoner", "agent.query", {
        agent_id: reasoner.id,
        query,
        step,
        context: findings,
        task_id: run.taskId,
        user_id: run.userId,
      });
      captureThread(run, reason);
      const conclusion = String(reason.conclusion ?? reason.response ?? "").trim();
      if (conclusion) reasoningSteps.push(conclusion);
      run.reasoningSteps = [...reasoningSteps];
      run.sources = [...allFindings];
      patchStage(run, "reasoner", { status: "running", items: [...reasoningSteps] });
      emit(run, onUpdate);
    }

    patchStage(run, "researcher", {
      status: "done",
      detail: undefined,
      output: `${allFindings.length} chunks across ${steps.length} steps`,
      chunks: [...allFindings],
    });
    patchStage(run, "reasoner", {
      status: "done",
      detail: undefined,
      items: [...reasoningSteps],
    });
    run.sources = [...allFindings];
    emit(run, onUpdate);

    patchStage(run, "synthesizer", { status: "running", detail: "Discovering agent" });
    emit(run, onUpdate);
    const synthesizer = await discoverRole("synthesizer");
    patchStage(run, "synthesizer", {
      agentId: synthesizer.id,
      note: synthesizer.note,
      detail: "Compiling final answer",
    });
    emit(run, onUpdate);

    const synthesis = await relay(run, "synthesizer", "agent.query", {
      agent_id: synthesizer.id,
      query,
      reasoning_steps: reasoningSteps,
      context: allFindings,
      task_id: run.taskId,
      user_id: run.userId,
    });
    captureThread(run, synthesis);
    const answer = String(synthesis.answer ?? synthesis.response ?? "No answer provided");
    patchStage(run, "synthesizer", {
      status: "done",
      detail: undefined,
      output: `${answer.length} characters synthesized`,
    });
    run.answer = answer;
    run.orchestration = "A2A chain";
    run.durationMs = Date.now() - started;
    run.status = "done";
    emit(run, onUpdate);
  } catch (error) {
    failRun(run, error, onUpdate);
  }
}

async function executeLocalCot(
  query: string,
  collection: CollectionKey,
  useLanggraph: boolean,
  onUpdate: (run: RunState) => void
): Promise<void> {
  const run = baseRun("cot", query, collection);
  run.stages = idleStages("cot");
  patchStage(run, "planner", {
    status: "running",
    detail: useLanggraph ? "Running LangGraph CoT pipeline" : "Running CoT pipeline",
  });
  emit(run, onUpdate);
  try {
    const result = await relay(run, "planner", "document.query", {
      query,
      collection,
      use_cot: true,
      use_langgraph: useLanggraph,
      max_results: 5,
      task_id: run.taskId,
      user_id: run.userId,
    });
    captureThread(run, result);
    const plan = String(result.plan ?? "");
    const planSteps = (Array.isArray(result.steps) ? result.steps.map(String) : plan.split("\n"))
      .map((item) => item.trim())
      .filter(Boolean);
    const reasoningSteps = Array.isArray(result.reasoning_steps)
      ? result.reasoning_steps.map((item) => String(item))
      : [];
    const sources = extractSources(result.context, collection);
    const answer = String(result.answer ?? result.response ?? "No answer provided");
    const recalled = Array.isArray(result.recalled_memories)
      ? result.recalled_memories.map((item) => String(item))
      : [];

    patchStage(run, "planner", {
      status: "done",
      detail: undefined,
      output: plan || "No plan returned",
      items: planSteps,
    });
    patchStage(run, "researcher", {
      status: "done",
      detail: undefined,
      output: `${sources.length} chunks retrieved`,
      chunks: sources,
    });
    patchStage(run, "reasoner", {
      status: "done",
      detail: undefined,
      items: reasoningSteps,
    });
    patchStage(run, "synthesizer", {
      status: "done",
      detail: undefined,
      output: `${answer.length} characters synthesized`,
    });
    run.plan = plan;
    run.reasoningSteps = reasoningSteps;
    run.sources = sources;
    run.recalledMemories = recalled;
    run.answer = answer;
    run.orchestration = String(result.orchestration ?? (useLanggraph ? "langgraph" : "classic"));
    run.checkpointBackend = result.checkpoint_backend
      ? String(result.checkpoint_backend)
      : undefined;
    run.durationMs = typeof result.duration_ms === "number" ? result.duration_ms : undefined;
    run.status = "done";
    emit(run, onUpdate);
  } catch (error) {
    failRun(run, error, onUpdate);
  }
}

async function executeStandard(
  query: string,
  collection: CollectionKey,
  onUpdate: (run: RunState) => void
): Promise<void> {
  const run = baseRun("standard", query, collection);
  run.stages = idleStages("standard");
  const started = Date.now();
  patchStage(run, "retrieve", {
    status: "running",
    detail: `Searching ${collection}`,
  });
  emit(run, onUpdate);
  try {
    const result = await relay(run, "retrieve", "document.query", {
      query,
      collection,
      use_cot: false,
      max_results: 5,
      task_id: run.taskId,
      user_id: run.userId,
    });
    captureThread(run, result);
    const sources = extractSources(result.context, collection);
    const answer = String(result.answer ?? result.response ?? "No answer provided");
    patchStage(run, "retrieve", {
      status: "done",
      detail: undefined,
      output: `${sources.length} chunks from ${collection}`,
      chunks: sources,
    });
    patchStage(run, "synthesize", {
      status: "done",
      detail: undefined,
      output: `${answer.length} characters synthesized`,
    });
    run.sources = sources;
    run.answer = answer;
    run.orchestration = "standard";
    run.durationMs =
      typeof result.duration_ms === "number" ? result.duration_ms : Date.now() - started;
    run.status = "done";
    emit(run, onUpdate);
  } catch (error) {
    failRun(run, error, onUpdate);
  }
}

async function executeEnsemble(options: ExecuteOptions): Promise<void> {
  const {
    query,
    collection,
    model,
    strategies,
    selectedStrategies,
    useRag = true,
    totDepth = 3,
    consistencySamples = 3,
    reflectionTurns = 3,
    onUpdate,
  } = options;
  const selected = selectedStrategies?.length ? selectedStrategies : ["cot"];
  const names = new Map((strategies ?? []).map((item) => [item.key, item.name]));
  const run = baseRun("ensemble", query, collection);
  run.stages = idleStages("ensemble", undefined, strategies, selected);
  run.ensemble = {
    events: [],
    strategies: selected.map((key) => ({
      key,
      name: names.get(key) ?? key,
      status: "idle",
    })),
  };
  const started = Date.now();
  patchStage(run, "retrieve", {
    status: "running",
    detail: `Retrieving context from ${collection}`,
  });
  emit(run, onUpdate);

  const updateStrategy = (
    key: string,
    patch: Partial<{ status: TraceStage["status"]; output?: string; detail?: string }>
  ) => {
    if (run.ensemble) {
      run.ensemble.strategies = run.ensemble.strategies.map((item) =>
        item.key === key
          ? {
              ...item,
              status: patch.status ?? item.status,
              response: patch.output ?? item.response,
            }
          : item
      );
    }
    patchStage(run, `strategy-${key}`, patch);
  };

  try {
    let finalResult: ReasoningResult | undefined;
    await streamReasoning(
      {
        query,
        strategies: selected,
        use_rag: useRag,
        collection,
        model,
        tot_depth: totDepth,
        consistency_samples: consistencySamples,
        reflection_turns: reflectionTurns,
      },
      (event) => {
        if (event.type === "error") {
          throw new Error(event.message ?? "Reasoning run failed");
        }
        if (event.type === "result" && event.result) {
          finalResult = event.result;
          return;
        }
        if (event.type !== "event") return;
        const message = cleanMessage(event.message);
        run.ensemble?.events.push({
          timestamp: event.timestamp,
          eventType: event.event_type,
          message,
        });
        if (event.event_type === "rag") {
          if (message.toLowerCase().includes("found")) {
            patchStage(run, "retrieve", {
              status: "running",
              detail: undefined,
              output: message,
            });
          } else {
            patchStage(run, "retrieve", { status: "running", detail: message });
          }
        } else if (event.event_type === "strategy_start") {
          const match = (strategies ?? []).find((item) => message.includes(item.name));
          if (match) updateStrategy(match.key, { status: "running" });
          patchStage(run, "retrieve", { status: "done" });
        } else if (event.event_type === "strategy_complete") {
          const match = (strategies ?? []).find((item) => message.includes(item.name));
          if (match) updateStrategy(match.key, { status: "done" });
        } else if (event.event_type === "strategy_error") {
          const match = (strategies ?? []).find((item) => message.startsWith(`${item.name}:`));
          if (match) updateStrategy(match.key, { status: "error", output: message });
        }
        emit(run, onUpdate);
      }
    );
    if (!finalResult) throw new Error("The reasoning ensemble returned no result");
    const result = finalResult;
    const sources = extractSources(result.rag_context?.chunks, collection);
    const allResponses = Array.isArray(result.all_responses) ? result.all_responses : [];
    const winnerKey = result.winner?.strategy;

    if (run.ensemble) {
      run.ensemble.strategies = run.ensemble.strategies.map((item) => {
        const response = allResponses.find((entry) => entry.strategy === item.key);
        return {
          ...item,
          status: response?.error ? "error" : "done",
          response: response?.response,
          durationMs: response?.duration_ms,
          isWinner: item.key === winnerKey,
        };
      });
      for (const item of run.ensemble.strategies) {
        const response = allResponses.find((entry) => entry.strategy === item.key);
        const plain = plainText(response?.response ?? "");
        const preview = plain.length > 160 ? `${plain.slice(0, 160)}…` : plain;
        patchStage(run, `strategy-${item.key}`, {
          status: response?.error ? "error" : "done",
          output: preview,
          detail: item.isWinner ? "Winner" : undefined,
        });
      }
    }
    const winnerName =
      run.ensemble?.strategies.find((item) => item.key === winnerKey)?.name ??
      winnerKey ??
      "Unknown";
    if (run.ensemble) run.ensemble.winner = winnerName;
    const votes = result.winner?.vote_count;
    patchStage(run, "vote", {
      status: "done",
      output:
        votes !== undefined ? `${winnerName} · ${votes}/${allResponses.length} votes` : winnerName,
    });
    patchStage(run, "retrieve", {
      status: "done",
      detail: undefined,
      output: `${sources.length} chunks retrieved`,
      chunks: sources,
    });
    run.sources = sources;
    run.answer = String(result.winner?.response ?? "");
    if (!run.answer) throw new Error("The winning strategy returned no answer");
    run.orchestration = "Reasoning ensemble";
    run.durationMs =
      typeof result.total_duration_ms === "number"
        ? result.total_duration_ms
        : Date.now() - started;
    run.status = "done";
    emit(run, onUpdate);
  } catch (error) {
    failRun(run, error, onUpdate);
  }
}

export async function executeRun(options: ExecuteOptions): Promise<void> {
  if (options.mode === "a2a") {
    await executeA2AChain(options.query, options.collection, options.onUpdate);
  } else if (options.mode === "cot") {
    await executeLocalCot(
      options.query,
      options.collection,
      Boolean(options.useLanggraph),
      options.onUpdate
    );
  } else if (options.mode === "standard") {
    await executeStandard(options.query, options.collection, options.onUpdate);
  } else {
    await executeEnsemble(options);
  }
}
