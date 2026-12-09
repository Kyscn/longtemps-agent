"""Plan user-management operations on a role-scoped, authorized snapshot."""
from copy import deepcopy
from hashlib import sha256
import re
import unicodedata

from .common import Plan, VersionConflict, instant
from .render import effective_at, entry_key, entry_live, refresh_profile


_INTENT = {
    "pin": r"置顶|记牢|牢牢记|务必记住|一定[要得]?记住",
    "unpin": r"(取消|解除|去掉|不用|不要|别再?|不用再|不必再).{0,6}(置顶|记牢)",
    "restore": r"恢复|还原|从存封.{0,8}(取回|移回|拿回)",
    "revoke": r"撤回|撤销|作废|忘掉|忘了.{0,8}(约定|称呼)|(?:不要再?|不再|不用再?|停止|别再?)(?:再|继续)?(?:叫|喊|用|使用|称|遵守|执行|按|先|提|记住)|取消.{0,8}(约定|规则|称呼|昵称)",
    "correct": r"更正|纠正|正确的是|改成|改为|应该是|其实是|记错|说错|不是.+是",
}
_TRIVIAL = {"嗯", "恩", "对", "对的", "是", "是的", "没错", "好的", "好", "是这样", "没问题", "确认", "那个", "前者", "后者"}
_NICKNAME = {"nickname", "address_as", "preferred_name", "称呼", "昵称"}
_CONTENT_FIELDS = {"body", "agreement_mode", "rule_action", "applicable_topics", "valid_from", "valid_to", "event_date",
                   "canonical_text","event_time","entry_role","plan_state","tags"}
_CORRECTION_FIELDS = _CONTENT_FIELDS | {"owner_role", "owner_name", "kind", "kind_status", "kind_candidates", "topics", "attributes",
                                       "entities", "importance", "trait_matches"}
_KINDS = {"fact", "event", "agreement", "preference"}


def _norm(text):
    return "".join(c for c in unicodedata.normalize("NFKC", str(text)).casefold() if c.isalnum())


def _user_event(action, snapshot, ctx, at):
    ref = action.get("user_event_ref")
    if not isinstance(ref, str) or not ref:
        raise ValueError("user_event_ref is required")
    event = snapshot.get("evidence", {}).get(ref)
    worker = ctx.get("origin") == "worker" and bool(snapshot.get("action_interpretation"))
    if (not isinstance(event, dict) or event.get("ref", ref) != ref
            or ctx.get("role_id") != snapshot["role_id"] or not (worker or ctx.get("origin") == "main")
            or event.get("origin") != "main" or event.get("speaker") != "user"
            or event.get("role_id") != snapshot["role_id"] or event.get("status", "current") != "current"
            or event.get("writable") is False or event.get("completed") is False
            or event.get("source_type") in {"hypothetical", "reported", "assistant_recall", "assistant", "tool", "quote"}
            or any(event.get(k) for k in ("derived_from", "quoted_ref", "recalled_from", "replayed_from"))
            or not event.get("session_id") or not event.get("turn_id")
            or (not worker and any(ctx.get(k) != event.get(k) for k in ("session_id", "turn_id")))
            or ("user_id" in event and event["user_id"] != ctx.get("user_id"))):
        raise ValueError("a bound, writable main-user event is required")
    if not isinstance(event.get("text"), str) or not event["text"].strip() or instant(event["at"]) > instant(at):
        raise ValueError("invalid user evidence")
    return event


def _interpretation(action, snapshot, event):
    # This assertion is attached by the service after T03 validation, never read from action.
    proof = snapshot.get("action_interpretation")
    if not proof:
        return None
    if (proof.get("action") != action["action"] or proof.get("user_event_ref") != action["user_event_ref"]
            or not proof.get("target_id") or not proof.get("quote")
            or proof["quote"] not in event["text"] or type(proof.get("expected_revision")) is not int):
        raise ValueError("action interpretation does not bind this operation")
    return proof


def _intent(kind, text, proof):
    if _norm(text) in _TRIVIAL:
        return False
    if (text.rstrip().endswith(("?", "？")) or re.search(r"假如|假设|如果|转述|复述|引用|[他她]说|别人的话", text)
            or re.search(r"(不要|别|没有|不必|不用|不想|请勿|并未)(?:再|求你|要求|让你)?(?:停止|停用|撤回|撤销|恢复|更正|取消|忘掉|确认)", text)):
        return False
    if proof:
        return True
    if kind == "pin" and re.search(_INTENT["unpin"], text):
        return False
    if kind == "revoke" and re.search(_INTENT["unpin"], text):
        return False
    if kind == "confirm":
        if any(re.search(pattern, text) for pattern in _INTENT.values()):
            return False
        return not re.search(r"不知道|不确定|不记得|记不清|其实没|说错|好像|可能|也许|只是提到|比如|听说|据说|写着|我想问|我想确认|是否|[?？]", text)
    return bool(re.search(_INTENT[kind], text))


def _eligible(row, role, at):
    return (row.get("role_id", role) == role and row.get("status") == "current"
            and effective_at(row, at))


def _anchors(row, text):
    words = _norm(text)
    body = _norm(row.get("body", ""))
    if body and body in words:
        return 3
    if row.get("entry_role")=="plan":
        from persona_memory.consolidation.atomic import plan_mentions
        if plan_mentions(text,{**row,"tags":[]}):
            return 2
    attrs = row.get("attributes") or []
    names = list(row.get("entities") or []) + [a["value"] for a in attrs if a.get("value")]
    if any(_norm(v) and _norm(v) in words for v in names):
        return 2
    if any(a.get("key") in _NICKNAME for a in attrs) and re.search(
        r"(?:叫我|使用|用)(?:那个|这个|原来的|之前的|以前的|旧的?)?(?:昵称|称呼)", text
    ):
        return 1
    return 0


def _hint_ok(hint, key, row):
    if not hint:
        return True
    if isinstance(hint, str):
        if hint == key or _anchors(row, hint):
            return True
        fields = [row.get("body", ""), *row.get("topics", []), *(a.get("key", "") for a in row.get("attributes", []))]
        if hint in _NICKNAME:
            return any(a.get("key") in _NICKNAME for a in row.get("attributes", []))
        return any(hint in str(v) for v in fields)
    if not isinstance(hint, dict):
        raise ValueError("invalid target hint")
    if hint.get("memory_id", key) != key:
        return False
    parts = {k: hint[k] for k in ("subject", "key", "value") if k in hint}
    return not parts or any(all(a.get(k) == v for k, v in parts.items()) for a in row.get("attributes", []))


def _same_claim(row, text):
    # Require either the complete assertion or every evidenced attribute value.
    # More complex paraphrases are supplied by the validated worker interpretation.
    def normal(v):
        return re.sub(r"真的|确实|的确|就是|我确认|我记得|没错|没记错", "", _norm(v)).replace("用户", "我")

    words = normal(text)
    body = normal(row.get("body", ""))
    # Pure repetition can also confirm a negative statement. Any other phrasing
    # with negation needs an interpreted relation to the old assertion.
    if body and body == words:
        return True
    if re.search(r"未|没|不|并非|无", words):
        return False
    explicit = re.search(r"确认|没记错|记得|没错|的确|确实|真的|就是|仍然|还是|我(?:一直|本人|上次|当时)", text)
    if body and body in words:
        return bool(explicit)
    attrs = row.get("attributes") or []
    if not attrs or any(a.get("polarity") != "affirmed" or not a.get("evidence") for a in attrs):
        return False
    return bool(explicit and all(normal(a.get("value", "")) and normal(a["value"]) in words for a in attrs))


def _row_targets(snapshot, at, kind):
    role = snapshot["role_id"]
    rows = {k: row for k, row in snapshot.get("memories", {}).items() if _eligible(row, role, at)}
    entries = {}
    if kind == "revoke":
        profile = snapshot.get("profiles", {}).get("current", {})
        for entry in profile.get("entries", []):
            key = entry_key(entry)
            if key and not entry.get("memory_ids") and key not in rows and entry_live(entry, snapshot, at):
                entries[key] = {
                    "body": entry["text"], "topics": entry.get("topics", []),
                    "revision": profile["revision"], "entry": entry,
                }
    return rows, entries


def _target(action, text, rows, proof, resolved_target):
    requested = action.get("target_id")
    bound = resolved_target or (proof or {}).get("target_id")
    if bound:
        if requested and requested != bound or proof and proof["target_id"] != bound:
            raise ValueError("conflicting target bindings")
        return (bound if bound in rows else None), []
    ranked = {k: _anchors(r, text) for k, r in rows.items()}
    formal = {k: rank for k, rank in ranked.items() if not rows[k].get("user_record")}
    if any(formal.values()) or formal and not any(ranked.values()):
        ranked = formal
    best = max(ranked.values(), default=0)
    strongest = [k for k, rank in ranked.items() if rank == best]
    families={rows[k].get("group_id") for k in strongest}
    if best and len(families)==1 and None not in families and next(iter(families)) in rows:
        strongest=[next(iter(families))]
    # Frontend hints may suggest a target. They cannot resolve multiple equally supported targets.
    if best and len(strongest) == 1:
        key = strongest[0]
        if (not requested or requested == key) and _hint_ok(action.get("target_hint"), key, rows[key]):
            return key, []
        return None, []
    if not best:
        # Concrete references that contradict the known object must not mutate it.
        # Underspecified pronouns and actions can instead receive a neutral question.
        if not re.search(r"那个|这件|那件|之前那|这条|那条|前面|刚才|它|那次|这次", text):
            return None, []
    return None, strongest


def _already_seen(row, kind, ref, event, snapshot):
    turn = (event["session_id"], event["turn_id"])
    for action in row.get("action_history", []):
        if action["action"] == kind and (action["user_event_ref"] == ref
                or (action.get("session_id"), action.get("turn_id")) == turn):
            return True
    if kind != "confirm":
        return False
    refs = {*row.get("evidence_refs", []), *row.get("source_refs", [])}
    source = row.get("source") or {}
    if source.get("user_event_seq") is not None:
        refs.add(f"{source.get('session_id')}/{source['user_event_seq']}")
    refs.update((source.get("ref"), source.get("user_event_ref"), row.get("last_confirmation_ref")))
    refs.update(a.get("evidence") for a in row.get("attributes", []))
    for prior_ref in refs:
        prior = snapshot.get("evidence", {}).get(prior_ref, {})
        if ref == prior_ref or (prior.get("session_id"), prior.get("turn_id")) == turn:
            return True
    return False


def _attribute_claims(attrs):
    return {(a["subject"], a["key"], a["value"], a["polarity"]) for a in attrs}


def _correct(row, fields, event, ref, proof, refs):
    from persona_memory.provenance import source_location
    if not isinstance(fields, dict) or not fields or not set(fields) <= _CORRECTION_FIELDS:
        raise ValueError("invalid correction fields")
    if proof:
        if fields != proof.get("fields"):
            raise ValueError("correction differs from the validated proposal")
    elif set(fields) != {"body"} or not isinstance(fields["body"], str) or fields["body"] not in event["text"]:
        raise ValueError("structured corrections require validated fields")
    if fields.get("kind", row["kind"]) not in _KINDS or fields.get("agreement_mode") not in {None, "ordinary", "standing"}:
        raise ValueError("invalid correction classification")
    if "body" in fields and (not isinstance(fields["body"], str) or not fields["body"].strip()):
        raise ValueError("empty corrected body")
    if "attributes" in fields and any(a.get("evidence") not in refs for a in fields["attributes"]):
        raise ValueError("corrected attributes require the new evidence")
    changed = {k for k, v in fields.items() if v != row.get(k)}
    if not changed:
        return False
    assertion_changed = bool(changed & _CONTENT_FIELDS)
    if "attributes" in changed:
        assertion_changed |= _attribute_claims(fields["attributes"]) != _attribute_claims(row.get("attributes", []))
    if assertion_changed:
        if "body" not in fields:
            raise ValueError("a changed assertion requires its current body")
        # Omitted optional fields and denormalized search/rule fields belong to the previous assertion.
        for name in ("rule_action", "applicable_topics", "scope", "kind_candidates", "valid_from",
                     "valid_to", "event_date", "aliases", "entity_aliases", "covered_fields",
                     "summary", "summary_version", "summary_token_count", "tokenizer_version",
                     "entry_role","plan_state","canonical_text","event_time","tags"):
            row.pop(name, None)
        row.pop("source_contexts", None)
        row.update(attributes=[], topics=[], entities=[], source_refs=list(refs), evidence_refs=list(refs),
                   agreement_mode="ordinary" if fields.get("kind", row["kind"]) == "agreement" else None,
                   assertion_revision=row["revision"] + 1,
                   first_user_evidence_at=event["at"], last_reconfirmed_at=None, last_confirmation_ref=None,
                   confirmations_after_creation=0,
                   source={**source_location(event), "turn_id": event["turn_id"], "ref": ref})
    elif fields.get("kind_status") == "resolved" and "kind_candidates" not in fields:
        row.pop("kind_candidates", None)
    row.update(deepcopy(fields))
    if row.get("kind") != "agreement" or row.get("agreement_mode") != "standing":
        for name in ("rule_action", "applicable_topics", "scope"):
            row.pop(name, None)
        if row["kind"] != "agreement":
            row["agreement_mode"] = None
    return True


def _edit(row, action, event, ref, proof, at, refs):
    kind = action["action"]
    if kind == "pin":
        if row.get("pinned") and row.get("storage") == "active":
            return False
        row.update(pinned=True, storage="active")
    elif kind == "unpin":
        if not row.get("pinned"):
            return False
        row["pinned"] = False
    elif kind == "restore":
        if row.get("storage") != "archived":
            return False
        row.update(storage="active", last_manual_restore_at=at)
    elif kind == "confirm":
        if not proof and not _same_claim(row, event["text"]):
            return False
        clock = row.get("last_reconfirmed_at") or row.get("first_user_evidence_at")
        if clock and instant(event["at"]) < instant(clock):
            return False
        row.update(storage="active", last_reconfirmed_at=event["at"], last_confirmation_ref=ref,
                   confirmations_after_creation=row.get("confirmations_after_creation", 0) + 1)
    elif kind == "revoke":
        row.update(status="revoked", pinned=False)
    elif kind == "correct":
        return _correct(row, action.get("fields"), event, ref, proof, refs)
    return True


def plan_memory_action(action, snapshot, at, *, resolved_target=None, source_ctx=None):
    """Return a single revision-guarded change set. The store owns commit and replay."""
    kind = action["action"]
    if kind not in _INTENT and kind != "confirm":
        raise ValueError("unknown memory action")
    plan = Plan(snapshot, action["op_id"])
    if action.get("expected_epoch", plan.epoch) != plan.epoch:
        raise VersionConflict("stale role epoch")
    event = _user_event(action, snapshot, source_ctx or snapshot.get("ctx", {}), at)
    proof = _interpretation(action, snapshot, event)
    noop = {"state": "noop", "changeset": None, "question": None}
    if not _intent(kind, event["text"], proof):
        return noop
    memories, entries = _row_targets(snapshot, at, kind)
    targets = {**memories, **entries}
    key, ambiguous = _target(action, event["text"], targets, proof, resolved_target)
    if key is None:
        # The clarification worker currently resolves memory IDs.
        ambiguous = [k for k in ambiguous if k in memories]
        if ambiguous:
            from .clarify import register
            return register(action, snapshot, at, ambiguous)
        return noop
    old = targets[key]
    for envelope in (action, proof or {}):
        if envelope.get("expected_revision") is not None and envelope["expected_revision"] != old["revision"]:
            raise VersionConflict("stale target revision")
    ref = action["user_event_ref"]
    refs = [ref]
    if kind == "revoke" and key in memories:
        from persona_memory.consolidation.intents import MUTE_REQUEST
        if MUTE_REQUEST.match(event["text"].strip()):
            from persona_memory.app.common import stable_id
            user = event.get("user_id", "local-user")
            for target in (key, ref):
                flag_id = stable_id("feedback", user, target)
                flag = snapshot.get("feedback", {}).get(flag_id, {})
                if not flag.get("mute"):
                    plan.put("feedback", flag_id, {**flag, "target": target, "user_id": user, "mute": True,
                                                   "mute_version": flag.get("mute_version", 0) + 1}, export=False)
            plan.conditions[("memories", key)] = {"collection": "memories", "key": key, "revision": old["revision"]}
            return {"state": "ready", "changeset": plan.finish(refs), "question": None}
    if kind == "correct" and proof:
        extra = proof.get("evidence_refs", [])
        if not isinstance(extra, list) or any(not isinstance(r, str) for r in extra):
            raise ValueError("invalid correction evidence references")
        for other in dict.fromkeys(extra):
            if other == ref:
                continue
            other_event = snapshot.get("evidence", {}).get(other, {})
            binding = {**(source_ctx or snapshot["ctx"]), "origin": "main",
                       "session_id": other_event.get("session_id"), "turn_id": other_event.get("turn_id")}
            _user_event({"user_event_ref": other}, snapshot, binding, at)
            refs.append(other)
    if key in entries:
        refresh_profile(plan, snapshot, snapshot.get("memories", {}), at, exclude_entry_ids=[key])
    else:
        row = deepcopy(old)
        if _already_seen(row, kind, ref, event, snapshot) or not _edit(row, action, event, ref, proof, at, refs):
            return noop
        if kind == "revoke" or kind == "confirm" and "graylist" in old:
            from persona_memory.consolidation import graylist as gray
            previous = old.get("graylist") or gray.initial(old, at, gray.known_sources(old, snapshot["evidence"]))
            row["graylist"] = gray.update(previous, kind, [gray.event_source(event, ref)], at)
        if kind == "correct" and old.get("scope") == "project" and row.get("source", {}).get("project_id"):
            row.update(scope="project", source_user=event.get("user_id", "local-user"))
        if kind in {"correct", "confirm"}:
            from persona_memory.provenance import add_source_locations
            add_source_locations(row, (snapshot["evidence"][r] for r in refs))
        row.setdefault("action_history", []).append({
            "action": kind, "op_id": plan.op_id, "user_event_ref": ref, "at": at,
            "session_id": event["session_id"], "turn_id": event["turn_id"],
        })
        if old.get("user_record") and kind in {"correct", "confirm", "pin"}:
            from persona_memory.app.common import stable_id
            formal = {k: v for k, v in row.items() if k not in {"user_record", "utter_part", "revision"}}
            mid = stable_id("m", snapshot["role_id"], key, ref)
            formal.update(memory_id=mid, source={**formal["source"], "user_id": event.get("user_id", "local-user"), "speaker": "user"})
            if formal["source"].get("project_id"):
                formal["scope"] = "project"
            plan.put("memories", mid, formal)
            if kind == "correct":
                plan.put("memories", key, {**old, "status": "superseded"})
            return {"state": "ready", "changeset": plan.finish(refs), "question": None}
        current = plan.put("memories", key, row)
        if old.get("storage") == "archived" and current["storage"] == "active":
            digest = sha256((plan.op_id + "\0" + key).encode()).hexdigest()[:24]
            plan.put("migrations", f"g-{digest}", {
                "at": at, "memory_id": key, "reason": kind, "from_storage": "archived",
                "to_storage": "active", "source_ref": ref, "old_relative_path": None, "new_relative_path": None,
            })
        if kind in {"revoke", "correct"}:
            retire_assertion = kind == "revoke" or current.get("assertion_revision") == current["revision"]
            retired = [entry_key(e) for e in snapshot.get("profiles", {}).get("current", {}).get("entries", [])
                       if retire_assertion and key in e.get("memory_ids", [])]
            refresh_profile(plan, snapshot, {**snapshot.get("memories", {}), key: current}, at,
                            exclude_entry_ids=retired)
    return {"state": "ready", "changeset": plan.finish(refs), "question": None}
