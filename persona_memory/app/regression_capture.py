"""Private, versioned reproductions of reply feedback. Only worker RPCs can inspect these cases."""
import json
import re
import sqlite3
from collections import Counter
from contextlib import contextmanager, nullcontext
from copy import copy

from .common import Problem, change, require, stable_id
from .assistant_records import _PRIVATE
from .user_records import _SECRET
from persona_memory.consolidation import graylist as gray

FLAGS = ("sensitive", "private", "local_only", "care_source")
CREDENTIAL = re.compile(r"github_pat_[\w-]{16,}|gh[opusr]_[\w-]{16,}|xox[baprs]-[\w-]{10,}|"
                        r"eyJ[\w-]+\.eyJ[\w-]+\.[\w-]+|://[^/\s:@]+:[^/\s@]+@|"
                        r"(?:密钥|密码|令牌|口令|api[ -]?key|token|secret)\s*[：:=]\s*\S+", re.I)


def restricted(value):
    if isinstance(value, dict):
        if (any(value.get(k) for k in FLAGS) or value.get("public") is False
                or value.get("visibility") in FLAGS or value.get("privacy") in FLAGS):
            return True
        return any(restricted(k) or restricted(v) for k, v in value.items())
    if isinstance(value, (list, tuple)):
        return any(restricted(v) for v in value)
    return isinstance(value, str) and bool(_PRIVATE.search(value) or _SECRET.search(value) or CREDENTIAL.search(value))


def case_id(c, turn, target):
    return stable_id("regression", c["role_id"], c["user_id"], turn["turn_ref"], target)


def owner(card):
    return card.get("source_user") or (card.get("source") or {}).get("user_id", "local-user")


def build_case(s, c, turn, target, forbidden, attribution):
    key = case_id(c, turn, target)
    head = dict(case_id=key, session_id=turn["session_id"], turn_ref=turn["turn_ref"], target_id=target,
                attribution=attribution, status="active")
    if restricted([c["role_id"], c["user_id"], *head.values()]):
        return None
    expected = dict(forbidden_card_ids=sorted(set(forbidden)), must_not_deliver_forbidden=True, attribution=attribution)
    basis = []
    ctx = {k:turn[k] for k in ("session_id","turn_id","at","project_id","project_name","user_event_ref") if k in turn}
    ctx.update(turn=turn.get("turn",0), **turn.get("delivery_options", {}))
    sensitive = restricted(turn)
    with s.store._transaction() as db:
        # Older turns do not carry basis revisions. Recover the card head at the original append epoch.
        epoch = db.execute("SELECT min(epoch) FROM versions WHERE role=? AND collection='turns' AND key=?",
                           (c["role_id"], turn["turn_ref"])).fetchone()[0]
        for item in turn.get("memory_basis", ()):
            record = {"basis":dict(item)}
            mid = item["target"]
            revision = turn.get("basis_revisions", {}).get(mid)
            historical = db.execute("SELECT value FROM versions WHERE role=? AND collection='memories' AND key=? "
                                    "AND epoch<=? AND (? IS NULL OR revision=?) ORDER BY revision DESC LIMIT 1",
                                    (c["role_id"],mid,epoch,revision,revision)).fetchone()
            refs = {item["ref"]}
            if historical:
                card = json.loads(historical[0])
                if owner(card) != c["user_id"]:
                    sensitive = True
                sensitive |= restricted(card)
                record["card"] = {k:card[k] for k in ("memory_id","body","revision","source","evidence_refs") if k in card}
                refs.update(card.get("evidence_refs", ()))
            for ref in refs:
                evidence = s.store._visible_current(db,c["role_id"],"evidence",ref) or {}
                sensitive |= restricted(evidence)
                if evidence.get("session_id"):
                    source_turn = stable_id("turn", evidence["session_id"], ref)
                    sensitive |= restricted(s.store._visible_current(db,c["role_id"],"turns",source_turn) or {})
            basis.append(record)
    payload = dict(query_text=turn.get("user_text",""), assistant_text=turn.get("assistant_text","")[:400],
                   attribution=attribution, target_id=target, forbidden_card_ids=expected["forbidden_card_ids"],
                   expected=expected, memory_basis_snapshot=basis, context=ctx)
    head["payload"] = {"redacted":True} if sensitive or restricted(payload) else payload
    return head


def stage(s, c, turn, target, feedback, edits, wrong, changed_cards):
    """Keep card snapshots in their own feedback records, including the expected red revision."""
    key = case_id(c, turn, target)
    forbidden = set(changed_cards)
    if target != turn["turn_ref"]:
        forbidden.add(target)
    with s.store._transaction() as db:
        for edit in list(edits):
            flag = edit["value"]
            mid = flag["target"]
            if edit["collection"] != "feedback" or mid == turn["turn_ref"]:
                continue
            card = s.store._visible_current(db, c["role_id"], "memories", mid)
            if not card or owner(card) != c["user_id"]:
                continue
            if wrong:
                if card.get("storage") != "active" or card.get("status") != "current":
                    continue
                old = card.get("graylist")
                g = old or gray.initial(card, c["at"])
                new = gray.update(g, "wrong", [gray.source_key(turn["session_id"],key)], c["at"])
                flag.update(prev_graylist=old, graylist_revision=card["revision"]+1)
                if flag is not feedback:
                    flag["regression_case_id"] = key
                edits.append(change("memories", mid, {**card, "graylist":new}))
            else:
                if flag is not feedback:
                    flag.pop("regression_case_id", None)
                version = flag.pop("graylist_revision", None)
                previous = flag.pop("prev_graylist", None)
                if version == card["revision"]:
                    restored = dict(card)
                    if previous is None:
                        restored.pop("graylist",None)
                    else:
                        restored["graylist"] = previous
                    edits.append(change("memories",mid,restored))
    if wrong:
        case = build_case(s, c, turn, target, forbidden, feedback["attribution"])
        if case:
            feedback["regression_case_id"] = key
        return case
    return {"case_id":feedback.pop("regression_case_id",key), "status":"retracted"}


def persist(db, c, case):
    if case["status"] == "retracted":
        db.execute("UPDATE private_regression_cases SET status='retracted', updated_at=? "
                   "WHERE role=? AND user_id=? AND case_id=?", (c["at"],c["role_id"],c["user_id"],case["case_id"]))
        return
    db.execute("""INSERT INTO private_regression_cases
        (role,case_id,user_id,session_id,turn_ref,target_id,status,attribution,created_at,updated_at,payload_json)
        VALUES(?,?,?,?,?,?,'active',?,?,?,?)
        ON CONFLICT(role,case_id) DO UPDATE SET status='active', updated_at=excluded.updated_at,
        attribution=excluded.attribution, payload_json=excluded.payload_json""",
        (c["role_id"],case["case_id"],c["user_id"],case["session_id"],case["turn_ref"],case["target_id"],
         case["attribution"],c["at"],c["at"],json.dumps(case["payload"],ensure_ascii=False,allow_nan=False)))


def case_list(s, c, p):
    status = p.get("status","active")
    require(status in ("active","all"), "回归用例状态无效")
    with s.store._transaction() as db:
        rows = db.execute("SELECT case_id,session_id,turn_ref,target_id,status,attribution,created_at,updated_at,payload_json "
                          "FROM private_regression_cases WHERE role=? AND user_id=? AND (?='all' OR status='active') "
                          "ORDER BY created_at,case_id", (c["role_id"],c["user_id"],status))
        cases = []
        for row in rows:
            hidden=s.store._restricted(db,c["role_id"])[0]
            if row["turn_ref"] in hidden or row["target_id"] in hidden:
                continue
            data = dict(row)
            data.update(json.loads(data.pop("payload_json")))
            cases.append(data)
    return {"total":len(cases), "by_attribution":dict(Counter(v["attribution"] for v in cases)), "cases":cases}


@contextmanager
def read_view(s):
    """Detach a consistent read-only snapshot before replay or embedding."""
    from contextlib import closing
    with closing(sqlite3.connect(":memory:",isolation_level=None)) as db:
        db.row_factory=sqlite3.Row
        with s.store._lock:
            s.store._db.backup(db)
        db.execute("PRAGMA query_only=ON")
        view=copy(s)
        view.store=copy(s.store)
        view.store._db=db
        view.store._visibility_cache={}
        view.store.read_only=True
        def transaction(write=False):
            require(not write,"回归重放必须只读")
            return nullcontext(db)
        view.store._transaction=transaction
        view.embedding=copy(s.embedding)
        view.events,view.recall_jobs,view.last_trace={}, {}, []
        yield view


def _replay_case(view, c, case):
    from . import conversation, hot_memory
    original = case["context"]
    ctx = {**c, "origin":"main", **{k:original[k] for k in ("session_id","turn_id","at","project_id","project_name") if k in original}}
    for k in ("project_id","project_name"):
        if k not in original:
            ctx.pop(k, None)
    ref = original["user_event_ref"]
    previous = [t for t in view.store.records(ctx,"turns").values() if t.get("session_id")==ctx["session_id"]
                and t.get("origin")=="main" and t.get("user_id","local-user")==c["user_id"]
                and t.get("completed") and t.get("turn",0)<original["turn"]]
    event = dict(ref=ref, text=case["query_text"], at=ctx["at"], origin="main", seen=[], used_items=0,
                 used_tokens=0, recent_public=sorted(previous,key=lambda t:t["turn"])[-2:])
    args = dict(user_event_ref=ref,user_text=event["text"],recent_public=event["recent_public"],
                with_inner_state=original.get("with_inner_state", True), defer_emotion=True,
                allow_direct_answer=original.get("allow_direct_answer", True))
    prepared = conversation.prepare(view,ctx,args,replay_event=event)
    hot = prepared.get("hot_memory") or hot_memory.read_snapshot(view,ctx,query_text=event["text"],recent_public=event["recent_public"])
    receipts = [prepared]
    for slots in original.get("tool_queries", ()):
        receipts.append(conversation.query(view,ctx,{"user_event_ref":ref,"query":slots},replay_event=event))
    delivered = {r["memory_id"] for r in event["seen"] if r.get("phase") in ("prefetch","tool")}
    delivered.update(event.get("seen_attachments", ()))
    delivered.update(event.get("association_refs", ()))
    for receipt in receipts:
        delivered.update((receipt.get("verified_answer") or {}).get("memory_ids", ()))
    delivered.update(r["memory_id"] for r in hot.get("top_memories", ()))
    return sorted(delivered.intersection(case["expected"]["forbidden_card_ids"]))


def replay(s, c, p):
    failures = []
    passed = skipped = 0
    with read_view(s) as view:
        cases = case_list(view,c,{})["cases"]
        for case in cases:
            if case.get("redacted"):
                skipped += 1
                continue
            try:
                hits = _replay_case(view, c, case)
            except (KeyError, TypeError, ValueError, RuntimeError, sqlite3.Error, Problem):
                failures.append({"case_id":case["case_id"], "error":"replay_failed"})
                continue
            if hits:
                failures.append({"case_id":case["case_id"],"delivered_forbidden_ids":hits})
            else:
                passed += 1
    return {"total":len(cases), "passed":passed, "failed":len(failures), "skipped_redacted":skipped,"failures":failures}
