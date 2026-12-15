"""SQLite-backed retry budgets for exact writable source sets."""
from functools import lru_cache
from hashlib import sha256
from pathlib import Path

from .common import change, require, stable_id


MAX_VALIDATION_FAILURES = 2
MAX_BATCH_TURNS = 3


@lru_cache(maxsize=1)
def _validator_digest():
    # A change to the instructions, evidence adapter protocol or validator starts
    # a new budget. Existing receipts remain available for diagnosis.
    from persona_memory.consolidation import jobs
    result = sha256(b"extract-slots-v4/annotation-coverage-1")
    for name in ("annotations.py","inventory_grammar.py"):
        result.update((Path(__file__).parents[1]/"ledger"/name).read_bytes())
    for name in ("jobs.py", "api.py", "fields.py", "grounding.py", "atomic.py", "intents.py", "sources.py",
                 "corrections.py", "projection.py", "lexicon.py", "lexicon.default.json"):
        result.update(Path(jobs.__file__).with_name(name).read_bytes())
    return result.hexdigest()


def fingerprint():
    from persona_memory.skills import skill_digest
    return sha256((_validator_digest() + skill_digest("consolidation_scoring")).encode("ascii")).hexdigest()


def records(snap, c):
    return [row for row in snap["batches"].values()
            if row.get("kind") == "extract_failure" and row.get("worker_user") == c["user_id"]
            and row.get("fingerprint") == fingerprint()]


def manual_run(c, request):
    if request.get("reason") == "manual":
        return request.get("retry_run") or c["turn_id"]
    return None


def quarantined(rows, run=None):
    return {ref for row in rows if row["status"] == "quarantined"
            and (run is None or row.get("manual_run") == run) for ref in row["source_refs"]}


def select(turns, rows, limit=MAX_BATCH_TURNS):
    """A failed group is retried with the same members, then only as singletons."""
    first = turns[0]["user_event_ref"]
    turns = [t for t in turns if t["session_id"] == turns[0]["session_id"]]
    marked = {ref for row in rows for ref in row["source_refs"]}
    if first not in marked:
        end = next((i for i, t in enumerate(turns) if t["user_event_ref"] in marked), len(turns))
        return turns[:min(limit, end)]
    for row in rows:
        if row["status"] == "retry" and first in row["source_refs"]:
            group = [t for t in turns if t["user_event_ref"] in row["source_refs"]]
            if [t["user_event_ref"] for t in group] == row["source_refs"]:
                return group
    return turns[:1]


def key_for(c, refs):
    return stable_id("extract-failure", c["role_id"], c["user_id"], fingerprint(), refs)


def claim_meta(snap, c, request, refs):
    run = manual_run(c, request)
    prev = snap["batches"].get(key_for(c, refs), {})
    # A quarantined singleton has a fresh bounded budget on each explicit command.
    count = prev.get("attempts", 0) if prev.get("status") == "retry" else 0
    return {"extract_fingerprint": fingerprint(), "manual_run": run,
            "validation_attempts": count, "retry_diagnostic": prev.get("diagnostic") if count else None}


def public_retry(job, row):
    count = row.get("validation_attempts", 0)
    job = {**job, "local_only":True} if row.get("local_only") else job
    return {**job, "validation_attempts": count, "retry_diagnostic": row.get("retry_diagnostic")} if count else job


def block_rescue(s,c,p):
    snap=s.snapshot(c)
    job=snap["batches"].get(p["job_id"],{})
    require(job.get("rescue") and job.get("status")=="prepared" and job.get("worker_user")==c["user_id"]
            and job.get("worker_session")==c["session_id"],"补救领取无效","denied")
    key=key_for(c,job["source_refs"])
    old=snap["batches"][key]
    require(old.get("status")=="quarantined" and old.get("rescue_attempts")==1,"补救状态已变更","conflict")
    closed={k:v for k,v in job.items() if k!="job"}
    return s.commit(c,p["op_id"],snap,[change("batches",key,{**old,"rescue_blocked":True,"rescue_attempts":0}),
                    change("batches",p["job_id"],{**closed,"status":"quarantined"})],result={"state":"quarantined"})


def report(s, c, p):
    snap = s.snapshot(c)
    job_id = p["job_id"]
    reg = snap["batches"].get(job_id, {})
    require(reg.get("purpose") == "extract" and reg.get("status") == "prepared",
            "没有已领取的抽取任务", "conflict")
    require(reg.get("worker_session") == c["session_id"] and reg.get("worker_user", "local-user") == c["user_id"],
            "工作会话与领取者不符", "denied")
    job = reg["job"]
    require(job["expected_epoch"] == snap["epoch"] and reg.get("extract_fingerprint") == fingerprint(),
            "抽取任务版本已变更", "conflict")
    code, detail = p["code"], p["diagnostic"]
    require(code in ("invalid_input", "INVALID_JSON") and isinstance(detail, str), "无效的抽取校验回执")
    ordinal = reg.get("validation_attempts", 0) + 1
    require(type(p["attempt"]) is int and p["attempt"] == ordinal, "此校验回执已过期", "conflict")
    refs = job["source_refs"]
    key = key_for(c, refs)
    previous = snap["batches"].get(key, {})
    state = "retry" if ordinal < MAX_VALIDATION_FAILURES else ("split" if len(refs) > 1 else "quarantined")
    from .jobs import _model_id
    typed_format=p.get("validation_kind")=="retryable_format"
    if reg.get("rescue") or (typed_format and ordinal>=MAX_VALIDATION_FAILURES):
        state = "quarantined"
    health = {"last_model":_model_id(p.get("extractor_model")) or previous.get("last_model"),
              "rescue_attempts":previous.get("rescue_attempts",0),
              "rescue_blocked":bool(previous.get("rescue_blocked") or reg.get("local_only") or typed_format),
              "kind":"extract_failure", "worker_user":c["user_id"], "source_refs":refs,
              "session_id":reg["session_id"], "fingerprint":fingerprint(), "manual_run":reg.get("manual_run"),
              "status":state, "attempts":ordinal, "total_failures":previous.get("total_failures", 0) + 1,
              "code":code, "diagnostic":detail[:256], "at":c["at"], "last_job_id":job_id}
    history = previous.get("recent_errors")
    if history is None:
        history = [{"at":previous["at"],"code":previous["code"]}] if previous.get("at") and previous.get("code") else []
    health["recent_errors"] = [*history[-31:], {"at":c["at"],"code":code}]
    updated = {**reg, "validation_attempts":ordinal, "retry_diagnostic":health["diagnostic"]}
    if state == "retry":
        # Only this bookkeeping commit advances the epoch. A concurrent source
        # or candidate change still invalidates the original registered job.
        updated["job"] = {**job, "expected_epoch":snap["epoch"] + 1}
    else:
        updated.pop("job")
        updated["status"] = state
    return s.commit(c, p["op_id"], snap, [change("batches", key, health), change("batches", job_id, updated)],
                    result={"state":state, "attempts":ordinal},
                    annotation_request=dict(job_id=job_id,state="QUARANTINED" if state=="quarantined" else "REJECTED"))
