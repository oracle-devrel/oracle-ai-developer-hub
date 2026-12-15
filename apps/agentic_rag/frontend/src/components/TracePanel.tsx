import { AlertCircle, Check, Circle, CircleDot } from "lucide-react";
import type { RunState, TraceStage } from "../types";
import { formatDuration } from "./ui";

function StageIcon({ status }: { status: TraceStage["status"] }) {
  if (status === "running") return <CircleDot size={16} strokeWidth={1.5} />;
  if (status === "done") return <Check size={16} strokeWidth={1.5} />;
  if (status === "error") return <AlertCircle size={16} strokeWidth={1.5} />;
  return <Circle size={16} strokeWidth={1.5} />;
}

function statusLabel(status: TraceStage["status"]): string {
  if (status === "running") return "Running";
  if (status === "done") return "Done";
  if (status === "error") return "Failed";
  return "Idle";
}

function StageOutput({ stage }: { stage: TraceStage }) {
  if (stage.items && stage.items.length > 0) {
    return (
      <ul className="stage-list">
        {stage.items.map((item, index) => (
          <li key={`${stage.key}-item-${index}`}>{item}</li>
        ))}
      </ul>
    );
  }
  if (stage.output) {
    return <p className="stage-output-text">{stage.output}</p>;
  }
  if (stage.chunks && stage.chunks.length > 0) {
    const names = stage.chunks
      .map((chunk) => {
        const metadata = chunk.metadata ?? {};
        const source = metadata.source ?? metadata.title ?? metadata.file_path;
        return typeof source === "string" ? source : null;
      })
      .filter((name, index, list): name is string => Boolean(name) && list.indexOf(name) === index)
      .slice(0, 3);
    return (
      <div className="stage-chunks">
        <span className="mono">{stage.chunks.length} chunks</span>
        {names.length > 0 && <span className="stage-chunk-names">{names.join(" · ")}</span>}
      </div>
    );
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
                  <span className="stage-index mono">{String(index + 1).padStart(2, "0")}</span>
                  <span className="stage-name">{stage.name}</span>
                  <span className="stage-status mono">{statusLabel(stage.status)}</span>
                </div>
                {(stage.agentId || stage.detail) && (
                  <div className="stage-meta">
                    {stage.agentId && <span className="mono stage-agent">{stage.agentId}</span>}
                    {stage.detail && <span className="stage-detail">{stage.detail}</span>}
                  </div>
                )}
                {stage.note && <p className="stage-note">{stage.note}</p>}
                <StageOutput stage={stage} />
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
          {active && <p className="trace-footnote">Run in progress · thread recorded per task</p>}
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
