# Longtemps Memory Network Visualizer

![Longtemps Read-Only Memory Network Visualizer](../docs/assets/visualizer-demo.png)

A zero-dependency, **strictly read-only** local web visualizer for inspecting Longtemps memory graphs, semantic edges, three-color graylist states (green / yellow / red), standing agreements, private regression cases, and 4-step retrieval traces within the 600-byte UTF-8 core budget.

## Safety Invariants

- Binds strictly to `127.0.0.1` (loopback only).
- **Zero external CDNs or network requests** (pure local HTML/SVG/JS).
- **Never writes to your live database**: when inspecting a local SQLite database (`--db` or `LONGTEMPS_DB`), it creates an isolated one-way SQLite online backup snapshot inside `.cache/readonly_snapshot.sqlite3` and opens it with `mode=ro`.

## Quick Start

### 1. Zero-Config Demo Mode (18-node showcase)

```bash
python visualizer/server.py
```

Open `http://127.0.0.1:18765` in your browser. Click any preset query in the trace panel to replay the 4-step retrieval funnel:
1. Direct lexical/vector hit
2. Semantic graph expansion (`SUPERSEDES` / `ELABORATES` / `RELATES_TO` / `CONFLICTS`)
3. Safety & isolation guards (muted/red cards, cross-project boundaries, superseded versions)
4. 600-byte UTF-8 budget packing

### 2. Inspect a Local SQLite Memory Database (Read-Only)

Generate a fresh sample database with the quickstart script and open it immediately:

```bash
python examples/quickstart.py --keep-db ./quickstart_memory.sqlite3
python visualizer/server.py --db ./quickstart_memory.sqlite3
```

Or pass an environment variable:

```bash
LONGTEMPS_DB=/path/to/memory.sqlite3 python visualizer/server.py --port 18765
```
