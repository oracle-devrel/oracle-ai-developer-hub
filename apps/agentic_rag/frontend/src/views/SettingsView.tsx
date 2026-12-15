import { useCallback, useEffect, useState } from "react";
import { RefreshCw } from "lucide-react";
import { getSettings, pullModel, testModel, updateModel } from "../api";
import { Notice, StatusDot } from "../components/ui";
import type { SettingsResponse, SystemStatus } from "../types";

type ActionNotice = { tone: "success" | "error"; message: string } | null;

function runtimeRows(status: SystemStatus): Array<{
  label: string;
  value: string;
  tone: "positive" | "warning" | "muted";
}> {
  return [
    {
      label: "Vector store",
      value: status.vector_store,
      tone: status.oracle_active ? "positive" : "warning",
    },
    {
      label: "Ollama",
      value: status.ollama_available ? "Available" : "Not detected",
      tone: status.ollama_available ? "positive" : "warning",
    },
    {
      label: "Agent Memory",
      value: status.agent_memory_enabled
        ? status.agent_memory_active
          ? "Enabled · active"
          : "Enabled · inactive"
        : "Disabled",
      tone: status.agent_memory_active
        ? "positive"
        : status.agent_memory_enabled
          ? "warning"
          : "muted",
    },
    {
      label: "LangGraph checkpoints",
      value: status.langgraph_enabled ? "Enabled" : "Disabled",
      tone: status.langgraph_enabled ? "positive" : "muted",
    },
    {
      label: "Reasoning ensemble",
      value: status.reasoning_ensemble_available ? "Available" : "Unavailable",
      tone: status.reasoning_ensemble_available ? "positive" : "warning",
    },
    {
      label: "Event logging",
      value: status.event_logging_enabled ? "Enabled" : "Disabled",
      tone: status.event_logging_enabled ? "positive" : "muted",
    },
    {
      label: "File handler",
      value: status.file_handler_available ? "Available" : "Unavailable",
      tone: status.file_handler_available ? "positive" : "muted",
    },
  ];
}

export function SettingsView({
  status,
  onRefreshStatus,
}: {
  status?: SystemStatus;
  onRefreshStatus: () => Promise<void> | void;
}) {
  const [settings, setSettings] = useState<SettingsResponse | null>(null);
  const [selectedModel, setSelectedModel] = useState("");
  const [loading, setLoading] = useState(false);
  const [notice, setNotice] = useState<ActionNotice>(null);
  const [actionBusy, setActionBusy] = useState<"apply" | "test" | "pull" | null>(null);
  const [pullName, setPullName] = useState("");

  const loadSettings = useCallback(async () => {
    setLoading(true);
    try {
      const result = await getSettings();
      setSettings(result);
      setSelectedModel((current) => current || result.model.model_name);
    } catch (error) {
      setNotice({
        tone: "error",
        message: error instanceof Error ? error.message : String(error),
      });
    } finally {
      setLoading(false);
    }
  }, []);

  useEffect(() => {
    void loadSettings();
  }, [loadSettings]);

  useEffect(() => {
    if (settings?.model.model_name) {
      setSelectedModel((current) => current || settings.model.model_name);
    }
  }, [settings?.model.model_name]);

  const handleApply = async () => {
    if (!selectedModel) return;
    setActionBusy("apply");
    setNotice(null);
    try {
      await updateModel(selectedModel);
      setNotice({ tone: "success", message: `Active model set to ${selectedModel}` });
      await Promise.all([loadSettings(), onRefreshStatus()]);
    } catch (error) {
      setNotice({
        tone: "error",
        message: error instanceof Error ? error.message : String(error),
      });
    } finally {
      setActionBusy(null);
    }
  };

  const handleTest = async () => {
    if (!selectedModel) return;
    setActionBusy("test");
    setNotice(null);
    try {
      const result = await testModel(selectedModel);
      setNotice({
        tone: "success",
        message: `${selectedModel} replied: ${result.response || "ok"}`,
      });
    } catch (error) {
      setNotice({
        tone: "error",
        message: error instanceof Error ? error.message : String(error),
      });
    } finally {
      setActionBusy(null);
    }
  };

  const handlePull = async (event: React.FormEvent) => {
    event.preventDefault();
    const model = pullName.trim();
    if (!model) return;
    setActionBusy("pull");
    setNotice(null);
    try {
      const result = await pullModel(model);
      setNotice({ tone: "success", message: result.message });
      setPullName("");
      await Promise.all([loadSettings(), onRefreshStatus()]);
    } catch (error) {
      setNotice({
        tone: "error",
        message: error instanceof Error ? error.message : String(error),
      });
    } finally {
      setActionBusy(null);
    }
  };

  const models = settings?.available_models ?? [];
  const options =
    selectedModel && !models.includes(selectedModel) ? [selectedModel, ...models] : models;

  return (
    <div className="view-stack">
      <header className="page-header">
        <div>
          <h1 className="page-title">Settings</h1>
          <p className="page-subtitle">Choose the Ollama model and check runtime capabilities</p>
        </div>
      </header>

      <div className="settings-layout">
        <section className="panel">
          <header className="panel-header">
            <div>
              <h2 className="panel-title">Model</h2>
              <p className="panel-subtitle">
                Used by the local agent, CoT pipeline and reasoning ensemble
              </p>
            </div>
            <button
              type="button"
              className="icon-button"
              aria-label="Refresh model list"
              onClick={() => void loadSettings()}
              disabled={loading}
            >
              <RefreshCw size={16} strokeWidth={1.5} />
            </button>
          </header>

          <div className="model-current">
            <span className="field-label">Active model</span>
            <span className="model-figure mono">
              {status?.model ?? settings?.model.model_name ?? "Loading"}
            </span>
            {status?.specialized_agent_model && (
              <p className="field-hint">
                A2A specialized agents read SPECIALIZED_AGENT_MODEL from config.yaml (currently{" "}
                {status.specialized_agent_model})
              </p>
            )}
          </div>

          <div className="form-field">
            <label className="field-label" htmlFor="available-model">
              Available models
            </label>
            <label className="select-field select-field-block">
              <select
                id="available-model"
                value={selectedModel}
                onChange={(event) => setSelectedModel(event.target.value)}
                disabled={loading || options.length === 0}
              >
                {options.length === 0 && <option value="">No models detected</option>}
                {options.map((model) => (
                  <option key={model} value={model}>
                    {model}
                  </option>
                ))}
              </select>
            </label>
          </div>

          <div className="form-actions">
            <button
              type="button"
              className="button button-primary"
              onClick={() => void handleApply()}
              disabled={!selectedModel || actionBusy !== null}
            >
              {actionBusy === "apply" ? "Updating" : "Set active model"}
            </button>
            <button
              type="button"
              className="button button-secondary"
              onClick={() => void handleTest()}
              disabled={!selectedModel || actionBusy !== null}
            >
              {actionBusy === "test" ? "Testing" : "Test model"}
            </button>
          </div>

          {notice && <Notice tone={notice.tone}>{notice.message}</Notice>}

          <form className="pull-form" onSubmit={handlePull}>
            <div className="form-field">
              <label className="field-label" htmlFor="pull-model">
                Model name
              </label>
              <div className="input-wrap">
                <input
                  id="pull-model"
                  type="text"
                  value={pullName}
                  onChange={(event) => setPullName(event.target.value)}
                  placeholder="gemma3:270m"
                />
              </div>
            </div>
            <button
              type="submit"
              className="button button-secondary"
              disabled={!pullName.trim() || actionBusy !== null}
            >
              {actionBusy === "pull" ? "Pulling" : "Pull model"}
            </button>
          </form>
        </section>

        <section className="panel">
          <header className="panel-header">
            <div>
              <h2 className="panel-title">Runtime</h2>
              <p className="panel-subtitle">Backend capabilities reported by /v1/system/status</p>
            </div>
          </header>
          {status ? (
            <dl className="runtime-list">
              {runtimeRows(status).map((row) => (
                <div key={row.label}>
                  <dt>{row.label}</dt>
                  <dd>
                    <StatusDot tone={row.tone} />
                    <span className="mono">{row.value}</span>
                  </dd>
                </div>
              ))}
              <div>
                <dt>Service version</dt>
                <dd className="mono">{status.version}</dd>
              </div>
            </dl>
          ) : (
            <p className="empty-note">Runtime status is unavailable.</p>
          )}
        </section>
      </div>
    </div>
  );
}
