import { useCallback, useEffect, useState } from "react";
import { Play, RefreshCw } from "lucide-react";
import { a2a, discoverAgentCards, getA2AHealth, getMainAgentCard } from "../api";
import { Notice, StatusDot, formatNumber } from "../components/ui";
import { USER_ID } from "../runs";
import type { AgentCard, CollectionKey } from "../types";

const COLLECTIONS: CollectionKey[] = ["PDF", "Web", "Repository", "General"];

function jsonBlock(value: unknown): string {
  return JSON.stringify(value, null, 2);
}

function healthString(value: unknown): string {
  return typeof value === "string" && value ? value : "unknown";
}

export function AgentsView() {
  const [agents, setAgents] = useState<AgentCard[]>([]);
  const [agentsLoading, setAgentsLoading] = useState(false);
  const [agentsError, setAgentsError] = useState<string | null>(null);
  const [capability, setCapability] = useState("");

  const [health, setHealth] = useState<Record<string, unknown> | null>(null);
  const [healthError, setHealthError] = useState<string | null>(null);
  const [mainCard, setMainCard] = useState<AgentCard | null>(null);
  const [mainCardError, setMainCardError] = useState<string | null>(null);

  const [query, setQuery] = useState("");
  const [collection, setCollection] = useState<CollectionKey>("PDF");
  const [useCot, setUseCot] = useState(false);
  const [queryBusy, setQueryBusy] = useState(false);
  const [queryResult, setQueryResult] = useState<unknown>(null);
  const [queryError, setQueryError] = useState<string | null>(null);

  const [taskType, setTaskType] = useState("document_processing");
  const [taskParams, setTaskParams] = useState('{"document": "test.pdf", "chunk_count": 10}');
  const [taskCreateResult, setTaskCreateResult] = useState<unknown>(null);
  const [taskCreateError, setTaskCreateError] = useState<string | null>(null);
  const [taskIdInput, setTaskIdInput] = useState("");
  const [taskStatusResult, setTaskStatusResult] = useState<unknown>(null);
  const [taskStatusError, setTaskStatusError] = useState<string | null>(null);

  const loadHealth = useCallback(async () => {
    try {
      setHealthError(null);
      setHealth(await getA2AHealth());
    } catch (error) {
      setHealthError(error instanceof Error ? error.message : String(error));
    }
  }, []);

  const loadMainCard = useCallback(async () => {
    try {
      setMainCardError(null);
      setMainCard(await getMainAgentCard());
    } catch (error) {
      setMainCardError(error instanceof Error ? error.message : String(error));
    }
  }, []);

  const loadAgents = useCallback(async (capabilityFilter?: string) => {
    setAgentsLoading(true);
    setAgentsError(null);
    try {
      const filter = capabilityFilter?.trim();
      if (filter) {
        const result = await a2a<{ agents?: AgentCard[] }>("agent.discover", {
          capability: filter,
        });
        setAgents(result.agents ?? []);
      } else {
        setAgents(await discoverAgentCards());
      }
    } catch (error) {
      setAgentsError(error instanceof Error ? error.message : String(error));
    } finally {
      setAgentsLoading(false);
    }
  }, []);

  useEffect(() => {
    void loadAgents();
    void loadHealth();
    void loadMainCard();
  }, [loadAgents, loadHealth, loadMainCard]);

  const handleDocumentQuery = async (event: React.FormEvent) => {
    event.preventDefault();
    if (!query.trim() || queryBusy) return;
    setQueryBusy(true);
    setQueryError(null);
    setQueryResult(null);
    try {
      const result = await a2a("document.query", {
        query: query.trim(),
        user_id: USER_ID,
        collection,
        use_cot: useCot,
        max_results: 5,
      });
      setQueryResult(result);
    } catch (error) {
      setQueryError(error instanceof Error ? error.message : String(error));
    } finally {
      setQueryBusy(false);
    }
  };

  const handleCreateTask = async (event: React.FormEvent) => {
    event.preventDefault();
    setTaskCreateError(null);
    setTaskCreateResult(null);
    let parsed: unknown;
    try {
      parsed = JSON.parse(taskParams);
    } catch {
      setTaskCreateError("Task parameters must be valid JSON");
      return;
    }
    try {
      const result = await a2a<Record<string, unknown>>("task.create", {
        task_type: taskType.trim(),
        params: parsed,
      });
      setTaskCreateResult(result);
      if (typeof result.task_id === "string") setTaskIdInput(result.task_id);
    } catch (error) {
      setTaskCreateError(error instanceof Error ? error.message : String(error));
    }
  };

  const handleTaskStatus = async (event: React.FormEvent) => {
    event.preventDefault();
    if (!taskIdInput.trim()) return;
    setTaskStatusError(null);
    setTaskStatusResult(null);
    try {
      const result = await a2a("task.status", { task_id: taskIdInput.trim() });
      setTaskStatusResult(result);
    } catch (error) {
      setTaskStatusError(error instanceof Error ? error.message : String(error));
    }
  };

  const capabilityNames = Array.isArray(health?.capabilities)
    ? (health.capabilities as unknown[]).map((item) => String(item))
    : [];

  return (
    <div className="view-stack">
      <header className="page-header">
        <div>
          <h1 className="page-title">Agents</h1>
          <p className="page-subtitle">
            Registered A2A agents and protocol methods exposed by the backend
          </p>
        </div>
      </header>

      <div className="agents-layout">
        <div className="stack">
          <section className="panel">
            <header className="panel-header">
              <div>
                <h2 className="panel-title">Registered agents</h2>
                <p className="panel-subtitle">
                  {agentsLoading
                    ? "Discovering agents"
                    : `${formatNumber(agents.length)} agents returned by agent.discover`}
                </p>
              </div>
              <button
                type="button"
                className="icon-button"
                aria-label="Refresh registered agents"
                onClick={() => void loadAgents(capability)}
                disabled={agentsLoading}
              >
                <RefreshCw size={16} strokeWidth={1.5} />
              </button>
            </header>

            <form
              className="inline-form"
              onSubmit={(event) => {
                event.preventDefault();
                void loadAgents(capability);
              }}
            >
              <div className="input-wrap">
                <input
                  type="text"
                  aria-label="Capability filter"
                  value={capability}
                  onChange={(event) => setCapability(event.target.value)}
                  placeholder="Capability, e.g. agent.query"
                />
              </div>
              <button type="submit" className="button button-secondary" disabled={agentsLoading}>
                Discover
              </button>
            </form>

            {agentsError && <Notice tone="error">{agentsError}</Notice>}
            {!agentsError && agents.length > 0 && (
              <div className="agent-list">
                {agents.map((agent) => (
                  <details className="agent-row" key={agent.agent_id}>
                    <summary>
                      <span className="agent-summary-main">
                        <span className="agent-name">{agent.name}</span>
                        <span className="mono agent-id">{agent.agent_id}</span>
                      </span>
                      <span className="mono agent-version">v{agent.version}</span>
                    </summary>
                    <div className="agent-details">
                      <p>{agent.description}</p>
                      <dl className="agent-meta">
                        {agent.endpoints?.base_url && (
                          <div>
                            <dt>Endpoint</dt>
                            <dd className="mono">{agent.endpoints.base_url}</dd>
                          </div>
                        )}
                        {agent.capabilities && agent.capabilities.length > 0 && (
                          <div>
                            <dt>Capabilities</dt>
                            <dd className="mono">
                              {agent.capabilities.map((item) => item.name).join(", ")}
                            </dd>
                          </div>
                        )}
                      </dl>
                    </div>
                  </details>
                ))}
              </div>
            )}
            {!agentsError && !agentsLoading && agents.length === 0 && (
              <p className="empty-note">No agents matched this capability</p>
            )}
          </section>

          <div className="split-grid">
            <section className="panel">
              <header className="panel-header">
                <div>
                  <h2 className="panel-title">Document query</h2>
                  <p className="panel-subtitle">Call document.query over A2A</p>
                </div>
              </header>
              <form className="protocol-form" onSubmit={handleDocumentQuery}>
                <div className="form-field">
                  <label className="field-label" htmlFor="protocol-query">
                    Query
                  </label>
                  <div className="input-wrap">
                    <input
                      id="protocol-query"
                      type="text"
                      value={query}
                      onChange={(event) => setQuery(event.target.value)}
                      placeholder="Query"
                    />
                  </div>
                </div>
                <div className="protocol-row">
                  <label className="select-field">
                    <span className="sr-only">Collection</span>
                    <select
                      value={collection}
                      onChange={(event) => setCollection(event.target.value as CollectionKey)}
                    >
                      {COLLECTIONS.map((item) => (
                        <option key={item} value={item}>
                          {item}
                        </option>
                      ))}
                    </select>
                  </label>
                  <label className="checkbox-field">
                    <input
                      type="checkbox"
                      checked={useCot}
                      onChange={(event) => setUseCot(event.target.checked)}
                    />
                    <span>Use CoT</span>
                  </label>
                </div>
                <button
                  type="submit"
                  className="button button-primary"
                  disabled={!query.trim() || queryBusy}
                >
                  {queryBusy ? "Running" : "Run query"}
                  {!queryBusy && <Play size={16} strokeWidth={1.5} />}
                </button>
              </form>
              {queryError && <Notice tone="error">{queryError}</Notice>}
              {queryResult !== null && <pre className="code-block">{jsonBlock(queryResult)}</pre>}
            </section>

            <section className="panel">
              <header className="panel-header">
                <div>
                  <h2 className="panel-title">Tasks</h2>
                  <p className="panel-subtitle">Create and inspect A2A tasks</p>
                </div>
              </header>
              <form className="protocol-form" onSubmit={handleCreateTask}>
                <div className="form-field">
                  <label className="field-label" htmlFor="task-type">
                    Task type
                  </label>
                  <div className="input-wrap">
                    <input
                      id="task-type"
                      type="text"
                      value={taskType}
                      onChange={(event) => setTaskType(event.target.value)}
                    />
                  </div>
                </div>
                <div className="form-field">
                  <label className="field-label" htmlFor="task-params">
                    Task parameters
                  </label>
                  <textarea
                    id="task-params"
                    className="code-input"
                    rows={3}
                    value={taskParams}
                    onChange={(event) => setTaskParams(event.target.value)}
                  />
                </div>
                <button type="submit" className="button button-secondary">
                  Create task
                </button>
              </form>
              {taskCreateError && <Notice tone="error">{taskCreateError}</Notice>}
              {taskCreateResult !== null && (
                <pre className="code-block">{jsonBlock(taskCreateResult)}</pre>
              )}

              <form className="protocol-form task-status-form" onSubmit={handleTaskStatus}>
                <div className="form-field">
                  <label className="field-label" htmlFor="task-id">
                    Task ID
                  </label>
                  <div className="input-wrap">
                    <input
                      id="task-id"
                      type="text"
                      value={taskIdInput}
                      onChange={(event) => setTaskIdInput(event.target.value)}
                      placeholder="Task ID"
                    />
                  </div>
                </div>
                <button
                  type="submit"
                  className="button button-secondary"
                  disabled={!taskIdInput.trim()}
                >
                  Check status
                </button>
              </form>
              {taskStatusError && <Notice tone="error">{taskStatusError}</Notice>}
              {taskStatusResult !== null && (
                <pre className="code-block">{jsonBlock(taskStatusResult)}</pre>
              )}
            </section>
          </div>
        </div>

        <aside className="stack">
          <section className="panel">
            <header className="panel-header">
              <div>
                <h2 className="panel-title">Health</h2>
                <p className="panel-subtitle">GET /a2a/health</p>
              </div>
            </header>
            {healthError && <Notice tone="error">{healthError}</Notice>}
            {health && (
              <dl className="runtime-list">
                <div>
                  <dt>Status</dt>
                  <dd>
                    <StatusDot
                      tone={healthString(health.status) === "healthy" ? "positive" : "warning"}
                    />
                    <span className="mono">{healthString(health.status)}</span>
                  </dd>
                </div>
                <div>
                  <dt>Version</dt>
                  <dd className="mono">{healthString(health.version)}</dd>
                </div>
                <div>
                  <dt>Methods</dt>
                  <dd className="mono tabular">
                    {Array.isArray(health.capabilities)
                      ? formatNumber(health.capabilities.length)
                      : "0"}
                  </dd>
                </div>
              </dl>
            )}
            {!health && !healthError && <p className="empty-note">Checking health</p>}
            {capabilityNames.length > 0 && (
              <details className="disclosure">
                <summary>Method names</summary>
                <ul className="mono method-list">
                  {capabilityNames.map((name) => (
                    <li key={name}>{name}</li>
                  ))}
                </ul>
              </details>
            )}
          </section>

          <section className="panel">
            <header className="panel-header">
              <div>
                <h2 className="panel-title">Main agent card</h2>
                <p className="panel-subtitle">GET /agent_card</p>
              </div>
            </header>
            {mainCardError && <Notice tone="error">{mainCardError}</Notice>}
            {mainCard && (
              <>
                <dl className="runtime-list">
                  <div>
                    <dt>Name</dt>
                    <dd>{mainCard.name}</dd>
                  </div>
                  <div>
                    <dt>Agent ID</dt>
                    <dd className="mono">{mainCard.agent_id}</dd>
                  </div>
                  <div>
                    <dt>Version</dt>
                    <dd className="mono">v{mainCard.version}</dd>
                  </div>
                </dl>
                <details className="disclosure">
                  <summary>Card JSON</summary>
                  <pre className="code-block">{jsonBlock(mainCard)}</pre>
                </details>
              </>
            )}
            {!mainCard && !mainCardError && <p className="empty-note">Loading agent card</p>}
          </section>
        </aside>
      </div>
    </div>
  );
}
