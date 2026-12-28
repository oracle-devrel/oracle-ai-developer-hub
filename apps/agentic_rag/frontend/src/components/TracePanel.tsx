import { AlertCircle, Check, Circle, CircleDot } from "lucide-react";
import { plainText } from "../text";
import type { RunState, TraceStage } from "../types";
import { sourceName } from "./SourceStack";
import { formatDuration } from "./ui";

function StageIcon({ status }: { status: TraceStage["status"] }) {
  if (status === "running") return <CircleDot size={16} strokeWidth={1.5} />;
  if (status === "done") return <Check size={16} strokeWidth={1.5} />;
  if (status === "error") return <AlertCircle size={16} strokeWidth={1.5} />;
  return <Circle size={16} strokeWidth={1.5} />;
}

function statusLabel(stage: TraceStage): string {
  if (stage.status === "running") return "Running";
  if (stage.status === "error") return "Failed";
  if (stage.status === "idle") return "Idle";
  const spent = stage.exchanges?.reduce((total, exchange) => total + exchange.durationMs, 0);
  return spent ? formatDuration(spent) : "Done";
}

function StagePayload({ stage }: { stage: TraceStage }) {
  const exchanges = stage.exchanges ?? [];
  if (exchanges.length === 0) return null;
  return (
    <details className="payload">
      <summary>
        A2A payload{" "}
        <span className="mono">
          {exchanges.length} {exchanges.length === 1 ? "call" : "calls"}
        </span>
      </summary>
      <ol className="exchange-list">
        {exchanges.map((exchange, index) => (
          <li key={`${stage.key}-exchange-${index}`} className="exchange">
            <p className="exchange-head mono">
              <span>{exchange.method}</span>
              {exchange.agentId && <span className="exchange-agent">{exchange.agentId}</span>}
              <span className="exchange-time tabular">{formatDuration(exchange.durationMs)}</span>
            </p>
            <p className="trace-label">Request params</p>
            <pre className="code-block">{JSON.stringify(exchange.params, null, 2)}</pre>
            <p className="trace-label">{exchange.error ? "Error" : "Result"}</p>
            <pre className="code-block">
              {exchange.error ?? JSON.stringify(exchange.result ?? {}, null, 2)}
            </pre>
          </li>
        ))}
      </ol>
    </details>
  );
}

function StageOutput({ stage }: { stage: TraceStage }) {
  if (stage.items && stage.items.length > 0) {
    return (
      <ul className="stage-list">
        {stage.items.map((item, index) => (
          <li key={`${stage.key}-item-${index}`}>{plainText(item)}</li>
        ))}
      </ul>
    );
  }
  if (stage.chunks && stage.chunks.length > 0) {
    return (
      <div className="stage-chunks">
        <span className="mono">{stage.output ?? `${stage.chunks.length} chunks`}</span>
        <ul className="stage-chunk-list">
          {stage.chunks.slice(0, 3).map((chunk, index) => (
            <li key={`${stage.key}-chunk-${index}`}>
              <span className="cite cite-static">{index + 1}</span>
              <span className="stage-chunk-name">{sourceName(chunk)}</span>
            </li>
          ))}
        </ul>
      </div>
    );
  }
  if (stage.output) {
    return <p className="stage-output-text">{stage.output}</p>;
  }
  return null;
}

export function TracePanel({
  stages,
  run,
  modeLabel,
  idle,
}: {
  stages: TraceStage[];
  run?: RunState;
  modeLabel: string;
  idle?: boolean;
}) {
  const active = Boolean(run && run.status === "running");
  return (
    <section className="panel trace-panel" aria-label="Execution trace">
      <header className="panel-header">
        <div>
          <h2 className="panel-title">Trace</h2>
          <p className="panel-subtitle">{idle ? "Agent topology" : modeLabel}</p>
        </div>
        <span className="panel-meta mono" title={run?.taskId}>
          {run ? run.taskId : "No run yet"}
        </span>
      </header>

      <ol className="thread">
        {stages.map((stage, index) => {
          const next = stages[index + 1];
          const segmentActive =
            stage.status === "done" &&
            next !== undefined &&
            (next.status === "running" || next.status === "done");
          return (
            <li
              key={stage.key}
              className={`thread-stage thread-stage-${stage.status} ${
                stage.status === "running" ? "is-active" : ""
              }`}
            >
              <div className="thread-rail" aria-hidden="true">
                <span className={`thread-node thread-node-${stage.status}`}>
                  <StageIcon status={stage.status} />
                </span>
                {index < stages.length - 1 && (
                  <span className={`thread-line ${segmentActive ? "is-lit" : ""}`} />
                )}
              </div>
              <div className="thread-body">
                <div className="stage-head">
                  <span className="stage-name">{stage.name}</span>
                  <span className="stage-status mono tabular">{statusLabel(stage)}</span>
                </div>
                {(stage.agentId || stage.detail) && (
                  <div className="stage-meta">
                    {stage.agentId && <span className="mono stage-agent">{stage.agentId}</span>}
                    {stage.detail && <span className="stage-detail">{stage.detail}</span>}
                  </div>
                )}
                {stage.note && <p className="stage-note">{stage.note}</p>}
                <StageOutput stage={stage} />
                <StagePayload stage={stage} />
              </div>
            </li>
          );
        })}
      </ol>

      {run ? (
        <footer className="trace-footer">
          <dl className="trace-memory">
            <div>
              <dt>Task</dt>
              <dd className="mono">{run.taskId}</dd>
            </div>
            <div>
              <dt>User</dt>
              <dd className="mono">{run.userId}</dd>
            </div>
            {run.memoryThreadId && (
              <div>
                <dt>Thread</dt>
                <dd className="mono">{run.memoryThreadId}</dd>
              </div>
            )}
            {run.orchestration && (
              <div>
                <dt>Mode</dt>
                <dd className="mono">{run.orchestration}</dd>
              </div>
            )}
            {run.checkpointBackend && (
              <div>
                <dt>Checkpoint</dt>
                <dd className="mono">{run.checkpointBackend}</dd>
              </div>
            )}
            {run.durationMs !== undefined && (
              <div>
                <dt>Duration</dt>
                <dd className="mono tabular">{formatDuration(run.durationMs)}</dd>
              </div>
            )}
          </dl>
          {run.recalledMemories.length > 0 && (
            <div className="recalled">
              <p className="trace-label">Recalled memories</p>
              <ul>
                {run.recalledMemories.map((memory, index) => (
                  <li key={`recalled-${index}`}>{memory}</li>
                ))}
              </ul>
            </div>
          )}
          {active && <p className="trace-footnote">Run in progress</p>}
        </footer>
      ) : (
        <footer className="trace-footer">
          <p className="trace-footnote">
            One memory thread per task when Oracle AI Agent Memory is enabled
          </p>
        </footer>
      )}
    </section>
  );
}
