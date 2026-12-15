# LongMemEval-S benchmark

This directory uses the repository MIT license. Python 3.11+ (standard library), Node with native TypeScript stripping (Node 24 recommended), and a local Ollama service are required for the live run. Start at the repository root. Keep the datasets, evaluator cache, databases, receipts and ledger outside the checkout.

```sh
(cd dsh && node src/host/build.mjs)
export PYTHONDONTWRITEBYTECODE=1
python -B benchmarks/longmemeval_runner.py --offline-smoke
mkdir -p ../public-data
curl -fL https://huggingface.co/datasets/xiaowu0162/longmemeval-cleaned/resolve/main/longmemeval_s_cleaned.json -o ../public-data/longmemeval_s_cleaned.json
ollama pull qwen3-embedding:0.6b
```

On PowerShell set `$env:PYTHONDONTWRITEBYTECODE='1'`, run the build from `dsh`, then return to the repository root. Start Ollama before live evaluation. Supply `--api-key-file PATH` at runtime, or explicitly select a DashScope credential with `--api-key-env LONGTEMPS_API_KEY` or `--api-key-env DASHSCOPE_API_KEY`. An optional `--official-evaluator PATH` selects a previously downloaded official evaluator with the pinned SHA-256. The default downloads it into the output directory. Only its verified prompt function is loaded.

```sh
DATA=../public-data/longmemeval_s_cleaned.json
OUT=../longmemeval-results
python -B benchmarks/longmemeval_runner.py --dataset "$DATA" --subset probe7 --dry-run
python -B benchmarks/longmemeval_runner.py --dataset "$DATA" --subset probe7 --out-dir "$OUT" --budget-cny 3.50 --api-key-file "$KEY_FILE"
python -B benchmarks/longmemeval_runner.py --dataset "$DATA" --subset locked35 --out-dir "$OUT" --budget-cny 22 --api-key-file "$KEY_FILE" --resume
python -B benchmarks/longmemeval_runner.py --dataset "$DATA" --subset full500 --arms extract0 --out-dir "$OUT" --budget-cny 22 --api-key-file "$KEY_FILE" --resume
```

For a single-command campaign, use `python -B benchmarks/longmemeval_runner.py --plan1 --dataset "$DATA" --out-dir "$OUT" --budget-cny 22 --api-key-file "$KEY_FILE"`. The initial probe is capped at CNY 3.50. A failed gate stops the command before either larger stage.

The seven probe IDs and five IDs per stratum are pinned in `benchmark_io.py`. The runner accepts the native S array, a redacted copy with the same schema, or the locked wrapper's `questions[].s_cleaned`. Keep the same output directory for the whole campaign. Successful receipts with identical question content are reused. Subsequent stages require a complete passing probe. Full-set structured extraction is disabled. The defaults are two question workers (`--concurrency 2`), two in-flight cloud requests (`--cloud-concurrency 2`), and one serial loopback Ollama channel. Each cloud dispatch reserves its worst-case cost atomically. Known rate limits use shared bounded exponential backoff. An unknown charge stops new dispatch on every worker.

Use the fixed UTC+08:00 civil clock for the dataset and a matching local time zone for the native Python host. All arms use the original question date, the same outer answer instruction, and separately delimited historical material and question. The primary score uses the full archive. Any future session triggers separate original-question-time answers and blind verdicts for all arms. Session IDs and the two cutoff instants are recorded. The original-time memory database starts from the corresponding ingestion checkpoint before any later session.

The run binds the Git baseline, engine, handbook, compiled renderer, benchmark source hashes, model IDs, official judge prompt and clock version in `protocol.json`. A changed signature or an unsigned existing run is refused. Each arm owns its SQLite database. The control reads a published immutable vector snapshot. It checks the provider, tag plus full model digest, dimension, document schema, full UTF-8 text SHA-256, vector checksum and unit norm before importing under its own document revision. Misses use Ollama.

## Protocol

| Arm | History supplied to the answer model |
| --- | --- |
| extract1 | Public turn pairs, native structured worker, synchronized local vectors, maintenance, authorized prepare/query and native 600-byte main box plus 300-byte tail |
| extract0 | The same public turns, vectors and packing with the structured worker disabled |
| full_transcript | All dated user and assistant messages in chronological order with original indices as the stable tie breaker. A confirmed context overflow is recorded before attempting a truncated input. |

Time stamps without an offset use UTC. Replay preserves speaker order, including assistant openings with an empty user side. Database session and turn handles are opaque. Each question and memory arm gets a separate store. The worker claims sessions with outstanding user text, uses the host's native extraction view, reference restoration, tool and validation retries. The embedding preflight verifies the model identity and 1024-dimensional space. Completed sessions have transactional SQLite backups. Replaying an interrupted session reuses matching settled API responses. The native renderer runs after maintenance. Evidence attribution measures gold sessions with stored cards, native candidates or delivered items, and identifiable visible lines in the main box. Anonymous lines are matched literally to dated evidence from the same speaker. A shared phrase receives credit only when its source session is unique. Tail-only material is excluded. Ambiguous or unattributable clipped lines can undercount box evidence. The report provides question hits and session coverage. Abstentions have no eligible positive evidence.

Qwen Flash handles extraction and answering. The independent DeepSeek v4.1 Flash 1017 judge sees the question, reference answer and hypothesis in the official type-specific prompt. Every request disables thinking. No arm identifier, conversation archive or retrieval trace is included in the judge prompt. A malformed verdict stops grading. Provider-reported input and output usage is stored per call. Cost is the Beijing list-price estimate in CNY, assuming busy-hour judge pricing and ignoring discounts. The report also recomputes costs using the Qwen implicit-cache token counts and the published 20% input rate for cache hits. An account invoice may differ. Before dispatch, the ledger reserves against a UTF-8 byte upper bound plus framing and maximum completion length. An uncertain in-flight charge blocks further requests. 

Probe gates require complete grades for every arm, intact databases, byte limits, zero bare chats, at least 70% accepted proposals, a nonempty green card, and fewer than 15% period-related false rejections among all rejected proposals. The latter requires the literal quote to fail in its original turn and pass when tested in its isolated English sentence. The maximum mean cost is CNY 0.55 per question. Extract1 may lose at most one correct answer and one non-abstention box-hit question against extract0. The latter operationalizes systematic collapse for this seven-question diagnostic. The paired exact McNemar and average answer-input compression use only matched completed pairs.

`host_bridge.mjs` exposes the JSONL worker and renderer. `benchmark_host.py` controls native SQLite replay. `benchmark_io.py` handles inputs and charging. `benchmark_report.py` aggregates grades, rejections and costs. Use `python -B benchmarks/test_offline_smoke.py` to test the real service and bridge with synthetic tool replies and in-process embedding fixtures. Set `LONGTEMPS_SMOKE_TMP` to an existing external directory to choose where temporary smoke artifacts live.

The per-arm directories hold the native databases, session checkpoint, packed input and final result. The output root holds `usage.sqlite3` and one JSON report per subset. Compression covers answer input only. Extraction, answering and judging all count toward the budget. This is an author-run evaluation on an external dataset using an independent model judge.

Sources include the [official dataset](https://huggingface.co/datasets/xiaowu0162/longmemeval-cleaned), the [official evaluator](https://github.com/xiaowu0162/LongMemEval/blob/main/src/evaluation/evaluate_qa.py), and the [provider's pricing table](https://help.aliyun.com/zh/model-studio/model-pricing).


The official binary verdict is retained alongside `verbatim_echo`, `output_truncated`, `upstream_clock_conflict` and review notes. Packed evidence includes candidate IDs, renderer matches and speaker-specific original text offsets. A uniquely resolved source card and a renderer-selected card are recorded separately. Each unresolved line retains its alternatives. Timing and cost use all requests, including the second scope on conflicted questions.
