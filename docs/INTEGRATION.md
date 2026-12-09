# Minimal Host Integration Contract

Longtemps ships with an official **DeepSeek Harness (DSH)** adapter (`dsh/`), but the core engine (`persona_memory`) is host-agnostic and runs on **pure Python 3.11+ stdlib + SQLite WAL** with zero third-party dependencies.

This document specifies the **exact minimum boundary** required to integrate Longtemps into any Python/TypeScript/MCP/LangGraph/OpenAI Agents host so you can evaluate integration cost upfront.

---

## 1. What Your Host Must Provide vs. What Longtemps Handles

| Responsibility | Provided by Your Host | Handled by Longtemps (`persona_memory`) |
| --- | --- | --- |
| Identity & Routing | `role_id`, `user_id`, `session_id`, `turn_id` | Strict per-user / per-role / per-project isolation |
| Foreground Chat Turn | Pass user text before replying & append final reply after | 600B UTF-8 core box prefetch, `<= 300 B` scoped hot tail, 3-turn cooldown, deduplication |
| Optional Background Extraction | Call your chosen LLM using `job.prepare` bundle and pass JSON proposals to `job.complete` | Deterministic quote verification (`direct_statement`), speaker isolation, three-color graylist, SQLite WAL migrations (`v1..v11`) |
| Optional Local Vectors | None required (BM25 + graph works out of the box); optional local Ollama (`qwen3-embedding:0.6b`) | Hybrid RRF fusion + 2-hop semantic graph expansion |

---

## 2. The Minimal 4-Method RPC Contract

Every call goes through `Service.handle(envelope)` in [`persona_memory/app/service.py`](../persona_memory/app/service.py) using contract `"1.0"`:

```python
{
    "type": "request",
    "contract": "1.0",
    "request_id": "<unique-id>",
    "method": "<method-name>",
    "context": {
        "role_id": "assistant-a",
        "user_id": "user-1",
        "session_id": "s1",
        "turn_id": "s1/t1",
        "origin": "main",  # "main" for foreground chat, "worker" for background jobs
    },
    "payload": { ... },
}
```

### Core Loop (4 Methods)

1. **`turn.prepare`** — *Before generating a reply*
   - **Required payload**: `user_event_ref`, `user_text`, `recent_public` (list of recent public turn strings/dicts).
   - **Recommended flags**: `with_inner_state=True`, `defer_emotion=True`.
   - **Returns**: `public_items` (bounded core-box items) and `hot_memory.top_memories` (scoped `<= 300 B` tail candidates after safety priority & scope gating).
2. **`turn.append`** — *After generating a reply*
   - **Required payload**: `op_id`, `user_event_ref`, `user_text`, `assistant_event_ref`, `assistant_text`, `completed_at` (timezone-aware ISO-8601).
   - **Effect**: Persists the immutable evidence turn (anchored for quote verification) and advances the 3-turn hot-memory cooldown transactionally.
3. **`memory.query`** — *On-demand explicit recall (tool call)*
   - **Required payload**: `user_event_ref`, `query` (`intent`, `asked_key`, `topics`, `scene_cues`, etc.).
   - **Security invariant**: Must be called for a `user_event_ref` already authorized by `turn.prepare` in that turn (prevents unauthorized ad-hoc DB probing).
   - **Returns**: Verified `public_items` packed strictly within the **600-byte UTF-8** budget (`token_count <= 600`).
4. **`job.prepare` + `job.complete`** — *Async background consolidation (`origin="worker"`)*
   - `job.prepare` (`{"purpose": "extract", "source_session_id": "..."}`) returns unextracted turns and evidence refs.
   - Your host LLM emits structured `proposals` with `evidence_refs` and verbatim `quotes`.
   - `job.complete` (`{"op_id": "...", "job_id": "...", "output": {"proposals": [...]}}`) deterministically verifies every quote, enforces speaker isolation, assigns Green/Yellow graylist states, and commits atomically.
   - Follow with `hot_memory.refresh_snapshot(service, worker_ctx_with_at)` to refresh the physical 3-slot hot snapshot.

### Optional Governance Hooks

- **`reply.basis`** (`session`, `message`): Re-verifies which committed memories actually supported a past reply ([`persona_memory/app/reply_basis.py`](../persona_memory/app/reply_basis.py)).
- **`memory.action`** (`op_id`, `action`, `user_event_ref`, `target_hint`): Supports user-triggered `"wrong"` / `"mute"` / undo actions, turning mistaken cards red and capturing reversible private regression cases ([`persona_memory/app/regression_capture.py`](../persona_memory/app/regression_capture.py)).
- **`regression.list` / `regression.replay`** (`origin="worker"`): Read-only (`PRAGMA query_only=ON`) replay checks ensuring red-carded memories stay blocked.

---

## 3. Minimal Runnable Python Host (~35 Lines, 0 External Deps)

```python
from datetime import datetime, timedelta, timezone
from pathlib import Path
from persona_memory.app.service import Service
from persona_memory.app import hot_memory
from persona_memory.retrieval.answer_value import hot_text

TZ = timezone(timedelta(hours=8))
now = datetime(2026, 12, 9, 10, 0, tzinfo=TZ)

def rpc(svc, rid, method, ctx, payload):
    res = svc.handle({"type": "request", "contract": "1.0", "request_id": rid,
                      "method": method, "context": ctx, "payload": payload})
    assert res["ok"], res
    return res["result"]

with Service(Path("./my_agent.sqlite3"), Path("./my_workspace"), clock=lambda: now) as svc:
    ctx = {"role_id": "agent-1", "user_id": "u1", "session_id": "s1", "turn_id": "s1/t1", "origin": "main"}
    # 1. Prepare context before LLM reply
    prep = rpc(svc, "r1", "turn.prepare", ctx, {
        "user_event_ref": "s1/t1", "user_text": "我对花生油严重过敏。",
        "recent_public": [], "with_inner_state": True, "defer_emotion": True,
    })
    prompt_snippet = hot_text(prep["hot_memory"]["top_memories"], prep.get("public_items", []))
    # 2. Persist completed turn after LLM reply
    now += timedelta(minutes=1)
    rpc(svc, "r2", "turn.append", ctx, {
        "op_id": "op-s1-t1", "user_event_ref": "s1/t1", "user_text": "我对花生油严重过敏。",
        "assistant_event_ref": "s1/t1-reply", "assistant_text": "记住了，以后会严格避开花生油。",
        "completed_at": now.isoformat(),
    })
    # 3. Query on demand in a later session (prepare first to authorize the turn's user_event_ref)
    ctx_s2 = {**ctx, "session_id": "s2", "turn_id": "s2/t1"}
    rpc(svc, "r3", "turn.prepare", ctx_s2, {
        "user_event_ref": "s2/t1", "user_text": "今晚点外卖要注意什么？",
        "recent_public": [], "with_inner_state": True, "defer_emotion": True,
    })
    recall = rpc(svc, "r4", "memory.query", ctx_s2, {
        "user_event_ref": "s2/t1",
        "query": {"intent": "exact", "asked_key": "allergy", "topics": ["饮食"], "scene_cues": ["过敏"]},
    })
    print("Recall items:", len(recall.get("public_items", [])), "Prompt bytes:", len(prompt_snippet.encode("utf-8")))
```

For a complete end-to-end runnable script including background `job.prepare` / `job.complete`, quote-grounded allergy & standing-agreement commits, and scoped tail gating, see [`examples/quickstart.py`](../examples/quickstart.py).

---

## 4. Mapping to Other Ecosystems (MCP / LangGraph / OpenAI Agents)

- **MCP Server**: Expose `memory.query` as a read tool, `turn.prepare` / `turn.append` as session hooks or lifecycle tools, and run `job.prepare` → LLM extraction → `job.complete` in a background worker loop.
- **LangGraph / OpenAI Agents**: Inject `turn.prepare` output into a pre-model hook (ephemeral tail appended after the prompt prefix so KV-cache stays intact) and call `turn.append` in a post-model node.
- **Non-Python Hosts (Node / Go / Rust)**: Spawn `persona_memory` as a local JSON-RPC sidecar over stdin/stdout (see [`dsh/src/host/client.ts`](../dsh/src/host/client.ts) for the production reference implementation).
