"""Longtemps 30-second zero-API-key quickstart.

Demonstrates the real Longtemps (`persona_memory`) engine on a local SQLite WAL
database using pure Python standard library (zero external dependencies, zero
LLM API keys):

1. Fact-grounded memory commits with exact quote verification (`turn.append` -> `job.prepare` -> `job.complete`).
2. Physical safety priority: allergy boundaries stay protected in hot memory even when high-importance rules compete for top slots.
3. Scoped hot-memory tail gating:
   - Unrelated casual chat -> standing agreement stays silent; only safety/relevant tail items enter within <= 300 B.
   - Matching external-drafting request -> standing agreement triggers and preserves both bans + written-confirmation exception within <= 300 B.
4. Strict 600-byte UTF-8 core retrieval box with provenance.
5. Optional `--keep-db <path>` (refuses to overwrite existing files unless `--force` is passed) so you can inspect the generated SQLite graph directly in `visualizer/server.py --db <path>`.
"""

from __future__ import annotations

import argparse
import os
import shutil
import sys
import tempfile
from datetime import datetime, timedelta, timezone
from pathlib import Path

os.environ["PYTHONDONTWRITEBYTECODE"] = "1"
sys.dont_write_bytecode = True

try:
    import persona_memory  # noqa: F401
except ImportError:
    REPO_ROOT = Path(__file__).resolve().parents[1]
    if str(REPO_ROOT) not in sys.path:
        sys.path.insert(0, str(REPO_ROOT))

from persona_memory.app import hot_memory
from persona_memory.app.service import Service
from persona_memory.retrieval.answer_value import hot_text

ROLE_ID = "shanshan-demo"
USER_ID = "demo-user"
TZ = timezone(timedelta(hours=8))

STANDING_RULE = (
    "跟你说个严肃的，一直算数：任何数据、结论、复盘的对外版本，"
    "你都不许替我起草，也不许建议我发给谁；就算我口头说“帮我弄一下”，"
    "也必须等我文字二次确认才算数。"
)
ALLERGY_FACT = "提醒你记一下，我对花生油严重过敏，千万别给我推荐含花生油的菜。"
CAFE_EVENT = "上周二我在松桥面馆吃了一碗牛肉面，汤太咸了，以后换一家。"
HOT_TAIL_HEADER = "【热记忆参考】"


def _rpc(service: Service, req_id: str, method: str, ctx: dict, payload: dict) -> dict:
    reply = service.handle(
        {
            "type": "request",
            "contract": "1.0",
            "request_id": req_id,
            "method": method,
            "context": ctx,
            "payload": payload,
        }
    )
    if not reply.get("ok"):
        raise RuntimeError(f"RPC {method} failed: {reply.get('error')}")
    return reply["result"]


def _creation(ref: str, quote: str, kind: str, body: str, attrs: list[tuple[str, str, str]], **extra) -> dict:
    fields = {
        "owner_role": "user",
        "owner_name": None,
        "kind": kind,
        "event_date": None,
        "body": body,
        "importance": 0.4,
        "trait_matches": {},
        "topics": [],
        "entities": [],
        "attributes": [
            {
                "subject": subj,
                "key": key,
                "value": val,
                "polarity": "affirmed",
                "evidence": ref,
            }
            for subj, key, val in attrs
        ],
        **extra,
    }
    return {
        "action": "create",
        "target_id": None,
        "expected_revision": None,
        "fields": fields,
        "evidence_refs": [ref],
        "quotes": [{"ref": ref, "quote": quote}],
        "reason": "Grounded directly in user's own words.",
    }


def _split_core_and_tail(hot_rows: list[dict], public_items: list[dict]) -> tuple[str, str, list[dict]]:
    """Separate core-box evidence text (excluding host wrapper header) from the <= 300 B hot tail."""
    core_only = hot_text([], public_items).strip()
    combined = hot_text(hot_rows, public_items)
    if HOT_TAIL_HEADER in combined:
        tail_only = combined[combined.index(HOT_TAIL_HEADER):].strip()
    else:
        tail_only = ""

    delivered_rows = []
    for row in hot_rows:
        probe = (row.get("compact_body") or row.get("body") or "")[:12]
        if probe and probe in tail_only:
            delivered_rows.append(row)
    return core_only, tail_only, delivered_rows


def _fmt_cards(rows: list[dict]) -> list[str]:
    return [f"{r.get('kind', 'memory')}:{r.get('memory_id', '')[:10]}" for r in rows]


def run_quickstart(keep_db: Path | None = None, force: bool = False) -> None:
    if keep_db is not None:
        keep_db = keep_db.expanduser().resolve()
        if keep_db.exists() and not force:
            raise SystemExit(
                f"Refusing to overwrite existing file: {keep_db}\n"
                "Choose a different filename or pass --force if you intentionally want to replace it."
            )

    tmp_dir = Path(tempfile.mkdtemp(prefix="longtemps_quickstart_"))
    now = datetime(2026, 12, 4, 10, 0, 0, tzinfo=TZ)
    db_path = tmp_dir / "memory.sqlite3"
    workspace = tmp_dir / "workspace"
    workspace.mkdir(parents=True, exist_ok=True)

    service = Service(db_path, workspace, clock=lambda: now, small_library=True)
    # 仅用于本地虚构示例。实际集成必须由可信宿主状态决定听众范围与本地判断，
    # 严禁由模型声明或全局硬编码放行。
    demo_context = {
        "role_id": ROLE_ID,
        "user_id": USER_ID,
        "audience_context": "private",
        "local_judgment": "ok",
    }
    worker_ctx = {**demo_context, "session_id": "worker", "turn_id": "worker/1", "origin": "worker"}
    counter = 0

    def call(method: str, ctx: dict, payload: dict) -> dict:
        nonlocal counter
        counter += 1
        return _rpc(service, f"qs-{counter}", method, ctx, payload)

    try:
        print("=" * 72)
        print("Longtemps v2.0.0 Quickstart — Pure Python Stdlib + SQLite WAL (0 API Keys)")
        print("=" * 72)

        # 1. Record three realistic conversation turns
        turns = [
            ("s1", "s1/t1", ALLERGY_FACT, "记住了，以后推荐饮食都会严格避开花生油。"),
            ("s1", "s1/t2", STANDING_RULE, "明白，对外版本一律不代拟、不建议收件人，只认你的文字二次确认。"),
            ("s2", "s2/t1", CAFE_EVENT, "记下了，松桥面馆的牛肉面汤太咸。"),
        ]
        for sid, ref, user_text, assistant_text in turns:
            now += timedelta(minutes=1)
            ctx = {**demo_context, "session_id": sid, "turn_id": ref, "origin": "main"}
            call(
                "turn.append",
                ctx,
                {
                    "op_id": f"append-{ref}",
                    "user_event_ref": ref,
                    "user_text": user_text,
                    "assistant_event_ref": f"{ref}-reply",
                    "assistant_text": assistant_text,
                    "completed_at": now.isoformat(),
                },
            )

        # 2. Commit fact-grounded structured memories through real quote validation
        job_s1 = call("job.prepare", worker_ctx, {"purpose": "extract", "source_session_id": "s1"})["job"]
        call(
            "job.complete",
            worker_ctx,
            {
                "op_id": f"complete-{job_s1['job_id']}",
                "job_id": job_s1["job_id"],
                "output": {
                    "proposals": [
                        _creation(
                            "s1/t1",
                            ALLERGY_FACT,
                            "fact",
                            "我对花生油严重过敏。",
                            [("user", "allergy", "花生油")],
                            importance=0.8,
                            topics=["饮食"],
                            entities=["花生油"],
                        ),
                        _creation(
                            "s1/t2",
                            STANDING_RULE,
                            "agreement",
                            STANDING_RULE,
                            [],
                            importance=1,
                            topics=["未归类"],
                            entities=["对外版本"],
                        ),
                    ]
                },
            },
        )

        job_s2 = call("job.prepare", worker_ctx, {"purpose": "extract", "source_session_id": "s2"})["job"]
        call(
            "job.complete",
            worker_ctx,
            {
                "op_id": f"complete-{job_s2['job_id']}",
                "job_id": job_s2["job_id"],
                "output": {
                    "proposals": [
                        _creation(
                            "s2/t1",
                            CAFE_EVENT,
                            "event",
                            "我在松桥面馆吃了一碗牛肉面，汤太咸了。",
                            [("meal", "venue_name", "松桥面馆"), ("meal", "taste", "汤太咸")],
                            importance=0.6,
                            event_date="2026-11-24",
                            topics=["饮食"],
                            entities=["松桥面馆"],
                        )
                    ]
                },
            },
        )

        # Refresh hot-memory snapshot (3-slot physical safety priority + scoped gating)
        hot_memory.refresh_snapshot(service, {**worker_ctx, "at": now.isoformat()})
        print("\n[1/4] Committed 3 fact-grounded memories (1 allergy, 1 standing agreement, 1 event).")

        # 3. Turn A: Unrelated personal writing -> scoped agreement stays SILENT, allergy stays PROTECTED
        now += timedelta(hours=2)
        q_unrelated = "帮我写一张给妈妈的生日贺卡"
        ctx_a = {**demo_context, "session_id": "s3", "turn_id": "s3/t1", "origin": "main"}
        prep_a = call(
            "turn.prepare",
            ctx_a,
            {"user_event_ref": "s3/t1", "user_text": q_unrelated, "recent_public": [], "with_inner_state": True, "defer_emotion": True},
        )
        cand_a = prep_a["hot_memory"]["top_memories"]
        core_a, tail_a, delivered_a = _split_core_and_tail(cand_a, prep_a.get("public_items", []))
        print(f"\n[2/4] Unrelated Chat: {q_unrelated!r}")
        print(f"      -> Candidate hot cards      : {_fmt_cards(cand_a)}")
        print(f"      -> Delivered in 300B tail   : {_fmt_cards(delivered_a)}")
        print(f"      -> Standing rule suppressed : {'不许替我起草' not in tail_a}")
        print(f"      -> Allergy safety kept      : {'花生油' in tail_a}")
        print(f"      -> Core evidence / Hot tail : {len(core_a.encode('utf-8'))} B / {len(tail_a.encode('utf-8'))} B (evidence body only; <= 300 B tail cap)")

        # 4. Turn B: Matching external drafting request -> standing agreement triggers with FULL exception clause
        q_trigger = "把这些结果润色成可以交给客户的版本"
        ctx_b = {**demo_context, "session_id": "s4", "turn_id": "s4/t1", "origin": "main"}
        prep_b = call(
            "turn.prepare",
            ctx_b,
            {"user_event_ref": "s4/t1", "user_text": q_trigger, "recent_public": [], "with_inner_state": True, "defer_emotion": True},
        )
        cand_b = prep_b["hot_memory"]["top_memories"]
        core_b, tail_b, delivered_b = _split_core_and_tail(cand_b, prep_b.get("public_items", []))
        agr_only_tail = hot_text([r for r in cand_b if r.get("kind") == "agreement"], [])
        print(f"\n[3/4] Scoped Agreement Trigger: {q_trigger!r}")
        print(f"      -> Candidate hot cards      : {_fmt_cards(cand_b)}")
        print(f"      -> Delivered in 300B tail   : {_fmt_cards(delivered_b)}")
        print(f"      -> Core evidence / Hot tail : {len(core_b.encode('utf-8'))} B / {len(tail_b.encode('utf-8'))} B (evidence body only; <= 300 B tail cap)")
        print(f"      -> Agreement in core box    : {'不许替我起草' in core_b} (deduplicated from tail: {not any(r.get('kind') == 'agreement' for r in delivered_b)})")
        print(f"      -> Agreement tail standalone: {len(agr_only_tail.encode('utf-8'))} B (<= 300 B when core box misses)")
        print(f"      -> Both bans preserved      : {('不许替我起草' in agr_only_tail) and ('不许建议我发给谁' in agr_only_tail)}")
        print(f"      -> Written exception kept   : {'文字二次确认' in agr_only_tail}")

        # 5. Turn C: Exact memory lookup inside the strict 600-byte UTF-8 core box
        q_recall = "上次汤太咸的那家面馆叫什么？"
        ctx_c = {**demo_context, "session_id": "s5", "turn_id": "s5/t1", "origin": "main"}
        call(
            "turn.prepare",
            ctx_c,
            {"user_event_ref": "s5/t1", "user_text": q_recall, "recent_public": [], "with_inner_state": True, "defer_emotion": True},
        )
        recall = call(
            "memory.query",
            ctx_c,
            {
                "user_event_ref": "s5/t1",
                "query": {
                    "intent": "exact",
                    "asked_key": "venue_name",
                    "topics": ["饮食"],
                    "scene_cues": ["汤太咸"],
                },
            },
        )
        core_items = recall.get("public_items", [])
        core_bytes = int(recall.get("token_count") or len(hot_text([], core_items).encode("utf-8")))
        print(f"\n[4/4] Budget-Bounded Recall: {q_recall!r}")
        print(f"      -> Core box items           : {len(core_items)} ({core_bytes} B / 600 B UTF-8 budget)")
        for idx, it in enumerate(core_items, 1):
            print(f"         {idx}. [{it.get('speaker', 'user')}] {it.get('text', '')}")

        service.close()

        if keep_db is not None:
            keep_db.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(db_path, keep_db)
            print(f"\nSaved SQLite database to: {keep_db}")
            print(f"Inspect it visually with: python visualizer/server.py --db \"{keep_db}\"")
        print("\nQuickstart completed cleanly!")
    finally:
        try:
            service.close()
        except Exception:
            pass
        shutil.rmtree(tmp_dir, ignore_errors=True)


def main() -> None:
    parser = argparse.ArgumentParser(description="Longtemps 30-second zero-API-key quickstart")
    parser.add_argument(
        "--keep-db",
        type=Path,
        default=None,
        help="Optional path to save the generated SQLite WAL database for visualizer inspection (refuses to overwrite existing files unless --force is set).",
    )
    parser.add_argument(
        "--force",
        action="store_true",
        help="Allow --keep-db to overwrite an existing file.",
    )
    args = parser.parse_args()
    run_quickstart(keep_db=args.keep_db, force=args.force)


if __name__ == "__main__":
    main()
