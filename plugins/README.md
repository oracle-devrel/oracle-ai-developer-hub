# Plugins

Agent harness plugins that bring Oracle AI Database capabilities into coding agents. Each plugin lives in its own directory under `plugins/`, and the repository root publishes them as a Codex plugin marketplace (`.agents/plugins/marketplace.json`).

| Plugin                                             | Harness | Description                                                                                                        |
| -------------------------------------------------- | ------- | ------------------------------------------------------------------------------------------------------------------ |
| [oracle-ai-agent-memory](./oracle-ai-agent-memory) | Codex   | Exposes Oracle AI Agent Memory as `search` and `add` MCP tools, with optional hooks that capture session messages. |

## Install in Codex

Add this repository as a marketplace, then install a plugin by name:

```bash
codex plugin marketplace add oracle-devrel/oracle-ai-developer-hub \
  --sparse .agents/plugins --sparse plugins
codex plugin add oracle-ai-agent-memory@oracle-ai-developer-hub
```

Run `codex plugin marketplace upgrade oracle-ai-developer-hub` to pull plugin updates. Each plugin's README covers its own configuration, such as tokens and MCP servers.

## Add a plugin

1. Create `plugins/<plugin-name>/` with a manifest (`.codex-plugin/plugin.json`) whose `name` matches the directory name.
2. Add an entry to [`.agents/plugins/marketplace.json`](../.agents/plugins/marketplace.json) with `source.path` set to `./plugins/<plugin-name>`.
3. Add a row to the table above and to the Plugins table in the [root README](../README.md).
