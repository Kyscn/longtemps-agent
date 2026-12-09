"""Decisions on service-owned bindings and host-registered events, with no private reads."""

import hashlib
import json
from datetime import datetime
from uuid import uuid4

from .intent import command, is_indirect


_RUNTIME = uuid4().hex
_IDS = ("role_id", "session_id", "turn_id", "origin")
_RECALL = ("recall_once", "recall_continuous")


def _text(value):
    return isinstance(value, str) and bool(value.strip())


def _time(value):
    if isinstance(value, str):
        value = datetime.fromisoformat(value.replace("Z", "+00:00"))
    if not isinstance(value, datetime) or value.utcoffset() is None:
        raise ValueError("time must include a UTC offset")
    return value


def _same_instance(binding, event):
    return binding.get("runtime_id") == _RUNTIME and binding.get("instance_id") == event.get("instance_id")


def _clear(binding):
    binding.update(state="egg" if binding["origin"] == "egg" else "normal",
                   recall_mode=None, target_event_id=None, remaining_turns=0,
                   paused=False, grant_id=None)
    return binding


def _route(binding, origin, session_id):
    binding.update(origin=origin, session_id=session_id, turn_id=None, user_event_ref=None,
                   turn_seq=binding["cursors"].get(session_id, {}).get("seq", 0))
    return _clear(binding)


def _grant(binding, mode, target):
    binding.update(recall_mode=mode, target_event_id=target, grant_id=uuid4().hex,
                   remaining_turns=2 if mode == "recall_continuous" else 0, paused=False)
    if binding["origin"] == "main":
        binding["state"] = mode
    return binding


def _stamp(event):
    # Persist a digest for retransmission checks. Raw user text and targets stay out of the cursor.
    keys = (*_IDS, "turn_seq", "user_event_ref", "user_text", "speaker", "target_event_id",
            "relation", "egg_session_id")
    data = json.dumps([event.get(k) for k in keys], ensure_ascii=False, separators=(",", ":"))
    return hashlib.sha256(data.encode("utf-8")).hexdigest()


def _valid_event(event):
    if (not isinstance(event, dict)
            or not all(_text(event.get(k)) for k in (*_IDS, "user_event_ref", "user_text"))
            or event["origin"] not in ("main", "egg") or event.get("speaker") != "user"
            or type(event.get("turn_seq")) is not int or event["turn_seq"] < 0):
        raise ValueError("invalid user event")


def transition(binding, user_event, at):
    """Advance once per authenticated user turn; binding is the latest stored state."""
    now = _time(at)
    e = user_event
    _valid_event(e)
    session = e["session_id"]
    if binding is None:
        if e["origin"] != "main":
            raise ValueError("egg requires a registered parent session")
        binding = _clear(dict(role_id=e["role_id"], origin="main", session_id=session,
                              main_session_id=session, egg_session_id=None))
    if binding.get("role_id") != e["role_id"] or binding.get("state") == "worker":
        raise ValueError("wrong binding")
    # A copied binding can be persisted across service restarts. Only the egg route survives.
    live = _same_instance(binding, e)
    b = dict(binding)
    if not live:
        _clear(b)
    cursor = b.get("cursors", {}).get(session)
    seq, stamp = e["turn_seq"], _stamp(e)
    if cursor and seq == cursor["seq"] and stamp == cursor["stamp"]:
        # Only the last transition may be replayed, including commands which switched routes.
        if b.get("last_input_session") != session:
            raise ValueError("stale user event")
        return b
    action = command(e["user_text"])
    parent_exit = (b["state"] == "egg" and e["origin"] == "main"
                   and session == b["main_session_id"] and action == "exit")
    if not parent_exit and (session != b["session_id"] or e["origin"] != b["origin"]):
        raise ValueError("wrong session route")
    if cursor and (seq <= cursor["seq"] or e["turn_id"] == cursor["turn_id"]
                   or e["user_event_ref"] == cursor["ref"]):
        raise ValueError("stale or conflicting user event")
    if live and now < _time(b["issued_at"]):
        raise ValueError("stale clock")
    cursors = dict(b.get("cursors", {}))
    cursors[session] = dict(seq=seq, stamp=stamp, turn_id=e["turn_id"], ref=e["user_event_ref"])
    b.update(turn_id=e["turn_id"], user_event_ref=e["user_event_ref"], turn_seq=seq,
             issued_at=now.isoformat(), runtime_id=_RUNTIME, instance_id=e.get("instance_id"),
             cursors=cursors, last_input_session=session)
    if action == "exit":
        if parent_exit or (e["origin"] == "egg" and "回忆" not in e["user_text"]):
            return _route(b, "main", b["main_session_id"])
        return _clear(b)
    if action == "switch":
        return _clear(b)
    if action == "enter_egg" and e["origin"] == "main":
        egg = e.get("egg_session_id") or b.get("egg_session_id") or "egg-" + uuid4().hex
        if not _text(egg) or egg == session:
            raise ValueError("egg needs a separate session")
        b["egg_session_id"] = egg
        return _route(b, "egg", egg)

    target = e.get("target_event_id")
    relation = e.get("relation")
    explicit = action in _RECALL and _text(target) and relation in (None, "same", "unrelated")
    if b.get("recall_mode") == "recall_continuous":
        # Unobserved turns, including reconnect gaps, never extend a continuous permission.
        if (not cursor or seq != cursor["seq"] + 1 or b["remaining_turns"] <= 0
                or relation == "unrelated" or (_text(target) and target != b["target_event_id"])):
            return _clear(b)
        b["remaining_turns"] -= 1
        b["paused"] = (relation != "same" or target != b["target_event_id"]
                       or is_indirect(e["user_text"]))
        if b["origin"] == "main":
            # The host uses state to decide whether to start a private job on this turn.
            b["state"] = "normal" if b["paused"] else "recall_continuous"
        if action == "recall_once" and not b["paused"]:
            b["recall_mode"] = "recall_once"
            b["remaining_turns"] = 0
            if b["origin"] == "main":
                b["state"] = "recall_once"
        return b
    _clear(b)
    if explicit:
        return _grant(b, action, target)
    return b


def worker_binding(job, at):
    """Register only from the trusted administrative, single-target deduplication path."""
    now = _time(at)
    if (not isinstance(job, dict) or job.get("origin") != "worker"
            or not all(_text(job.get(k)) for k in (*_IDS, "job_id", "target_event_id"))
            or _time(job.get("expires_at")) <= now):
        raise ValueError("invalid worker grant")
    fields = (*_IDS, "job_id", "target_event_id")
    return {**{k: job[k] for k in fields}, "state": "worker", "grant_id": uuid4().hex,
            "issued_at": now.isoformat(), "expires_at": _time(job["expires_at"]).isoformat(),
            "runtime_id": _RUNTIME, "instance_id": job.get("instance_id")}


def authorize(binding, request, at):
    """Return a uniform denial; no database lookup is needed to check or deny access."""
    denied = {"allowed": False, "scope": None, "reason": "denied"}
    if not isinstance(binding, dict) or not isinstance(request, dict):
        return denied
    b, r = binding, request
    if (b.get("status") in ("revoked", "expired", "retired") or not _same_instance(b, r)
            or not all(_text(r.get(k)) and r[k] == b.get(k) for k in _IDS)):
        return denied
    try:
        now = _time(at)
        if now < _time(b.get("issued_at")) or (b.get("expires_at") and now >= _time(b["expires_at"])):
            return denied
    except (TypeError, ValueError, OverflowError):
        return denied
    scope, purpose = r.get("scope"), r.get("purpose")
    if "grant_id" in r and r["grant_id"] != b.get("grant_id"):
        return denied
    if b.get("state") == "worker":
        allowed = (b["origin"] == "worker" and scope == "worker_dedup" and purpose == "worker_dedup"
                   and r.get("job_id") == b["job_id"] and r.get("target_event_id") == b["target_event_id"])
    elif not _text(r.get("user_event_ref")) or r["user_event_ref"] != b.get("user_event_ref"):
        return denied
    elif scope == "archive_scoped":
        allowed = (purpose == "deep_reply" and b.get("recall_mode") in _RECALL and not b["paused"]
                   and _text(b["grant_id"]) and r.get("target_event_id") == b["target_event_id"])
    elif scope == "egg":
        allowed = purpose == "egg_reply" and b["origin"] == "egg" and b["state"] == "egg"
    else:
        allowed = scope == "active" and purpose == "main_query" and b["origin"] == "main"
    return {"allowed": True, "scope": scope, "reason": "authorized"} if allowed else denied
