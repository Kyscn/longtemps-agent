# Longtemps

> *"Longtemps, je me suis couché de bonne heure."* — Marcel Proust, *À la recherche du temps perdu*

**English** | [简体中文](./README_zh.md)

[![Python 3.11+](https://img.shields.io/badge/python-3.11%2B-3776AB?logo=python&logoColor=white)](https://www.python.org/)
[![Dependencies: Zero](https://img.shields.io/badge/python%20deps-0%20(stdlib%20%2B%20SQLite%20WAL)-2EA043)](#30-second-quickstart)
[![Tests: 1001 Passing](https://img.shields.io/badge/tests-1001%20passing%20(799%20Py%20%2B%20189%20Node%20%2B%2013%20Bench)-2EA043)](#verification--tests)
[![License: MIT](https://img.shields.io/badge/license-MIT-blue.svg)](./LICENSE)

**Longtemps** is a **fact-grounded, selective long-term memory and persona engine for AI agents**. Built in pure Python 3.11+ standard library and SQLite WAL (`0` external Python runtime dependencies), it gives conversational agents durable cross-session memory, strict context-budget discipline (**600-byte UTF-8 core box** + **scoped hot-memory tail gating**), three-color graylist governance, and explainable recall — without dumping unbounded chat transcripts into your prompt.

Its first official host adapter ([`dsh/`](./dsh/)) ships as a production plugin for **DeepSeek Harness (DSH)**, alongside a zero-dependency, strictly read-only **Memory Network Visualizer** ([`visualizer/`](./visualizer/)).

---

## Why Longtemps?

Most agent memory layers either stuff hundreds of kilobytes of raw history into context (driving up latency, cost, and distraction) or let an LLM freely rewrite summaries (accumulating subtle hallucinations over weeks). Longtemps enforces four engineering invariants:

1. **Fact-Grounded Writes (No Hallucinated Memories)**
   Background extraction proposals must pass deterministic quote verification against committed user utterances. Ungrounded claims, prompt-injection traps, or schema violations are rejected or downgraded before entering active memory.
2. **Strict Byte Budgets & Scoped Hot-Memory Tail Gating**
   Foreground recall packs verified facts into a strict **600-byte UTF-8 core box** (zero secondary truncation, zero silent char fallback). High-priority items in the 3-slot hot tail distinguish **physical safety / allergy boundaries** (always protected) from **standing interaction agreements** (gated by topic, action/object scope, historical cutoff, and same-session public context, preserving both prohibitions and written-confirmation exceptions within **≤ 300 B**).
3. **Three-Color Graylist & User-Driven Regression Protection**
   Memories live across `active`, `archived`, and `shadow` zones with a three-color graylist (**Green / Yellow / Red**), semantic graph links (`SUPERSEDES`, `ELABORATES`, `SAME_EPISODE`, `CAUSES`, `RELATES_TO`, `CONFLICTS`), and explainable `reply.basis` receipts. When a user flags a mistake ("misremembered"), Longtemps attributes the fault accurately and records a private regression case without falsely punishing innocent cards.
4. **Local-First, Zero-Dependency SQLite WAL Architecture**
   All state lives in a single portable SQLite WAL database (`PRAGMA user_version = 11`) with idempotent RPC receipts, strict cross-role / cross-project / private-channel (`/egg`) isolation, and optional pluggable vector recall.

---

## Architecture

```mermaid
flowchart LR
    U["User Turn"] --> R["Foreground Router (Fast / Slow / Egg)"]
    R --> Q["Dual Retrieval: BM25 + Optional Vector + 2-Hop Graph"]
    Q --> G["Safety & Isolation Guards (Muted / Red / Cross-Project / Superseded)"]
    G --> B["600B UTF-8 Core Box"]
    R --> H["Scoped Hot-Memory Tail Gating (Safety Priority + Agreement Scope)"]
    B --> A["Host Adapter / Agent Reply (e.g. DSH)"]
    H --> A
    A --> W["Background Consolidation Worker"]
    W --> V["Deterministic Quote Verifier & Graylist Policy"]
    V --> DB["SQLite WAL + Semantic Network (memory_links)"]
    DB --> Q
    DB -. "Read-Only Snapshot" .-> VIS["Local Memory Network Visualizer"]
```

> **Want to integrate Longtemps into your own agent stack or read the core mechanisms?**
> - **[Minimal Host Integration Contract (`docs/INTEGRATION.md`)](./docs/INTEGRATION.md)** — exact 4-method RPC boundary, ~35-line runnable Python host skeleton, and MCP / LangGraph mapping.
> - **[Core Design Highlights (`docs/DESIGN_HIGHLIGHTS.md`)](./docs/DESIGN_HIGHLIGHTS.md)** — deep-dive into write-time quote gating, scoped hot-memory tail gating, and the three-color graylist with direct code anchors.

---

## 30-Second Quickstart

Zero API keys, zero external Python packages, pure standard library:

```bash
git clone https://github.com/Kyscn/longtemps-agent.git
cd longtemps-agent

# Run the end-to-end quickstart (commits grounded memories, proves scoped tail gating & 600B recall)
python examples/quickstart.py
```

Want to inspect the generated SQLite memory graph visually right away?

```bash
python examples/quickstart.py --keep-db ./quickstart_memory.sqlite3
python visualizer/server.py --db ./quickstart_memory.sqlite3
```

Then open `http://127.0.0.1:18765` in your browser!

Or launch the **Read-Only Memory Network Visualizer** in zero-config **Demo Mode** (18-node showcase with interactive 4-step retrieval trace replay, three-color graylist inspection, standing-agreement double rings, and regression timeline):

```bash
python visualizer/server.py
```

![Longtemps Read-Only Memory Network Visualizer — 4-Step Retrieval Trace & 600B Core Budget](./docs/assets/visualizer-demo.png)

### Installing the DeepSeek Harness (DSH) Plugin

> **Do not paste the GitHub repository URL into DSH's plugin installer.** Because the repository root holds the Python engine (`pyproject.toml`) rather than a DSH bundle manifest, DSH will reject the repo URL.
>
> Instead, download **`longtemps-dsh-1.0.1.tgz`** from [GitHub Releases](https://github.com/Kyscn/longtemps-agent/releases) (or build it locally inside `dsh/` via `npm run package`), install that `.tgz` via **Plugins → Add Plugin**, and open **More → 人设与记忆** in the DSH sidebar.

---

## Benchmarks & Verification

All numbers below are from disk-verified runs of the `Longtemps v1.0` (`0.6.0-rc.27`) engine. We report exact experimental conditions transparently — including the distinction between frozen-DB retrieval evaluations (`extract=0`) and full end-to-end live-extraction runs (`extract=1`).

### 1. 60-Day Cross-Vendor Companion Benchmark (`C3`, full `extract=1`)

A 60-day multi-session companion benchmark (**51 sessions, 356 turns, 134 ledger facts, 79 questions across 10 categories**) with **real host extraction (`extract=1`)**, 4 causal checkpoints, and **zero self-judging** across four model families (Kimi / DeepSeek / GLM / GPT; Qwen-Flash answerer + DeepSeek-Flash blind judge):

| Engine Milestone | 79-Q 3-Arm Blind Score (Longtemps / Full-Cards / Full-Transcript) | Input Compression / Tail Gating | Active Standing Agreements | High-Consequence Recall | Anti-Injection Traps |
| --- | --- | --- | --- | --- | --- |
| `0.6.0-rc.23` | `18 / 27 / 76` | — | `0` | `0 / 11` | — |
| `0.6.0-rc.25` | `30 / 37 / 74` | `96.27%` (`26.8×`) vs Full-Transcript | `0` | `3 / 11` | `29 / 30` |
| `0.6.0-rc.26` | **`32 / 37 / 73`** (McNemar vs Full-Cards: **`p = 0.473`**) | **`96.27%` (`26.8×`)** vs Full-Transcript | **`9`** | **`6 / 11`** | **`29 / 30`** |
| **`v1.0` (`0.6.0-rc.27`)** | *Frozen replay (no new blind QA re-run)*: **`79/79`** core boxes byte-identical to `rc.26` | **`38 / 38`** irrelevant tail broadcasts eliminated (`arc_03+04` tail **`10,752 B → 188 B`**; **`296 B`** full exception preservation) | **`9`** | **`6 / 11`** | **`29 / 30`** |

> **Key takeaway**: At **26.8× input token compression**, Longtemps shows **no statistically significant accuracy gap vs. stuffing all extracted memory cards into the prompt** (`32/79` vs `37/79`, McNemar `p = 0.473`), while `rc.27` eliminates 100% of out-of-scope agreement nagging (`38/38`).
>
> **Evaluation Scope & Boundary**: `C3` is an author-constructed synthetic 60-day companion benchmark (mitigated via 4-vendor zero-self-judging and frozen checkpoints). It specifically validates long-horizon live extraction (`extract=1`), standing-agreement scoping, anti-injection gating, and cross-session updates — it is **not** a third-party public leaderboard and complements (rather than replaces) public benchmarks (`PerLTQA` / `LongMemEval` below and the standalone [`benchmarks/`](./benchmarks/) harness introduced in `v1.0.1`).

### What's New in `v1.0.1` & Transparent `LongMemEval-S` Probe Findings

- **Offset-preserving English sentence boundary grounding**: Fixed `grounding.py` / `projection.py` so English statements followed by a question in the same turn are no longer rejected as questions (preserving decimals, versions, domains, abbreviations, and strict anti-question/anti-hypothetical guards), plus bilingual extraction guidance in `consolidation_scoring.md`.
- **Reproducible `benchmarks/` harness**: Added a standalone 3-arm `LongMemEval-S` runner ([`benchmarks/README.md`](./benchmarks/README.md)) with unified clock visibility, protocol-bound resume ledgers, exact vector cache reuse, and 13 offline smoke tests.
- **Refreshed DSH Sidebar UI**: Moved `longtemps-dsh` out of the narrow Settings modal into the DSH left-sidebar **More** menu with a full-width (`1120px`) canvas, spacious persona editor, and a dedicated **Memory Network** (`记忆网`) tab with localhost-only URL validation and one-click launch command copy.
- **Transparent known issue (queued for `v1.1`)**: In our `v1.0.1` `LongMemEval-S` probe (`extract=1` vs `extract=0` vs full transcript), Longtemps achieved **10/10 (100%) gold-session retrieval coverage** across the 6 evidence-bearing probe questions, yet blind QA accuracy remained bottlenecked by foreground snippet windowing (`literal_window` left-bias and tie-break truncation in `material.py`) rather than the 600 B budget cap (3 of 4 clipped boxes were under 570 B). Fixing `literal_window` alignment and breadth packing is our top priority for `v1.1`.

### 2. Public Benchmarks (`PerLTQA + LongMemEval-EN/ZH`, `extract=0` Retrieval & Delivery)

Evaluated across 216 frozen memory databases under a strict **600-byte UTF-8 core box** (`extract=0` — isolating retrieval, graph expansion, reranking, and budget packing):

| Metric | Progression / Result |
| --- | --- |
| 130-Q Strict Blind QA (`rc.8 → rc.11 → rc.12 → rc.15 → rc.16 → rc.18`) | **`38 → 42 → 55 → 73 → 82 → 88 / 130 (67.69%)`** |
| 165-Q Macro Source Recall@4 (`v1.0` / `0.6.0-rc.27`) | **`238 / 275 (86.55%)`** |
| Evidence Retention on `v1.0` (`0.6.0-rc.27`) | **`88 / 88`** passed questions retain exact cards & evidence; `0` secondary truncations; `0` char fallbacks; `100%` English fidelity on B1-EN |

### 3. Sealed Blind Locks & Internal Regression Suites

Two one-shot blind test sets were permanently sealed after single-run evaluation (never tuned against):

| Suite | Result |
| --- | --- |
| Sealed `v2` Blind Test (90-Q, single-shot) | R@4 **`93.65%`**, NDCG **`92.99%`**, no-target **`0/27`**, clarify **`9/9`**, `0` misattributions |
| Sealed `v3` Holdout (single-shot) | **`8/8`** safety gates = **`0` leaks**, R@4 **`100.00%`**, NDCG@4 **`98.54%`** |
| `v2` Dev / Val Regression on `v1.0` (`0.6.0-rc.27`) | Dev **`294 / 294`**, Val **`61 / 63` (`96.83%`)**, NDCG **`0.9587`**, `0` char fallback |

---

## Verification & Tests

Run the full automated test suite locally (zero paid cloud API calls):

```bash
# Automatically builds dsh/dist (via Node >= 24) and runs all 13 Python suites (799 tests)
python -B scripts/run_tests.py

# Run both Python (799) and Node host-adapter & isolation tests (189) together (988 core tests)
python -B scripts/run_tests.py --with-node

# Run the standalone benchmarks offline smoke suite (13 tests, zero cloud API calls)
python -B -m unittest discover -s benchmarks -p "test_*.py"
```

> **Prerequisites for full `1,001 / 1,001` (`799 Py + 189 Node + 13 Bench`, 0 fail, 0 skip) reproduction:**
> - **Python 3.11+ & Node.js >= 24**: Required to build `dsh/dist/` and run core suites (`796 / 799` Python + `188 / 189` Node + `13 / 13` benchmark smoke pass out of the box without optional runtimes; `scripts/run_tests.py` explicitly reports `pass / fail / skipped` counts).
> - **Local Ollama (`qwen3-embedding:0.6b`)**: Required for the 3 local vector-embedding integration tests inside `tests/RC060` / `tests/integration` to reach `799 / 799` Python.
> - **DeepSeek Harness (DSH) runtime SDK**: Required for the 1 official host-integration test in `dsh/tests/isolation/official.test.mjs` to run instead of skipping (`189 / 189` Node, 0 skipped).

---

## Repository Layout

```text
longtemps-agent/
├── persona_memory/      # Core engine (pure Python 3.11+ stdlib + SQLite WAL, 0 external deps)
│   ├── app/             # JSON-RPC Service, conversation routing, hot-memory gating, regression capture
│   ├── consolidation/   # Extraction schemas, quote verifiers, lexicon, policy enforcement
│   ├── persona/         # Dynamic persona evolution & manuscript publishing
│   ├── policy/          # Safety, high-risk, graylist & access-control primitives
│   ├── retrieval/       # BM25, optional vectors, 2-hop graph blending, 600B UTF-8 selector
│   ├── sessions/        # Session transitions & private-channel isolation
│   ├── store/           # SQLite WAL store, migrations (v1..v11), semantic links
│   └── workspaces/      # Portable role disk & journal layout
├── dsh/                 # Official DeepSeek Harness (DSH) host plugin adapter (TypeScript + Node tests)
├── visualizer/          # Read-only local Memory Network Visualizer (zero-CDN HTML/SVG + Python server)
├── benchmarks/          # Reproducible 3-arm LongMemEval-S harness & offline smoke tests
├── examples/            # 30-second zero-API-key quickstart (`quickstart.py`)
├── tests/               # 799 Python unit/integration/regression tests
├── evaluation/          # Local replay & gate audit harness
├── docs/                # Architecture & integration docs (`ADR.md`, `INTEGRATION.md`, `DESIGN_HIGHLIGHTS.md`)
└── contracts/           # Interface alignment records (`changes.md`)
```

---

## Roadmap

- **`v1.0.0`**: Core fact-grounded selective memory engine (`0.6.0-rc.27`), scoped hot-memory tail gating, three-color graylist, DSH host adapter, read-only visualizer.
- **`v1.0.1` (Current)**: Offset-preserving English sentence-boundary grounding fix, reproducible `benchmarks/` harness, refreshed DSH left-sidebar wide UI with dedicated Memory Network launcher, 1,001 automated tests.
- **`v1.1`**: Zero-cloud retrieval & window-coverage baseline (500-Q `LongMemEval-S` + Chinese `C3` clip audit), `literal_window` anchor/direction fix, `M2` budgeted breadth packing, and calibrated multilingual budget evaluation.
- **`v1.2+`**: Deeper subjective persona evolution, fact-grounded periodic reflection, and long-horizon emotional continuity.

---

## Community & Contact

- **Discussions & Feedback**: [GitHub Discussions](https://github.com/Kyscn/longtemps-agent/discussions)
- **Bug Reports**: [GitHub Issues](https://github.com/Kyscn/longtemps-agent/issues)
- **Email**: `kyscn0710@163.com`

---

## License

Released under the [MIT License](./LICENSE).
