import { useCallback, useEffect, useMemo, useState } from "react";
import { Menu, RefreshCw } from "lucide-react";
import { getCollections, getSystemStatus } from "./api";
import { Sidebar, type Route } from "./components/Sidebar";
import { StatusDot } from "./components/ui";
import { AgentsView } from "./views/AgentsView";
import { AskView } from "./views/AskView";
import { LibraryView } from "./views/LibraryView";
import { SettingsView } from "./views/SettingsView";
import type { CollectionsResponse, SystemStatus } from "./types";

const ROUTE_PATHS: Record<Route, string> = {
  ask: "/",
  library: "/library",
  agents: "/agents",
  settings: "/settings",
};

const PATH_ROUTES: Record<string, Route> = {
  "/": "ask",
  "/library": "library",
  "/agents": "agents",
  "/settings": "settings",
};

const ROUTE_TITLES: Record<Route, string> = {
  ask: "Ask",
  library: "Library",
  agents: "Agents",
  settings: "Settings",
};

function routeFromLocation(): Route {
  return PATH_ROUTES[window.location.pathname] ?? "ask";
}

export function App() {
  const [route, setRoute] = useState<Route>(routeFromLocation);
  const [sidebarOpen, setSidebarOpen] = useState(false);
  const [status, setStatus] = useState<SystemStatus>();
  const [collections, setCollections] = useState<CollectionsResponse>();

  const refreshStatus = useCallback(async () => {
    try {
      setStatus(await getSystemStatus());
    } catch {
      setStatus(undefined);
    }
  }, []);

  const refreshCollections = useCallback(async () => {
    try {
      setCollections(await getCollections());
    } catch {
      setCollections(undefined);
    }
  }, []);

  useEffect(() => {
    void refreshStatus();
    void refreshCollections();
  }, [refreshStatus, refreshCollections]);

  useEffect(() => {
    const handlePopState = () => setRoute(routeFromLocation());
    window.addEventListener("popstate", handlePopState);
    return () => window.removeEventListener("popstate", handlePopState);
  }, []);

  const navigate = useCallback((next: Route) => {
    setRoute(next);
    setSidebarOpen(false);
    const path = ROUTE_PATHS[next];
    if (window.location.pathname !== path) {
      window.history.pushState({}, "", path);
    }
    window.scrollTo({ top: 0 });
  }, []);

  const refresh = useCallback(() => {
    void refreshStatus();
    void refreshCollections();
  }, [refreshStatus, refreshCollections]);

  const pageTitle = useMemo(() => ROUTE_TITLES[route], [route]);

  return (
    <div className="app-shell">
      <Sidebar
        route={route}
        onNavigate={navigate}
        open={sidebarOpen}
        onClose={() => setSidebarOpen(false)}
      />
      {sidebarOpen && (
        <button
          type="button"
          className="sidebar-backdrop"
          aria-label="Close navigation"
          onClick={() => setSidebarOpen(false)}
        />
      )}

      <div className="app-main">
        <header className="topbar">
          <div className="topbar-left">
            <button
              type="button"
              className="icon-button topbar-menu"
              aria-label="Open navigation"
              onClick={() => setSidebarOpen(true)}
            >
              <Menu size={18} strokeWidth={1.5} />
            </button>
            <p className="breadcrumb">
              <span className="breadcrumb-root">Agentic RAG</span>
              <span className="breadcrumb-sep">/</span>
              <span>{pageTitle}</span>
            </p>
          </div>
          <div className="topbar-right">
            <span className="topbar-meta">
              <StatusDot
                tone={status ? (status.oracle_active ? "positive" : "warning") : "muted"}
              />
              <span className="mono">{status ? status.vector_store : "Backend unavailable"}</span>
            </span>
            {status && <span className="topbar-model mono">{status.model}</span>}
            {status && (
              <span className="topbar-meta topbar-memory">
                <StatusDot tone={status.agent_memory_active ? "positive" : "muted"} />
                <span>
                  Memory{" "}
                  {status.agent_memory_enabled
                    ? status.agent_memory_active
                      ? "active"
                      : "enabled"
                    : "off"}
                </span>
              </span>
            )}
            <button
              type="button"
              className="icon-button"
              aria-label="Refresh status"
              title="Refresh status"
              onClick={refresh}
            >
              <RefreshCw size={16} strokeWidth={1.5} />
            </button>
          </div>
        </header>

        <main className="view" key={route}>
          {route === "ask" && <AskView status={status} collections={collections} />}
          {route === "library" && (
            <LibraryView collections={collections} onRefreshCollections={refreshCollections} />
          )}
          {route === "agents" && <AgentsView />}
          {route === "settings" && <SettingsView status={status} onRefreshStatus={refreshStatus} />}
        </main>
      </div>
    </div>
  );
}
