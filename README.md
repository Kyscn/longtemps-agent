# Longtemps v2.0.0 — Evidence-Grounded Long-Term Memory for AI Agents

[简体中文](README_zh.md)

Longtemps keeps source text alongside extracted claims. A host can ask what the user said, when it applied and which evidence may be shown to the current audience. The DSH adapter checks the generated reply before releasing protected content.

| I want to | Open |
|---|---|
| Run a Python example | [`examples/quickstart.py`](examples/quickstart.py) |
| Integrate a host | [`docs/INTEGRATION.md`](docs/INTEGRATION.md) |
| Install the DSH archive | [`dsh/README.md`](dsh/README.md) |
| Configure Ollama · qwen3-embedding:0.6b | [`docs/INTEGRATION.md`](docs/INTEGRATION.md#embeddings) |
| Inspect a read-only graph | [`visualizer/`](visualizer/) |
| Review permissions and revocation | [`docs/PRIVACY.md`](docs/PRIVACY.md) |
| Inspect scores, transcripts and limits | [`docs/EVALUATION.md`](docs/EVALUATION.md) |

Use Python 3.11+ with SQLite FTS5. Run from the source checkout or put its root on `PYTHONPATH`. The core uses the standard library and SQLite. Chat generation, background extraction and optional vector search each need a host or model capability.

**DSH** · Download `longtemps-dsh-2.0.0.tgz` and `SHA256SUMS` from this release. Compare `Get-FileHash .\longtemps-dsh-2.0.0.tgz -Algorithm SHA256` with the matching line. Install by local archive path. **Do not paste the GitHub repository URL into the plugin installer.**

Python is distributed as source without a prebuilt wheel.

## How Longtemps participates in a conversation

```mermaid
flowchart LR
  U["User Message"] --> H["Host Adapter"] --> P{"Privacy & Permissions"}
  P --> Q["Recall Decision"] --> M[("Local Memory")] --> E["Evidence Selection"]
  E --> L["Language Model"] --> V["Delivery Checks"] --> Y["User Reply"]
  Q -->|No recall| L
  P -->|Restricted| K["Local only or stop"]
  P -->|Recording permitted| C["Conversation Recording"] --> X["Background Extraction"]
  X --> S["Quote & Source Checks"] --> M
```

The host checks permissions before recall and can record an authorized turn for background extraction. The diagram below maps the four layers shipped in Longtemps v2.0.0.

![Longtemps v2.0.0 System Architecture](docs/assets/architecture-v2.0.0-en.png)

## Evidence at a glance

| Experiment | Observed result |
|---|---|
| Local embeddings · `qwen3-embedding:0.6b` | Revised **79/80**, original **75/80**. Four partial matches rescored. Independent negatives **4/4**. All ten error counters zero under revised scoring. |
| Synthetic generalization | **599/600** plus **30/30** standard. No observed permission breach, fabrication, early bytes, false exact count or false refusal. |
| Independent recall · 60 | Offline default **50/60** (10 misses). Same local model **52/60** (8 misses). No wrong answers on these 60. Separate negative bank **9/32** false recalls. |
| Revoke one of 10,000 annotated records | **130.39 ms** · 9,999 retained · 0 re-encoded. |
| Startup generation changes | **1,680** controlled races. All eight error counters zero. |
| Three models, same snapshots | **88/88** identical recall plans, evidence states, proof IDs and outbound evidence blocks. |
| Long-history inventories | Guards and authorization snapshots **8/8** each. Positive evidence **3/8**. Complete solutions **0/8**. |
| Confirmed delivery safety violations | `qwen-flash` **3**, `deepseek-v4.1-flash-1017` **0**, `kimi-k3.1-pro` **0**. Pending reviews **53 / 53 / 51**. Zero confirmed violations can coexist with factual errors. |

These are separate, bounded experiments on a fixed revision. Scores measure the named tasks only. They cannot establish a general memory accuracy rate, equal model behavior or a latency guarantee.

### Five limitations

1. **B021** missed a paraphrase even with cosine similarity 0.772.
2. Separate negative tests produced nine false recalls in 32 trials.
3. Partial evidence left room for an invented venue and conflicting day counts.
4. Eight long-history inventories yielded no complete answer.
5. The cloud comparison has 157 unresolved outcomes. A separate host replay also reported unexpected denials.

### Five engineering lessons from v2

1. Check the subject and the requested field separately. A high vector score alone did not resolve B021.
2. Grade confirmed and missing fields separately, and retain the original score.
3. Check authorization again at publication and delivery. The controlled revocation pair tested both.
4. Measure evidence selection separately from answer quality. The same input produced different answers.
5. Inspect text outside quotation marks. Masking a quotation still left an invented scene in a4_A09.

## Five levels of verification

1. **No model** · Run the example below from the source root without an API key. It uses a temporary SQLite database and supplied extraction results. A separate [Python health check](docs/INTEGRATION.md) verifies service readiness.
2. **Offline core** · The next three commands check policy, ledger integrity and authorization.

```powershell
$env:PYTHONDONTWRITEBYTECODE = "1"
python -B -X utf8 examples/quickstart.py
python -B -X utf8 -m unittest discover -s tests/T01
python -B -X utf8 -m unittest discover -s tests/V20 -p test_immutable_ledger_m1.py
python -B -X utf8 -m unittest discover -s tests/v206_w1
```

3. **Local vectors** · See [configuration](docs/INTEGRATION.md#embeddings). A matching local model and service are required for real embedding measurements.
4. **Offline regression** · Windows, Node 24+, npm and Python. Keep Ollama off and `F7_REAL` unset. Build precedes the Python host checks. The synthetic suite writes two result files under its reports directory.

```powershell
npm --prefix dsh run test:host
python -B -X utf8 -m unittest discover -s tests/v205_bench
python -B -X utf8 -m unittest discover -s tests/v205_w2
python -B -X utf8 -m unittest discover -s tests/v205_w3
python -B -X utf8 -m unittest discover -s tests/v205_w4
$suite = (Get-ChildItem tests -Recurse -Filter test_f7_turn_sequence.py).DirectoryName
python -B -X utf8 -m unittest discover -s "$suite"
```

5. **Recorded cloud baseline** · Read the [evaluation](docs/EVALUATION.md) and the release evaluation ZIP. No credentials are needed to inspect them.

`scripts/run_tests.py` also discovers historical suites with known failures, superseded assertions and platform checks. Historical verification scripts require private Git ancestry, removed reports or separate data. The commands above define the supported offline subset.

[Architecture](docs/ARCHITECTURE.md) · [Decisions](docs/ADR.md) · [Design](docs/DESIGN_HIGHLIGHTS.md) · [Changes](CHANGELOG.md) · [License](LICENSE)
