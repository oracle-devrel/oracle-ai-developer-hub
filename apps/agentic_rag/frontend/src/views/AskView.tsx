import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { ArrowRight, ArrowUpRight, CircleDot } from "lucide-react";
import { discoverAgentCards, getReasoningStrategies } from "../api";
import { citedSources } from "../citations";
import { Markdown } from "../components/Markdown";
import { SourceStack } from "../components/SourceStack";
import { TracePanel } from "../components/TracePanel";
import { Keycap, Notice, SegmentedControl, formatDuration } from "../components/ui";
import { executeRun, idleStages, type RoleKey } from "../runs";
import type {
  AgentCard,
  AskMode,
  CollectionKey,
  CollectionsResponse,
  ReasoningStrategy,
  RunState,
  SystemStatus,
} from "../types";

const MODE_OPTIONS: Array<{ value: AskMode; label: string }> = [
  { value: "a2a", label: "A2A chain" },
  { value: "cot", label: "Local CoT" },
  { value: "standard", label: "Standard" },
  { value: "ensemble", label: "Ensemble" },
];

const COLLECTION_OPTIONS: Array<{ value: CollectionKey; label: string }> = [
  { value: "PDF", label: "PDF" },
  { value: "Web", label: "Web" },
  { value: "Repository", label: "Repository" },
  { value: "General", label: "General" },
];

const EXAMPLE_QUERIES: Array<{ query: string; meta: string }> = [
  { query: "What is machine learning?", meta: "General" },
  {
    query: "Explain the difference between supervised and unsupervised learning",
    meta: "PDF",
  },
  {
    query: "What are the benefits of using vector databases?",
    meta: "General",
  },
  {
    query:
      "Can you explain the DaGAN approach proposed in the Depth-Aware Generative Adversarial Network for Talking Head Video Generation article?",
    meta: "PDF",
  },
];

const MODE_LABELS: Record<AskMode, string> = {
  a2a: "A2A chain over four agents",
  cot: "Local Chain of Thought",
  standard: "Standard RAG",
  ensemble: "Reasoning ensemble",
};

function clamp(value: number, min: number, max: number): number {
  if (Number.isNaN(value)) return min;
  return Math.max(min, Math.min(max, Math.round(value)));
}

export function AskView({
  status,
  collections,
}: {
  status?: SystemStatus;
  collections?: CollectionsResponse;
}) {
  const [mode, setMode] = useState<AskMode>("a2a");
  const [collection, setCollection] = useState<CollectionKey>("PDF");
  const [query, setQuery] = useState("");
  const [run, setRun] = useState<RunState | null>(null);
  const [activeSource, setActiveSource] = useState<number | null>(null);
  const [agents, setAgents] = useState<Partial<Record<RoleKey, AgentCard>>>({});
  const [strategies, setStrategies] = useState<ReasoningStrategy[]>([]);
  const [strategiesAvailable, setStrategiesAvailable] = useState<boolean | null>(null);
  const [selectedStrategies, setSelectedStrategies] = useState<string[]>(["cot"]);
  const [useRag, setUseRag] = useState(true);
  const [useLanggraph, setUseLanggraph] = useState(false);
  const [totDepth, setTotDepth] = useState(3);
  const [consistencySamples, setConsistencySamples] = useState(3);
  const [reflectionTurns, setReflectionTurns] = useState(3);
  const textareaRef = useRef<HTMLTextAreaElement>(null);

  useEffect(() => {
    let cancelled = false;
    discoverAgentCards()
      .then((cards) => {
        if (cancelled) return;
        const next: Partial<Record<RoleKey, AgentCard>> = {};
        for (const role of ["planner", "researcher", "reasoner", "synthesizer"] as RoleKey[]) {
          const match =
            cards.find((card) => card.agent_id === `${role}_agent_v1`) ??
            cards.find((card) => card.agent_id.startsWith(`${role}_agent`));
          if (match) next[role] = match;
        }
        setAgents(next);
      })
      .catch(() => undefined);
    getReasoningStrategies()
      .then((result) => {
        if (cancelled) return;
        setStrategies(result.strategies);
        setStrategiesAvailable(result.available);
        if (result.available && result.strategies.length > 0) {
          setSelectedStrategies((current) => {
            const valid = current.filter((key) =>
              result.strategies.some((strategy) => strategy.key === key)
            );
            if (valid.length > 0) return valid;
            const cot = result.strategies.find((strategy) => strategy.key === "cot");
            return [cot?.key ?? result.strategies[0].key];
          });
        }
      })
      .catch(() => {
        if (!cancelled) setStrategiesAvailable(false);
      });
    return () => {
      cancelled = true;
    };
  }, []);

  useEffect(() => {
    if (status?.langgraph_enabled) setUseLanggraph(true);
  }, [status?.langgraph_enabled]);

  const isRunning = run?.status === "running";
  const ensembleUnavailable = mode === "ensemble" && strategiesAvailable === false;
  const ensembleLoading = mode === "ensemble" && strategiesAvailable === null;
  const canSubmit =
    query.trim().length > 0 && !isRunning && !ensembleUnavailable && !ensembleLoading;

  const idle = useMemo(
    () => idleStages(mode, agents, strategies, selectedStrategies),
    [mode, agents, strategies, selectedStrategies]
  );

  const submit = useCallback(
    async (value?: string) => {
      const text = (value ?? query).trim();
      if (!text || isRunning || ensembleUnavailable || ensembleLoading) return;
      if (mode === "ensemble" && selectedStrategies.length === 0) return;
      setQuery("");
      setActiveSource(null);
      await executeRun({
        mode,
        query: text,
        collection,
        model: status?.model,
        useLanggraph,
        strategies,
        selectedStrategies,
        useRag,
        totDepth,
        consistencySamples,
        reflectionTurns,
        onUpdate: setRun,
      });
    },
    [
      query,
      isRunning,
      ensembleUnavailable,
      ensembleLoading,
      mode,
      selectedStrategies,
      collection,
      status?.model,
      useLanggraph,
      strategies,
      useRag,
      totDepth,
      consistencySamples,
      reflectionTurns,
    ]
  );

  const handleKeyDown = (event: React.KeyboardEvent<HTMLTextAreaElement>) => {
    if (event.key === "Enter" && !event.shiftKey && !event.nativeEvent.isComposing) {
      event.preventDefault();
      void submit();
    }
  };

  const toggleStrategy = (key: string) => {
    setSelectedStrategies((current) =>
      current.includes(key) ? current.filter((item) => item !== key) : [...current, key]
    );
  };

  const sourceCount = run?.sources.length ?? 0;
  const cited = useMemo(() => citedSources(run?.answer ?? "", sourceCount), [run?.answer, sourceCount]);
  const activeStages = run ? run.stages : idle;
  const activeModeLabel = MODE_LABELS[run?.mode ?? mode];

  return (
    <div className="view-stack">
      <header className="page-header">
        <div>
          <h1 className="page-title">Ask the knowledge base</h1>
          <p className="page-subtitle">
            Query PDFs, web pages and repositories through the A2A agent chain, local CoT or a
            reasoning ensemble
          </p>
        </div>
      </header>

      <div className="ask-toolbar">
        <SegmentedControl
          label="Query mode"
          value={mode}
          options={MODE_OPTIONS}
          onChange={(value) => setMode(value)}
        />
        <label className="select-field">
          <span className="sr-only">Collection</span>
          <select
            value={collection}
            onChange={(event) => setCollection(event.target.value as CollectionKey)}
          >
            {COLLECTION_OPTIONS.map((option) => (
              <option key={option.value} value={option.value}>
                {option.label} collection
              </option>
            ))}
          </select>
        </label>
        {mode === "cot" && (
          <label className="checkbox-field">
            <input
              type="checkbox"
              checked={useLanggraph}
              onChange={(event) => setUseLanggraph(event.target.checked)}
            />
            <span>LangGraph checkpoint</span>
          </label>
        )}
        {mode === "ensemble" && (
          <label className="checkbox-field">
            <input
              type="checkbox"
              checked={useRag}
              onChange={(event) => setUseRag(event.target.checked)}
            />
            <span>Use RAG context</span>
          </label>
        )}
      </div>

      {mode === "ensemble" && (
        <section className="panel mode-options" aria-label="Ensemble settings">
          {ensembleUnavailable ? (
            <Notice tone="info">Reasoning ensemble is not available on this backend</Notice>
          ) : (
            <>
              <div className="strategy-row">
                <span className="field-label">Strategies</span>
                <div className="strategy-list" role="group" aria-label="Reasoning strategies">
                  {strategies.map((strategy) => {
                    const active = selectedStrategies.includes(strategy.key);
                    return (
                      <button
                        key={strategy.key}
                        type="button"
                        className={`strategy-chip ${active ? "is-active" : ""}`}
                        aria-pressed={active}
                        onClick={() => toggleStrategy(strategy.key)}
                      >
                        {strategy.name}
                      </button>
                    );
                  })}
                </div>
              </div>
              <div className="numeric-row">
                <label className="numeric-field">
                  <span>ToT depth</span>
                  <input
                    type="number"
                    min={1}
                    max={5}
                    value={totDepth}
                    onChange={(event) => setTotDepth(clamp(Number(event.target.value), 1, 5))}
                  />
                </label>
                <label className="numeric-field">
                  <span>Consistency samples</span>
                  <input
                    type="number"
                    min={1}
                    max={7}
                    value={consistencySamples}
                    onChange={(event) =>
                      setConsistencySamples(clamp(Number(event.target.value), 1, 7))
                    }
                  />
                </label>
                <label className="numeric-field">
                  <span>Reflection turns</span>
                  <input
                    type="number"
                    min={1}
                    max={5}
                    value={reflectionTurns}
                    onChange={(event) =>
                      setReflectionTurns(clamp(Number(event.target.value), 1, 5))
                    }
                  />
                </label>
                <p className="numeric-note">
                  Select one strategy for a direct run or several for voting
                </p>
              </div>
            </>
          )}
        </section>
      )}

      <div className="ask-layout">
        <div className="ask-main">
          {run ? (
            <article className="run-block">
              <div className="question-block">
                <p className="field-label">Question</p>
                <p className="question-text">{run.query}</p>
              </div>

              {run.status === "running" && (
                <div className="panel running-panel" aria-live="polite">
                  <CircleDot size={16} strokeWidth={1.5} className="running-icon" />
                  <span>Running {MODE_LABELS[run.mode]}</span>
                </div>
              )}

              {run.status === "error" && (
                <Notice tone="error">{run.error ?? "The query failed"}</Notice>
              )}

              {run.answer && (
                <section className="panel answer-panel" aria-live="polite">
                  <header className="panel-header">
                    <div>
                      <h2 className="panel-title">Answer</h2>
                      <p className="panel-subtitle">
                        {run.collection} collection
                        {run.durationMs !== undefined ? ` · ${formatDuration(run.durationMs)}` : ""}
                        {cited.size > 0 ? ` · cites ${cited.size} of ${sourceCount} sources` : ""}
                      </p>
                    </div>
                    {run.ensemble?.winner && (
                      <span className="panel-meta mono">
                        {run.stages.find((stage) => stage.key === "vote")?.output ??
                          run.ensemble.winner}
                      </span>
                    )}
                  </header>
                  <Markdown
                    citations={sourceCount}
                    activeCitation={activeSource}
                    onCitation={setActiveSource}
                  >
                    {run.answer}
                  </Markdown>
                  {run.reasoningSteps.length > 0 && (
                    <details className="disclosure">
                      <summary>
                        Reasoning steps <span className="mono">{run.reasoningSteps.length}</span>
                      </summary>
                      <ol className="reasoning-list">
                        {run.reasoningSteps.map((step, index) => (
                          <li key={`reasoning-${index}`}>{step}</li>
                        ))}
                      </ol>
                    </details>
                  )}
                </section>
              )}
            </article>
          ) : (
            <section className="panel start-panel">
              <h2 className="section-title">Start with a question</h2>
              <p className="section-copy">
                Each question is answered from the collection you choose. The trace records the
                agent stages, timings and memory thread beside the answer
              </p>
              <div className="example-list">
                {EXAMPLE_QUERIES.map((example) => (
                  <button
                    key={example.query}
                    type="button"
                    className="example-row"
                    disabled={isRunning}
                    onClick={() => {
                      setQuery(example.query);
                      textareaRef.current?.focus();
                    }}
                  >
                    <span className="example-query">{example.query}</span>
                    <span className="example-meta mono">
                      {example.meta}
                      <ArrowUpRight size={16} strokeWidth={1.5} />
                    </span>
                  </button>
                ))}
              </div>
            </section>
          )}

          <form
            className="composer"
            onSubmit={(event) => {
              event.preventDefault();
              void submit();
            }}
          >
            <label className="sr-only" htmlFor="ask-question">
              Question
            </label>
            <textarea
              id="ask-question"
              ref={textareaRef}
              value={query}
              onChange={(event) => setQuery(event.target.value)}
              onKeyDown={handleKeyDown}
              placeholder="Ask about your documents"
              rows={3}
              disabled={isRunning}
            />
            <div className="composer-footer">
              <div className="composer-hint">
                <Keycap>Enter</Keycap>
                <span>to run</span>
                <Keycap>Shift Enter</Keycap>
                <span>new line</span>
              </div>
              <div className="composer-actions">
                {run && (
                  <button
                    type="button"
                    className="button button-quiet"
                    onClick={() => {
                      setRun(null);
                      setQuery("");
                      setActiveSource(null);
                    }}
                    disabled={isRunning}
                  >
                    Clear
                  </button>
                )}
                <button type="submit" className="button button-primary" disabled={!canSubmit}>
                  {isRunning ? (
                    <>
                      <CircleDot size={16} strokeWidth={1.5} />
                      Running
                    </>
                  ) : (
                    <>
                      Run query
                      <ArrowRight size={16} strokeWidth={1.5} />
                    </>
                  )}
                </button>
              </div>
            </div>
          </form>
        </div>

        <aside className="trace-column">
          <TracePanel
            stages={activeStages}
            run={run ?? undefined}
            modeLabel={activeModeLabel}
            idle={!run}
          />
          <SourceStack
            sources={run?.sources ?? []}
            collections={collections?.collections}
            cited={cited}
            activeSource={activeSource}
            onActiveSource={setActiveSource}
          />
        </aside>
      </div>
    </div>
  );
}
