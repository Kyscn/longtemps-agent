# DSH Host Adapter (`longtemps-dsh`)

This directory contains the official **DeepSeek Harness (DSH)** host plugin adapter for **Longtemps** (`persona_memory`).

## Build & Package

Requires Node.js >= 24 and Python >= 3.11:

```bash
cd dsh
npm run build
npm run package
```

`npm run package` builds the TypeScript host adapter into `dist/` and produces a deterministic plugin tarball (`longtemps-dsh-<version>.tgz`).

## Install in DeepSeek Harness (DSH)

> **Important:** Download the prebuilt `longtemps-dsh-<version>.tgz` from [GitHub Releases](https://github.com/Kyscn/longtemps-agent/releases) (or build it locally via `npm run package`). **Do not paste the GitHub repository URL directly into DSH** — the repository root is the Python engine (`pyproject.toml`), while the DSH bundle manifest lives inside `dsh/`.

1. Open **Plugins → Add Plugin** in the DSH sidebar.
2. Provide the path to `longtemps-dsh-<version>.tgz` and enable it.
3. Open **More → 人设与记忆** (left sidebar) to configure personas, check consolidation progress, or launch the local read-only Memory Network Visualizer.
4. By default, Longtemps stores its SQLite WAL memory database under the DSH plugin data directory (`persona-memory/memory.sqlite3`, or `~/.persona-memory/memory.sqlite3` when running standalone). Uninstalling the plugin preserves your local database.

## Automated Tests

```bash
# Host adapter & privacy/routing unit tests (Node built-in test runner)
cd dsh
npm run test:host
npm run test:isolation
```

All tests run locally with temporary SQLite databases and loopback mock responders (zero paid cloud API calls).
