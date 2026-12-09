# Core Design Highlights

Beyond zero external dependencies and the **600-byte UTF-8** core budget, Longtemps is built around **three specific mechanisms** designed to solve failure modes that accumulate over weeks of cross-session AI companionship and personal assistance.

---

## 1. Write-Time Deterministic Quote Gating & Speaker Isolation

### The Problem
Most LLM memory layers ask a model to summarize past turns and write free-form memories directly into a vector store. Over dozens of sessions, two silent corruption loops appear:
1. **Self-echo hallucination**: The assistant guesses or suggests something; the extractor later records the assistant's guess as a fact about the user.
2. **Prompt-injection & hypothetical leakage**: Counterfactuals ("if I moved to..."), jokes, unpunctuated questions, or injected instructions get persisted as active user preferences.

### How Longtemps Solves It
- **Pre-commit deterministic quote verification** ([`persona_memory/consolidation/grounding.py`](../persona_memory/consolidation/grounding.py)): Every proposal in `job.complete` must cite real `evidence_refs` and verbatim `quotes` (`direct_statement`). Non-assertions, counterfactuals, rhetorical questions, and unpunctuated queries are deterministically rejected or downgraded before reaching active storage.
- **Hard speaker isolation**: Assistant utterances (`speaker="assistant"`) can never testify for user facts or preferences.
- **Immutable SQLite WAL + `op_id` idempotency**: SQLite is the single source of truth; Markdown views are strictly asynchronous projections.

### Difference from Mainstream Approaches
Post-hoc verification loops detect drift *after* generation and retry; Longtemps treats quote grounding as a **non-negotiable write-time gate** so ungrounded claims never enter the active memory index in the first place.

---

## 2. Scoped Hot-Memory Tail Gating (`<= 300 B`)

### The Problem
High-importance memories (medical allergies, standing user agreements) are commonly pinned or boosted into every turn's system context. Once a user sets even 2–3 standing rules (e.g., *"Never draft client-facing messages without my written confirmation"*), a naive "always-inject high-importance rules" policy broadcasts work rules during unrelated chats (writing a birthday card, asking for a shipping address) — and worse, truncates the end of long rules where critical **exception clauses** live.

### How Longtemps Solves It
Implemented in [`persona_memory/app/hot_memory.py`](../persona_memory/app/hot_memory.py) (`_tail_class`, `_compact_rule`, `_scope_query`) and [`dsh/src/host/expression.ts`](../dsh/src/host/expression.ts):

1. **Strict safety vs. interaction separation** (`_tail_class`):
   - `pinned` and `safety` (explicit `high_risk`, allergies, medical restrictions/contraindications) **always keep physical top-3 priority and bypass scope gating**.
   - `interaction` (standing agreements that only became high-priority via `importance >= 0.9`) **must pass per-turn scope gating** before entering the ephemeral tail.
2. **Multi-dimensional scope matching**:
   - Checks topic/action/object relevance, explicit user requests to restate agreements, historical effective dates ("as of Oct 7"), and short same-session public confirmations ("照办吧" / "go ahead") without leaking across private turns or topic shifts.
   - Empty tails (`0 B`) are explicitly preferred over irrelevant nagging.
3. **Clause-preserving compaction + cross-language parity**:
   - When an agreement *does* match, `_compact_rule` strips only filler prefixes while preserving the **target, all prohibitions, and trailing exception clauses** (e.g., fitting full external-drafting bans + written double-confirmation into **296 B <= 300 B**).
   - Python [`answer_value.py`](../persona_memory/retrieval/answer_value.py) and TypeScript [`expression.ts`](../dsh/src/host/expression.ts) compute the exact same byte-bounded visible tail and deduplicate cards already delivered inside the 600B core box.

### Measured Impact (`0.6.0-rc.27`)
Across the 60-day C3 frozen replay (79 questions):
- **38 / 38** out-of-scope standing-agreement tail broadcasts eliminated (`arc_03+04` tail reduced from **10,752 B → 188 B**).
- **79 / 79** core boxes remained byte-identical to `rc.26`.
- Allergy safety fixture preserved exact delivery priority (`238 B`).

---

## 3. Three-Color Graylist & Reversible Private Regression Capture

### The Problem
Binary "remember vs. delete" memory stores handle uncertainty poorly: ambiguous claims either pollute retrieval immediately or vanish silently; when a user says *"You remembered that wrong"*, deleting a single row rarely prevents a related card or shadow edge from resurfacing the same error.

### How Longtemps Solves It
- **Clock-injected Beta-Bernoulli three-color graylist** ([`persona_memory/consolidation/graylist.py`](../persona_memory/consolidation/graylist.py)):
  - **Green**: Confirmed, directly grounded active memories.
  - **Yellow**: Ambiguous, downgraded, or conflicting claims placed on observation with consequence-tiered TTLs (**7d low / 14d medium / 30d high**), independent-source deduplication, and `CONFLICTS` edge isolation.
  - **Red**: Revoked, muted, or user-flagged memories hard-filtered before scoring and graph expansion.
- **Per-reply attribution & one-click reversible correction** ([`persona_memory/app/reply_basis.py`](../persona_memory/app/reply_basis.py), [`persona_memory/app/regression_capture.py`](../persona_memory/app/regression_capture.py)):
  - Every reply records the exact intersection of *offered × injected × still-authorized* memory cards.
  - When a user flags an error, Longtemps demotes the culprit to **Red** and snapshots a redacted, versioned private regression case (`011_private_regression_cases.sql`) that replays under strict **`PRAGMA query_only=ON`** to verify the forbidden card stays blocked — and can be cleanly undone if flagged by mistake.
