import { BookOpen, MessageSquare, Network, SlidersHorizontal, X } from "lucide-react";
import type { SystemStatus } from "../types";
import { StatusDot } from "./ui";

export type Route = "ask" | "library" | "agents" | "settings";

const NAV_ITEMS: Array<{
  route: Route;
  label: string;
  icon: typeof MessageSquare;
}> = [
  { route: "ask", label: "Ask", icon: MessageSquare },
  { route: "library", label: "Library", icon: BookOpen },
  { route: "agents", label: "Agents", icon: Network },
  { route: "settings", label: "Settings", icon: SlidersHorizontal },
];

export function BrandMark() {
  return (
    <svg className="brand-mark" viewBox="0 0 32 32" fill="none" aria-hidden="true">
      <path d="M6 16h20" stroke="currentColor" strokeOpacity="0.35" strokeWidth="1.5" />
      <circle cx="6" cy="16" r="2.5" fill="currentColor" />
      <circle cx="13" cy="16" r="2.5" fill="currentColor" />
      <circle cx="19" cy="16" r="2.5" fill="#e8644f" />
      <circle cx="26" cy="16" r="2.5" fill="currentColor" />
    </svg>
  );
}

export function Sidebar({
  route,
  onNavigate,
  status,
  open,
  onClose,
}: {
  route: Route;
  onNavigate: (route: Route) => void;
  status?: SystemStatus;
  open: boolean;
  onClose: () => void;
}) {
  return (
    <aside className={`sidebar ${open ? "is-open" : ""}`} aria-label="Primary navigation">
      <div className="brand-row">
        <BrandMark />
        <span className="brand-wordmark">Agentic RAG</span>
        <button
          type="button"
          className="icon-button sidebar-close"
          aria-label="Close navigation"
          onClick={onClose}
        >
          <X size={18} strokeWidth={1.5} />
        </button>
      </div>

      <nav className="nav-group" aria-label="Workspace">
        <p className="nav-label">Workspace</p>
        <div className="nav-list">
          {NAV_ITEMS.map((item) => {
            const Icon = item.icon;
            const active = route === item.route;
            return (
              <button
                key={item.route}
                type="button"
                className={`nav-item ${active ? "is-active" : ""}`}
                aria-current={active ? "page" : undefined}
                onClick={() => onNavigate(item.route)}
              >
                <Icon size={16} strokeWidth={1.5} aria-hidden="true" />
                <span>{item.label}</span>
                {active && <span className="nav-active-dot" aria-hidden="true" />}
              </button>
            );
          })}
        </div>
      </nav>

      <div className="sidebar-status">
        <p className="nav-label">Runtime</p>
        {status ? (
          <div className="status-stack">
            <div className="status-line">
              <StatusDot tone={status.oracle_active ? "positive" : "warning"} />
              <span>{status.vector_store}</span>
            </div>
            <div className="status-line">
              <span className="mono status-model" title={status.model}>
                {status.model}
              </span>
            </div>
            <div className="status-line">
              <StatusDot tone={status.agent_memory_active ? "positive" : "muted"} />
              <span>
                Memory{" "}
                {status.agent_memory_enabled
                  ? status.agent_memory_active
                    ? "active"
                    : "enabled"
                  : "off"}
              </span>
            </div>
          </div>
        ) : (
          <div className="status-line">
            <StatusDot tone="muted" />
            <span>Connecting to backend</span>
          </div>
        )}
      </div>
    </aside>
  );
}
