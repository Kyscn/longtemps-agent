"""Persist clarification state through the same role transaction as its effects."""

from copy import deepcopy
from datetime import timedelta
from hashlib import sha256
import json
import re

from .common import Plan, VersionConflict, instant


QUESTION = "你刚才指的是哪一件事？"
REQUESTS = {"pin", "unpin", "confirm", "correct", "restore", "revoke"}
OPEN = {"pending", "asked"}


def _result(state="noop", changeset=None, question=None):
    return {"state": state, "changeset": changeset, "question": question}


def _ctx(snapshot):
    ctx = snapshot.get("ctx", {})
    if not snapshot.get("role_id") or ctx.get("role_id") != snapshot["role_id"]:
        raise ValueError("clarification context role mismatch")
    return ctx


def _participant(row, ctx):
    # A missing user_id identifies the single implicit user of a role.
    return row.get("role_id") == ctx.get("role_id") and row.get("user_id") == ctx.get("user_id")


def _same_turn(event, ctx):
    return (bool(event.get("session_id")) and bool(event.get("turn_id"))
            and event["session_id"] == ctx.get("session_id")
            and event["turn_id"] == ctx.get("turn_id"))


def _user(event, ctx):
    return (isinstance(event, dict) and _participant(event, ctx)
            and event.get("origin") == "main" and event.get("speaker") == "user"
            and event.get("writable") is not False and event.get("completed") is not False
            and event.get("public") is not False and not event.get("injected")
            and not event.get("derived_from") and not event.get("quoted_ref")
            and event.get("status") not in {"revoked", "superseded"}
            and event.get("source_type") not in {"hypothetical", "reported", "assistant_recall"}
            and isinstance(event.get("text"), str) and bool(event["text"].strip())
            and bool(event.get("session_id")) and bool(event.get("turn_id")))


def _source(action, snapshot, at):
    ctx = _ctx(snapshot)
    ref = action.get("user_event_ref")
    if not isinstance(ref, str) or not ref:
        raise ValueError("missing user event reference")
    event = snapshot.get("evidence", {}).get(ref, {})
    if (not _user(event, ctx) or event.get("ref", ref) != ref
            or ctx.get("origin") not in {"main", "worker"}
            or (ctx["origin"] == "main" and not _same_turn(event, ctx))
            or instant(event["at"]) > instant(at)):
        raise ValueError("clarification requires a bound public user event")
    return event


def _question_key(ctx, source_ref, request):
    identity = [ctx["role_id"], ctx.get("user_id"), source_ref, request]
    digest = sha256(json.dumps(identity, ensure_ascii=False).encode("utf8")).hexdigest()
    return "q-" + digest[:24]


def _get_question(action, snapshot):
    ctx = _ctx(snapshot)
    key = action.get("question_ref")
    row = snapshot.get("clarifications", {}).get(key)
    if not row or not _participant(row, ctx) or row.get("question_ref") != key:
        raise ValueError("unknown clarification for this participant")
    return row


def register(action, snapshot, at, candidates):
    """Store private candidate revisions. Only a visible assistant event marks 'asked'."""
    ctx = _ctx(snapshot)
    if action.get("expected_epoch", snapshot["epoch"]) != snapshot["epoch"]:
        raise VersionConflict("stale clarification epoch")
    event = _source(action, snapshot, at)
    request = action.get("requested_action", action["action"])
    if request not in REQUESTS:
        raise ValueError("unknown requested memory action")
    key = _question_key(ctx, action["user_event_ref"], request)
    if key in snapshot.get("clarifications", {}):
        return _result()
    if not isinstance(candidates, (tuple, list)) or not candidates:
        raise ValueError("clarification needs at least one scoped candidate")
    revisions = {}
    for target_id in candidates:
        memory = snapshot.get("memories", {}).get(target_id, {})
        if (memory.get("role_id") != ctx["role_id"] or memory.get("status") != "current"
                or type(memory.get("revision")) is not int):
            raise ValueError("clarification candidate is unavailable")
        revisions[target_id] = memory["revision"]
    source_ctx = {name: event[name] for name in ("role_id", "session_id", "turn_id", "origin")}
    if "user_id" in event:
        source_ctx["user_id"] = event["user_id"]
    expires = instant(at) + timedelta(days=7)
    row = {
        "clarification_id": key, "question_ref": key, "question": QUESTION,
        "role_id": ctx["role_id"], "user_id": ctx.get("user_id"), "status": "pending",
        "session_id": event["session_id"], "turn_id": event["turn_id"],
        "source_ctx": source_ctx, "source_ref": action["user_event_ref"], "request_quote": event["text"],
        "source_at": event["at"], "created_at": instant(at).isoformat(),
        "expires_at": expires.isoformat(), "deferred": ctx["origin"] == "worker" or action.get("deferred") is True,
        "requested_action": request, "candidate_revisions": revisions,
    }
    # Carry the proposed correction through the private item; validate it against
    # the original user evidence when executing the action.
    if "fields" in action:
        row["fields"] = deepcopy(action["fields"])
    plan = Plan(snapshot, action["op_id"])
    plan.put("clarifications", key, row)
    prospective = dict(snapshot, clarifications={**snapshot.get("clarifications", {}), key: row})
    offer = offer_clarification(prospective, at)
    question = offer["question"] if offer and offer["question_ref"] == key else None
    return _result("pending", plan.finish([row["source_ref"]]), question)


def offer_clarification(snapshot, at):
    """Select one neutral question for a real main turn, without recording delivery."""
    ctx = _ctx(snapshot)
    if ctx.get("origin") != "main":
        return None
    now = instant(at)
    current_users = [event for event in snapshot.get("evidence", {}).values()
                     if _user(event, ctx) and _same_turn(event, ctx) and instant(event["at"]) <= now]
    if not current_users:
        return None
    user_at = max(instant(event["at"]) for event in current_users)
    rows = [row for row in snapshot.get("clarifications", {}).values() if _participant(row, ctx)]
    if any(_same_turn(row.get("presentation", {}), ctx) for row in rows):
        return None
    eligible = [row for row in rows if row["status"] == "pending"
                and instant(row["source_at"]) <= user_at and now < instant(row["expires_at"])
                and (not row["deferred"] or (
                    user_at >= instant(row["created_at"]) and not _same_turn(row["source_ctx"], ctx)))]
    if not eligible:
        return None
    chosen = min(eligible, key=lambda row: (instant(row["created_at"]), row["question_ref"]))
    return {"question_ref": chosen["question_ref"], "question": chosen["question"]}


def _write(action, snapshot, row, refs=()):
    plan = Plan(snapshot, action["op_id"])
    plan.put("clarifications", row["question_ref"], row)
    return plan.finish(refs)


def _present(action, snapshot, row, at):
    ctx = _ctx(snapshot)
    ref = action.get("visible_event_ref")
    event = snapshot.get("visible_events", {}).get(ref, {})
    if (ctx.get("origin") != "main" or not ref or not _participant(event, ctx)
            or not _same_turn(event, ctx) or event.get("ref", ref) != ref
            or event.get("origin") != "main" or event.get("speaker") != "assistant"
            or event.get("visible") is not True or event.get("question_ref") != row["question_ref"]
            or row["question"] not in event.get("text", "")
            or not instant(row["created_at"]) <= instant(event["at"]) <= instant(at)):
        raise ValueError("missing bound visible question event")
    if row.get("presentation", {}).get("visible_event_ref") == ref:
        return _result()
    offer = offer_clarification(snapshot, at)
    if row["status"] != "pending" or not offer or offer["question_ref"] != row["question_ref"]:
        raise ValueError("question cannot be presented on this turn")
    presentation = {name: event[name] for name in ("session_id", "turn_id", "at")}
    presentation["visible_event_ref"] = ref
    updated = dict(row, status="asked", presentation=presentation)
    # visible_event_ref belongs to the host public-event journal. It need not
    # have a user evidence record in the database.
    return _result("ready", _write(action, snapshot, updated, [row["source_ref"]]))


def _reply(action, snapshot, row, at):
    evidence = _source(action, snapshot, at)
    presentation = row.get("presentation", {})
    if (not presentation or evidence.get("reply_to") != presentation["visible_event_ref"]
            or evidence["session_id"] != presentation["session_id"]
            or evidence["turn_id"] == presentation["turn_id"]
            or instant(evidence["at"]) < instant(presentation["at"])):
        raise ValueError("answer does not refer to this displayed question")
    return evidence


def _merge(base, closure):
    """Merge disjoint object updates under exactly one op_id and expected epoch."""
    if base is None:
        return closure
    merged = deepcopy(base)
    if any(merged[k] != closure[k] for k in ("op_id", "expected_epoch")):
        raise ValueError("clarification changeset identity mismatch")
    for key in ("preconditions", "changes", "export_keys"):
        merged[key].extend(closure[key])
    merged["evidence_refs"] = list(dict.fromkeys(closure["evidence_refs"] + merged["evidence_refs"]))
    return merged


def _verified_resolution(action, snapshot, event):
    """T00 supplies the registered worker's validated T03 resolve proposal."""
    proof = snapshot.get("clarification_resolution") or {}
    ref = action["user_event_ref"]
    quotes = proof.get("quotes") or []
    if (proof.get("action") != "resolve" or not proof.get("proposal_id")
            or proof.get("fields", {}).get("clarification_id") != action["question_ref"]
            or proof.get("target_id") != action.get("target_id")
            or proof.get("expected_revision") != action.get("expected_revision")
            or proof.get("evidence_refs") != [ref] or not quotes
            or any(q.get("ref") != ref or not q.get("quote") or q["quote"] not in event["text"] for q in quotes)):
        raise ValueError("answer lacks the registered worker's bound resolution")


def _answer(action, snapshot, row, at, skip):
    event = _reply(action, snapshot, row, at)
    if row["status"] not in OPEN:
        previous = row["status"] == "skipped" if skip else (
            row["status"] == "answered" and row.get("target_id") == action.get("target_id"))
        if previous and row.get("answer_ref") == action["user_event_ref"]:
            return _result()
        raise ValueError("clarification is closed")
    if instant(at) >= instant(row["expires_at"]):
        updated = dict(row, status="expired", closed_at=instant(at).isoformat())
        return _result("ready", _write(action, snapshot, updated))
    if row["status"] != "asked":
        raise ValueError("clarification has not been asked")
    updated = dict(row, closed_at=instant(at).isoformat(), answer_ref=action["user_event_ref"])
    refs = [row["source_ref"], action["user_event_ref"]]
    if skip:
        explicit_skip = re.fullmatch(
            r"(?:这个问题|这次|这题|那就|那)?[，,\s]*(?:先|暂时)?"
            r"(?:跳过(?:这个问题|这次|这题)?|不回答(?:这个问题)?|不说这个|不想回答|不用问了|别再问了)"
            r"(?:吧|了)?[。.!！\s]*", event["text"].strip(),
        )
        if not explicit_skip and event.get("clarification_choice") != "skip":
            raise ValueError("no explicit skip in the bound user event")
        updated["status"] = "skipped"
        return _result("ready", _write(action, snapshot, updated, refs))
    target = action.get("target_id")
    _verified_resolution(action, snapshot, event)
    if not isinstance(target, str) or type(action.get("expected_revision")) is not int:
        raise ValueError("invalid clarification target")
    current = snapshot.get("memories", {}).get(target, {})
    if target not in row["candidate_revisions"]:
        raise ValueError("target is outside registered clarification candidates")
    if current and current.get("role_id") != row["role_id"]:
        raise ValueError("clarification target belongs to another role")
    if (current.get("status") != "current" or current.get("revision") != row["candidate_revisions"][target]
            or action.get("expected_revision") != current["revision"]):
        raise VersionConflict("clarification target or revision changed")
    updated.update(status="answered", target_id=target)
    delegated = None
    # Selecting a referent does not itself reconfirm the selected statement.
    confirmation = snapshot.get("action_interpretation") or {}
    separate_confirmation = (
        confirmation.get("action") == "confirm" and confirmation.get("user_event_ref") == action["user_event_ref"]
        and confirmation.get("target_id") == target and confirmation.get("expected_revision") == current["revision"]
    )
    if row["requested_action"] != "confirm" or separate_confirmation:
        from .actions import plan_memory_action
        request = {"op_id": action["op_id"], "action": row["requested_action"],
                   "user_event_ref": row["source_ref"], "target_id": target,
                   "expected_revision": current["revision"]}
        source_ctx = row["source_ctx"]
        if row["requested_action"] == "confirm":
            request["user_event_ref"] = action["user_event_ref"]
            source_ctx = {k: event[k] for k in ("role_id", "session_id", "turn_id", "origin")}
            if "user_id" in event:
                source_ctx["user_id"] = event["user_id"]
        if "fields" in row:
            request["fields"] = deepcopy(row["fields"])
        effect = plan_memory_action(request, snapshot, at, resolved_target=target, source_ctx=source_ctx)
        if effect["state"] == "pending":
            raise ValueError("clarified action still has multiple targets")
        delegated = effect["changeset"]
    return _result("ready", _merge(delegated, _write(action, snapshot, updated, refs)))


def plan_clarification(action, snapshot, at):
    """Plan a register/presented/answer/skip/expire transition for T02 to commit."""
    verb = action["action"].removeprefix("clarification_")
    if action.get("expected_epoch", snapshot["epoch"]) != snapshot["epoch"]:
        raise VersionConflict("stale clarification epoch")
    if verb == "register":
        return register(action, snapshot, at, action.get("candidate_ids", []))
    row = _get_question(action, snapshot)
    if verb == "presented":
        return _present(action, snapshot, row, at)
    if verb in {"answer", "skip"}:
        return _answer(action, snapshot, row, at, skip=verb == "skip")
    if verb == "expire":
        if _ctx(snapshot).get("origin") not in {"worker", "main"}:
            raise ValueError("invalid clarification maintenance context")
        if row["status"] not in OPEN or instant(at) < instant(row["expires_at"]):
            return _result()
        updated = dict(row, status="expired", closed_at=instant(at).isoformat())
        return _result("ready", _write(action, snapshot, updated))
    raise ValueError("unknown clarification action")
