# DSH Host Adapter (`dsh-persona-memory`)

This directory contains the official **DeepSeek Harness (DSH)** host plugin adapter for **Longtemps** (`persona_memory`).

## Build & Package

Requires Node.js >= 24 and Python >= 3.11:

```bash
cd dsh
npm run build
npm run package
```

`npm run package` builds the TypeScript host adapter into `dist/` and produces a deterministic plugin tarball (`dsh-persona-memory-<version>.tgz`).

## Install in DeepSeek Harness (DSH)

1. Open **Plugins → Add Plugin** in the DSH sidebar.
2. Provide the path to the built `dsh-persona-memory-<version>.tgz` package and enable it.
3. By default, Longtemps stores its SQLite WAL memory database under the DSH plugin data directory (`persona-memory/memory.sqlite3`, or `~/.persona-memory/memory.sqlite3` when running standalone). Uninstalling the plugin preserves your local database.

## Automated Tests

```bash
# Host adapter & privacy/routing unit tests (Node built-in test runner)
cd dsh
npm run test:host
npm run test:isolation
```

All tests run locally with temporary SQLite databases and loopback mock responders (zero paid cloud API calls).
