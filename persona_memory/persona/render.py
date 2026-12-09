"""Build the public profile and the service-only field coverage from one read epoch."""
import json
import re
from copy import deepcopy
from datetime import date, datetime, timedelta
from hashlib import sha256

from .common import instant


def effective_at(row, at):
    local = datetime.fromisoformat(at.replace("Z", "+00:00")) if isinstance(at, str) else at
    first = row.get("first_user_evidence_at")
    if first:
        source_at = datetime.fromisoformat(first.replace("Z", "+00:00"))
        if instant(at) < instant(source_at):
            return False
        local = local.astimezone(source_at.tzinfo)
    for field in ("valid_from", "valid_to"):
        bound = row.get(field)
        if not bound:
            continue
        if len(bound) == 10:
            before = local.date() < date.fromisoformat(bound) + timedelta(days=int(field == "valid_to"))
        else:
            before = instant(at) < instant(bound)
        if (field == "valid_to") != before:
            return False
    return True


def _active(row, snapshot, at):
    return (not row.get("user_record") and row.get("role_id", snapshot["role_id"]) == snapshot["role_id"]
            and row.get("status", "current") == "current"
            and row.get("storage", "active") == "active" and effective_at(row, at))


def entry_key(entry):
    if entry.get("entry_id"):
        return entry["entry_id"]
    identity = [entry.get("scope"), entry.get("text"), sorted(entry.get("source_refs", [])),
                sorted(entry.get("memory_ids", [])), sorted(entry.get("topics", []))]
    return "legacy-" + sha256(json.dumps(identity, ensure_ascii=False).encode()).hexdigest()[:24]


def entry_live(entry, snapshot, at, excluded=()):
    current = snapshot.get("profiles", {}).get("current", {})
    if (entry.get("scope") not in {"every_turn", "habit", "topic"}
            or entry_key(entry) in current.get("revoked_entry_ids", ())
            or not _active(entry, snapshot, at)):
        return False
    refs = entry.get("source_refs", [])
    if not refs or set(refs).intersection(set(excluded) | set(current.get("revoked_refs", ()))):
        return False
    turns = set()
    for ref in refs:
        row = snapshot.get("evidence", {}).get(ref, {})
        if (row.get("role_id") != snapshot["role_id"] or row.get("speaker") != "user"
                or row.get("origin") != "main" or row.get("completed") is False
                or row.get("status", "current") != "current" or not row.get("text")
                or (row.get("at") and instant(row["at"]) > instant(at))
                or row.get("ref", ref) != ref):
            return False
        turn = row.get("turn_id", row.get("turn"))
        if not row.get("session_id") or turn is None:
            return False
        turns.add((row["session_id"], str(turn)))
    if entry["scope"] == "habit" and len(turns) < 2:
        return False
    memories = snapshot.get("memories", {})
    for key in entry.get("memory_ids", []):
        row = memories.get(key)
        if not row or not _active(row, snapshot, at) or row.get("graylist", {}).get("state", "green") != "green":
            return False
        if row.get("assertion_revision", 0) > entry.get("memory_revisions", {}).get(key, 0):
            return False
        if entry["scope"] in {"every_turn", "topic"} and (
            row.get("kind") != "agreement" or row.get("agreement_mode") != "standing"
        ):
            return False
    return True


def _topic_keys(entries, snapshot, at):
    table = snapshot.get("topic_table", {})
    available = set()
    global_rules = {key for entry in entries if entry["scope"] == "every_turn"
                    for key in entry.get("memory_ids", [])}
    blocked = set(snapshot.get("profiles", {}).get("current", {}).get("revoked_refs", []))
    for key, row in snapshot.get("memories", {}).items():
        if (key not in global_rules and _active(row, snapshot, at)
                and row.get("kind") == "agreement" and row.get("agreement_mode") == "standing"
                and row.get("scope") not in {"global", "every_turn"}):
            refs = set(row.get("source_refs", [])) | set(row.get("evidence_refs", []))
            source = row.get("source") or {}
            refs.update(a["evidence"] for a in row.get("attributes", []) if a.get("evidence"))
            if source.get("ref"):
                refs.add(source["ref"])
            if source.get("session_id") and source.get("user_event_seq") is not None:
                refs.add(f"{source['session_id']}/{source['user_event_seq']}")
            if blocked.intersection(refs):
                continue
            registered = [snapshot.get("evidence", {}).get(ref, {}) for ref in refs]
            if any(e.get("status", "current") != "current" or e.get("role_id", snapshot["role_id"])
                   != snapshot["role_id"] or e.get("origin", "main") != "main" or
                   e.get("speaker", "user") != "user" for e in registered):
                continue
            available.update(row.get("applicable_topics", row.get("topics", [])))
    for entry in entries:
        if entry["scope"] == "topic":
            available.update(entry.get("topics", []))
    return list(dict.fromkeys(t["key"] for t in table.get("topics", []) if t["key"] in available))


def _covered_fields(entry, row, line):
    # A paraphrased rule can cover its action and still leave the rest of
    # the source document available for an exact query about a date or place.
    fields = []
    if line == row.get("body", "").strip():
        fields.append("body")
    if entry["scope"] == "every_turn":
        fields.append("action")
    if row.get("event_date") and str(row["event_date"]) in line:
        fields.append("event_date")
    groups = {}
    for attr in row.get("attributes", []):
        if attr.get("evidence") and attr.get("key") and attr.get("value") is not None:
            groups.setdefault(attr["key"], []).append(attr)
    for key, attrs in groups.items():
        matches = []
        for attr in attrs:
            value = str(attr["value"])
            negative = any(prefix + value in line for prefix in ("不", "无", "没有", "不是"))
            matches.append(bool(value) and value in line and (
                (attr.get("polarity") == "denied" and negative)
                or (attr.get("polarity") == "affirmed" and not negative)
            ))
        if all(matches):
            fields.append(key)
    return fields


def _fit_character(text, fits, identity=""):
    """Keep complete, sourced identity and speech cues within the remaining profile budget."""
    sentences = list(dict.fromkeys(s.strip() for s in re.split(r"\n+|(?<=[。！？!?])", text) if s.strip()))
    priorities = (r"姓名|名字|名叫|我叫|叫我|名为|自称|身份|我是|你是|职业|担任",
                  r"说话|口吻|语气|口头禅|语调|措辞|讲话|称呼|性格",
                  r"在意|喜欢|重视|陪伴|关系|习惯")
    selected = []
    def add(index):
        if index in selected:
            return False
        trial = sorted([*selected, index])
        if not fits("\n".join(sentences[i] for i in trial)):
            return False
        selected.append(index)
        return True
    if identity:
        index = next((i for i, sentence in enumerate(sentences) if identity in sentence), None)
        if index is None:
            sentences.insert(0, identity)
            add(0)
        elif not add(index):
            sentences[index] = identity
            add(index)
    for pattern in priorities:
        for index, sentence in enumerate(sentences):
            if re.search(pattern, sentence) and add(index):
                break
    for index in range(len(sentences)):
        add(index)
    if selected:
        return "\n".join(sentences[i] for i in sorted(selected))
    # A single long sentence can occupy the entire manuscript.
    lo, hi = 0, len(text)
    while lo < hi:
        mid = (lo + hi + 1) // 2
        if fits(text[:mid] + "…"):
            lo = mid
        else:
            hi = mid - 1
    return text[:lo] + "…" if lo else ""


def _project(snapshot, at):
    instant(at)
    current = snapshot.get("profiles", {}).get("current", {})
    if current.get("role_id", snapshot["role_id"]) != snapshot["role_id"]:
        raise ValueError("profile belongs to another role")
    if current.get("status", "current") not in {"current", "active", "published"}:
        current = {}
    entries = [entry for entry in current.get("entries", []) if entry_live(entry, snapshot, at)]
    # Default bound counts UTF-8 bytes. A host tokenizer can count the actual model input.
    counter = snapshot.get("token_counter", lambda s: len(s.encode("utf-8")))
    budget = snapshot.get("profile_budget", 400)
    if type(budget) is not int or budget < 0:
        raise ValueError("profile_budget must be a nonnegative integer")
    lines, topics, coverage = [], [], {}

    def fits(strings, keys):
        parts = ["\n".join(strings)] if strings else []
        if keys:
            parts.append(json.dumps(keys, ensure_ascii=False, separators=(",", ":")))
        return counter("\n".join(parts)) <= budget

    initial = current.get("initial_text", "").strip()
    initial_ref = current.get("initial_ref")
    if not initial_ref or initial_ref in current.get("revoked_refs", []):
        initial = ""
    identity = current.get("identity_quote", "")
    for clause in current.get("suppressed_initial_clauses", {}).get(initial_ref, []):
        if identity and (identity in clause or clause in identity):
            initial = initial.replace(clause, "").replace(identity, "")
            identity = ""
        else:
            initial = initial.replace(clause, "")
    initial = initial.strip()
    # Reserve an intact, visible declaration before the topic index and general rules.
    reserved = [identity] if identity and identity in initial and fits([identity], []) else []
    for key in _topic_keys(entries, snapshot, at):
        if fits([*reserved, *lines], [*topics, key]):
            topics.append(key)

    def include(entry, prefix=()):
        line = entry["text"].strip()
        if not line:
            return
        if line not in lines:
            if not fits([*prefix, *lines, line], topics):
                return
            lines.append(line)
        for key in entry.get("memory_ids", []):
            row = snapshot["memories"][key]
            fields = _covered_fields(entry, row, line)
            if not fields:
                continue
            covered = coverage.setdefault(key, {"memory_id": key, "revision": row["revision"], "fields": []})
            for field in fields:
                if field not in covered["fields"]:
                    covered["fields"].append(field)

    ordered = sorted(entries, key=lambda e: -len(set(e.get("source_refs", []))))
    for entry in ordered:
        if entry["scope"] == "every_turn":
            include(entry, reserved)
    preview = initial
    if initial and not fits([initial, *lines], topics):
        preview = _fit_character(initial, lambda text: fits([text, *lines], topics), identity if reserved else "")
    if preview and preview not in lines:
        lines.insert(0, preview)
    for entry in ordered:
        if entry["scope"] == "habit":
            include(entry)
    return ({"text": "\n".join(lines), "rule_topics": topics, "covered": list(coverage.values())},
            preview, preview != initial, entries)


def render_profile(snapshot, at, *, with_identity=False):
    public, preview, _, _ = _project(snapshot, at)
    if with_identity:
        public["roleplay_active"] = bool(preview and preview != "…")
        public["character_text"] = preview
    return public


def stage_profile(plan, snapshot, current, at):
    """Publish the new head and its immutable history within the caller's transaction."""
    profiles = snapshot.get("profiles", {})
    previous = profiles.get("current", {})
    head = deepcopy(current)
    for key in ("revoked_refs", "revoked_entry_ids"):
        head[key] = list(dict.fromkeys([*previous.get(key, []), *head.get(key, [])]))
    versions = [int(key[1:]) for key in [*profiles, previous.get("version", "")]
                if isinstance(key, str) and re.fullmatch(r"p[0-9]+", key)]
    version = f"p{max(versions, default=0) + 1:04d}"
    head.update(version=version, profile_version=version, status="current",
                cache_epoch=snapshot["epoch"] + 1, history_separately_exported=True)
    rendered, preview, truncated, live = _project({**snapshot, "profiles": {**profiles, "current": head}}, at)
    head.update(rendered, initial_preview=preview, initial_truncated=truncated,
                agreements=[e for e in live if e["scope"] == "every_turn"],
                habits=[e for e in live if e["scope"] == "habit"])
    plan.put("profiles", version, {**head, "status": "historical"})
    return plan.put("profiles", "current", head)


def refresh_profile(plan, snapshot, new_memories, at, *, exclude_refs=(), exclude_entry_ids=()):
    current = deepcopy(snapshot.get("profiles", {}).get("current", {}))
    excluded = set(exclude_refs)
    ids = set(exclude_entry_ids)
    current["revoked_refs"] = sorted(set(current.get("revoked_refs", [])) | excluded)
    current["revoked_entry_ids"] = sorted(set(current.get("revoked_entry_ids", [])) | ids)
    current["entries"] = [
        e for e in current.get("entries", [])
        if entry_key(e) not in ids and not excluded.intersection(e.get("source_refs", ()))
        and all(new_memories.get(key, {}).get("status", "current") == "current"
                for key in e.get("memory_ids", []))
    ]
    # User-authored manuscripts are immutable. A withdrawn form of address
    # may also occur verbatim in its published excerpt, independent of entries.
    old_memories = snapshot.get("memories", {})
    ref = current.get("initial_ref")
    if ref:
        old_names = set()
        for key, new in new_memories.items():
            old = old_memories.get(key, {})
            if old.get("status") != "current" or (
                new.get("status") == "current" and old.get("body") == new.get("body")
                and old.get("attributes") == new.get("attributes")
            ):
                continue
            old_names.update(a["value"] for a in old.get("attributes", [])
                             if a.get("key") in {"nickname", "address_as", "preferred_name", "称呼", "昵称"}
                             and isinstance(a.get("value"), str) and a["value"])
        if old_names:
            blocked = current.setdefault("suppressed_initial_clauses", {}).setdefault(ref, [])
            for clause in re.findall(r"[^。！？；;\n]+[。！？；;\n]?", current.get("initial_text", "")):
                if (any(name in clause for name in old_names)
                        and re.search(r"昵称|称呼|叫我|叫用户|喊我|喊用户", clause) and clause not in blocked):
                    blocked.append(clause)
    return stage_profile(plan, {**snapshot, "memories": new_memories}, current, at)
