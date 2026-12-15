"""Public T03 API. Only a registered ModelJob may be passed to interpret."""
import json
import re

from .fields import _check_scope, _quotation_context, _text, validate_fields
from .grounding import _dated_clues, verify_memory
from .intents import validate_intent
from .jobs import check, encoded, prepare, stable_id, text_value
from .lexicon import DEFAULT
from .projection import (SchemaError, TargetAmbiguity, TemporalProjection, literal_body,
                         preference_replacement, reschedule_target)
from .sources import keys_for_lookup


class ProposalError(ValueError):
    """Validation detail with a separate, machine-readable retry disposition."""

    def __init__(self, path, detail, category="semantic_rejected"):
        self.category = category
        self.path = path
        self.detail = detail
        super().__init__(f"{path}: {detail}")


def shape(condition, detail):
    if not condition:
        raise SchemaError(detail)


def _unique_keys(pairs):
    value = {}
    for key, item in pairs:
        shape(key not in value, "duplicate JSON key")
        value[key] = item
    return value


def _output(reply, *, with_files=False):
    if isinstance(reply, str):
        shape(len(reply) <= 512_000, "model output exceeds size limit")
        fenced = re.fullmatch(r"\s*```(?:json)?\s*\n(.*?)\n```\s*", reply, re.DOTALL | re.IGNORECASE)
        try:
            reply = json.loads(fenced[1] if fenced else reply, object_pairs_hook=_unique_keys)
        except json.JSONDecodeError as exc:
            raise SchemaError("expected valid JSON") from exc
    shape(isinstance(reply, dict), "expected a JSON object")
    shape(len(encoded(reply)) <= 512_000, "model output exceeds size limit")
    allowed = {"job_id", "proposals", "observations"}
    if with_files:
        allowed.update(("document_changes","annotations"))
    shape(not (reply.keys() - allowed), "unexpected response keys")
    shape(isinstance(reply.get("proposals"), list) and len(reply["proposals"]) <= 128,
          "expected proposals array with at most 128 items")
    return reply


def _quotes(row, sources):
    refs, spans = row["evidence_refs"], row["quotes"]
    shape(isinstance(refs, list) and refs and all(text_value(r) for r in refs), "invalid evidence_refs")
    check(len(set(refs)) == len(refs), "duplicate evidence_refs")
    check(set(refs).issubset(sources), "reference outside writable user evidence")
    shape(isinstance(spans, list) and spans, "expected nonempty quotes array")
    by_ref = {}
    for span in spans:
        shape(isinstance(span, dict) and span.keys() == {"ref", "quote"}, "invalid quote shape")
        ref, quote = span["ref"], span["quote"]
        shape(text_value(ref) and text_value(quote),"invalid quote reference/text")
        check(ref in refs,"reference outside writable user evidence")
        check(quote in sources[ref]["text"], "quote is not a verbatim substring of the cited user turn")
        by_ref.setdefault(ref, set()).add(quote)
    check(set(by_ref) == set(refs), "every evidence_ref needs a quote")
    return {ref: sorted(by_ref[ref]) for ref in sorted(by_ref)}


_REQUIRED = {"action", "target_id", "expected_revision", "fields", "evidence_refs", "quotes", "reason"}
_EXTRACT = {"create", "merge", "correct", "mention", "confirm", "revoke", "pending"}


def _merge_details(fields, target):
    """Carry forward the previous version's attested facts when adding a detail."""
    check(fields["kind"] == target.get("kind"), "a merge cannot silently reclassify the target")
    updated_plan=(target.get("entry_role")==fields.get("entry_role")=="plan" and target.get("event_time")!=fields.get("event_time"))
    if target.get("event_date") and not updated_plan:
        check(fields["event_date"] in (None, target["event_date"]), "merge cannot replace an event date")
        fields["event_date"] = target["event_date"]
    merged = list(target["attributes"])
    old = {(a.get("subject"), a.get("key"), a.get("value")): a.get("polarity") for a in merged}
    for attr in fields["attributes"]:
        key = (attr["subject"], attr["key"], attr["value"])
        if key in old:
            check(attr["polarity"] == old[key], "changed polarity needs a correction")
        else:
            check(not (attr["key"] in {"venue_name", "event_date", "nickname"} and
                       any(k[:2] == key[:2] for k in old)), "changed single-valued attribute needs a correction")
            merged.append(attr)
    fields["attributes"] = merged
    for key in ("topics", "entities"):
        fields[key] = list(dict.fromkeys([*target.get(key, []), *fields[key]]))
    body = target.get("body", "")
    if not updated_plan and body and body not in fields["body"]:
        fields["body"] = body if fields["body"] in body else body.rstrip() + " " + fields["body"]


def _links(row,inputs,quotes,by_id,sources,lexicon,notes):
    from .atomic import CHANGE, clocks, plan_mentions, plan_clues
    from persona_memory.store.network import TYPES
    links=row.get("links",[])
    shape(isinstance(links,list) and len(links)<=8,"links must be an array of at most eight")
    check(not links or row["action"]=="create","only atomic creates can attach links")
    check(len({encoded(v) for v in links})==len(links),"links: duplicate relationship")
    targets=[]
    retained=[]
    for link in links:
        shape(isinstance(link,dict) and isinstance(link.get("edge_type"),str) and link["edge_type"] in TYPES,"links: invalid edge_type")
        kind=link["edge_type"]
        if set(link)=={"edge_type","target_proposal_index"}:
            check(type(link["target_proposal_index"]) is int and kind in {"SAME_EPISODE","CAUSES","RELATES_TO","ELABORATES"},"links: invalid sibling type or index")
            retained.append(link)
            continue
        shape(set(link)=={"edge_type","target_id","target_revision"} and isinstance(link["target_id"],str)
              and type(link["target_revision"]) is int,"links: expected target_id and integer target_revision")
        old=by_id.get(link["target_id"])
        check(old and old.get("storage","active")=="active" and type(link["target_revision"]) is int
              and old.get("status","current")=="current" and link["target_revision"]==old["revision"],"links: target missing or revision changed")
        if kind=="SUPERSEDES" and not _supports_change(row,inputs,quotes,by_id,old,sources,lexicon):
            notes.append({"field":"links.SUPERSEDES","reason":"target_or_change_unproven"})
            continue
        if kind in {"SUPERSEDES","ELABORATES"}:
            targets.append(old)
        retained.append(link)
    return retained,targets


def _supports_change(row,inputs,quotes,by_id,old,sources,lexicon):
    from .atomic import CHANGE, clocks, plan_mentions, plan_clues
    words=" ".join(q for spans in quotes.values() for q in spans)
    recent={r["memory_id"] for r in inputs.get("situation",{}).get("recent_session_cards",[])}
    previous=old.get("canonical_text") or old["body"]
    fields=row["fields"]
    anchors=set([*old.get("entities",()),*old.get("tags",[])])
    shared=plan_mentions(words,old) or any(a and a in words for a in anchors) or any(a["subject"] in words for a in old["attributes"])
    event_time=fields.get("event_time")
    timed=clocks(words) and old.get("event_time") and isinstance(event_time,str) and old["event_time"][:16]!=event_time[:16]
    state=old.get("plan_state") and fields.get("plan_state") and old["plan_state"]!=fields["plan_state"]
    plan_match=reschedule_target(old,by_id.values(),quotes,sources,inputs.get("candidate_overflow"))
    if plan_match is not None:
        return plan_match
    if old.get("kind")==fields.get("kind")=="preference":
        if (old.get("owner_role","user"),old.get("owner_name"))!=(fields.get("owner_role","user"),fields.get("owner_name")):
            return False
        if not inputs.get("candidate_overflow") and preference_replacement(old,fields,words,by_id.values(),lexicon):
            return True
        if old.get("attributes") and not any(a.get("value") and a["value"] in words for a in old["attributes"]) and not shared:
            return False
    if not (CHANGE.search(words) or (old["memory_id"] in recent and (shared and (timed or state or old.get("entry_role")!="plan")))):
        return False
    if old.get("entry_role")=="plan":
        other_mentions=any(m!=old and m.get("entry_role")=="plan" and plan_mentions(words,m)
                           for m in by_id.values())
        if other_mentions and not shared:return False
        active = [m for m in by_id.values() if m.get("entry_role")=="plan" and m.get("plan_state")=="active"]
        day = fields.get("event_date")
        same_day = [m for m in active if day and m.get("event_date")==day]
        unique = not inputs.get("candidate_overflow") and (active==[old] or same_day==[old])
        # A single object character is sufficient only on a matching day and
        # when it distinguishes this target from the other active plans.
        clues = set("".join(plan_clues(words)))
        target_chars = set("".join(plan_clues(previous)))
        common = {ch for ch in clues & target_chars if "\u3400" <= ch <= "\u9fff"}
        for other in same_day:
            if other != old:
                common.difference_update("".join(plan_clues(other.get("canonical_text") or other["body"])))
        weak_match = old in same_day and bool(common) and not inputs.get("candidate_overflow")
        # A proposed active revision which names a different action (e.g.
        # 散步 in place of 排练) may not take the sole old plan by default.
        revised = plan_clues(fields.get("canonical_text") or "")
        names_new_action = (fields.get("plan_state") == "active" and revised & plan_clues(words)
                            and not revised & plan_clues(previous))
        return bool(not plan_clues(words) or shared or
              (CHANGE.search(words) and not other_mentions and (weak_match or unique and not names_new_action)))
    return True


def _one(job, row, inputs, sources, by_id, lexicon, notes):
    shape(isinstance(row, dict) and _REQUIRED <= row.keys() <= _REQUIRED | {"association_links","links"},
          "expected fields " + ", ".join(sorted(_REQUIRED)))
    action = row["action"]
    shape(isinstance(row["fields"],dict),"fields must be an object")
    allowed = {"resolve"} if job["purpose"] == "clarify" else _EXTRACT
    shape(text_value(action) and action in allowed, "action not allowed for registered purpose")
    shape(text_value(row["reason"]), "reason must be nonempty text")
    quotes = _quotes(row, sources)
    target = None
    key, revision = row["target_id"], row["expected_revision"]
    if action in ("create", "pending"):
        check(key is None and revision is None, "create/pending needs null target and revision")
    else:
        check(text_value(key) and key in by_id, "target not in scoped current candidates")
        target = by_id[key]
        shape(type(revision) is int,"target revision must be an integer")
        check(target.get("storage","active")=="active" and target.get("status","current")=="current" and target["revision"] == revision, "target revision mismatch")
    if action not in ("create","correct","merge"):
        check(not inputs.get("candidate_overflow"), "too many candidates to determine target; refine lookup")
    source_texts = {ref: sources[ref]["text"] for ref in quotes}
    candidates = list(by_id.values())
    links,linked_targets=_links(row,inputs,quotes,by_id,sources,lexicon,notes)
    if action in ("create", "merge", "correct"):
        if action == "correct":
            check(len(quotes) == 1, "one user correction must bind one source event")
        raw = row["fields"]
        new_agreement = action == "create" and raw.get("kind") == "agreement"
        validation = dict(quotes=quotes, policy=inputs["policy"], action=action, previous=target,
                          source_texts=source_texts,
                          require_owner=bool(job["purpose"] == "extract" and inputs.get("situation")))
        try:
            fields = validate_fields(raw, **validation)
        except ValueError as error:
            if not new_agreement:
                raise
            mode = raw.get("agreement_mode")
            if (mode is None and str(error).startswith("agreement_mode:") and
                    not {"applicable_topics", "rule_action"}.intersection(raw)):
                reason = "defaulted_to_ordinary"
            elif mode == "standing" and (
                    str(error).startswith("applicable_topics: unpublished topic ") or
                    (str(error) == "applicable_topics: an unscoped standing agreement requires explicit global user evidence"
                     and raw.get("topics") in ([], ["未归类"]))):
                # Scope validation runs before rule_action validation in the standing schema.
                _text(raw.get("rule_action"), "rule_action")
                reason = "scoped_agreement_as_ordinary"
            else:
                raise
            cleaned = {k: v for k, v in raw.items() if k not in ("applicable_topics", "rule_action")}
            fields = validate_fields({**cleaned, "agreement_mode": "ordinary"}, **validation)
            check(literal_body(fields["body"], quotes, sources, lexicon),
                  "agreement_mode: recovered agreement body needs direct quoted evidence")
            contexts = {ref: [_quotation_context(source_texts[ref], q) for q in spans]
                        for ref, spans in quotes.items()}
            # Reuse the standing temporal guard, including qualifiers outside a short quote.
            _check_scope({**fields, "agreement_mode": "standing"}, contexts, action)
            notes.append({"field": "agreement_mode", "reason": reason})
        from .atomic import CHANGE, clocks
        replaces_plan = any(link["edge_type"] == "SUPERSEDES" and by_id[link["target_id"]].get("entry_role") == "plan"
                            for link in links)
        is_plan = fields.get("entry_role") == "plan"
        target_is_plan = bool(target and target.get("entry_role") == "plan")
        agreement_without_plan = (new_agreement and not target_is_plan and fields.get("plan_state") is None
                                  and not any(link["edge_type"] == "SUPERSEDES" for link in row.get("links", [])))
        if (is_plan and not replaces_plan and fields.get("event_time") is None
                and (fields["kind"] in ("event", "fact") or agreement_without_plan)
                and fields["owner_role"] in ("user", "joint")
                and not any(clocks(q) for spans in quotes.values() for q in spans)):
            notes.append({"field":"plan","reason":"unspecified_clock"})
            for field in ("entry_role", "plan_state", "canonical_text", "event_time"):
                fields.pop(field, None)
            is_plan = False
        if (new_agreement and not is_plan and not replaces_plan and not target_is_plan
                and fields.get("event_time") is None and fields["event_date"] is not None
                and not any(link["edge_type"] in ("ELABORATES", "SUPERSEDES") for link in row.get("links", []))
                and fields["event_date"] not in _dated_clues(quotes, sources)
                and literal_body(fields["body"], quotes, sources, lexicon)):
            fields["event_date"] = None
            notes.append({"field": "plan_or_date", "reason": "time_not_established"})
        if (not is_plan and not replaces_plan and not target_is_plan
                and fields.get("plan_state") is None and fields.get("event_time") is not None):
            notes.append({"field": "event_time", "reason": "non_plan_event_time_dropped"})
            fields.pop("event_time", None)
        if is_plan or replaces_plan or target_is_plan or fields.get("event_time"):
            check(fields["owner_role"] in ("user", "joint"), "owner_role: a personal plan requires user or joint")
            check(is_plan and fields.get("plan_state") and fields.get("event_time") and fields.get("canonical_text"),
                  "timed plan needs entry_role, plan_state, canonical_text and event_time")
        if is_plan and not CHANGE.search(" ".join(q for spans in quotes.values() for q in spans)):
            from .grounding import _clause_spans
            body = fields["body"]
            check(sum(bool(clocks(body[a:b])) for a, b in _clause_spans(body)) <= 1,
                  "timed plan: split independent actions and cite only its own clause")
        timeline = {r["ref"]: r for r in (*inputs.get("overlap", ()), *sources.values()) if r.get("at")}
        target_match=reschedule_target(target or {},candidates,quotes,sources,inputs.get("candidate_overflow"))
        faithful=literal_body(fields["body"],quotes,sources,lexicon)
        def verify():
            verify_memory(action,fields,quotes,sources,target,candidates,linked_targets,time_context=timeline,
                          lexicon=lexicon,downgrades=notes,plan_target_proven=target_match is True)
        def independent_create():
            nonlocal action,target,key,revision,links,linked_targets,target_match
            action,target,key,revision,links,linked_targets,target_match="create",None,None,None,[],[],None
        try:
            if target_match is False or target and inputs.get("candidate_overflow"):
                raise TargetAmbiguity("ambiguous source target")
            verify()
        except (TargetAmbiguity,TemporalProjection) as error:
            if not faithful:
                raise
            if isinstance(error,TemporalProjection):
                notes.append({"field":"plan_or_date","reason":"time_not_established"})
                for field in ("event_time","plan_state","canonical_text","entry_role"):
                    fields.pop(field,None)
                fields["event_date"]=None
            elif action not in ("correct","merge"):
                raise
            if action in ("correct","merge") or links:
                notes.append({"field":"target" if target else "links","reason":"retained_as_independent_create"})
                independent_create()
                # The discarded target may have licensed entity names or fields on the update.
                # Prove the remaining content again as a create, using only the current evidence.
                own={name:fields[name] for name in row["fields"] if name in fields}
                fields=validate_fields(own,quotes=quotes,policy=inputs["policy"],action="create",
                                       source_texts=source_texts,require_owner=bool(inputs.get("situation")))
            verify()
        if action == "merge":
            if (target.get("entry_role")==fields.get("entry_role")=="plan" and
                    fields.get("event_time")!=target.get("event_time")):
                check(any(CHANGE.search(q) for snippets in quotes.values() for q in snippets),
                      "merge: changed plan time needs a witnessed reschedule")
            _merge_details(fields, target)
    else:
        check(len(quotes) == 1, "user operations must cite exactly one user event")
        fields = validate_intent(action, row["fields"], target, candidates, quotes,
                                 purpose=job["purpose"], clarification=inputs.get("clarification"),
                                 source_texts=source_texts)
    # Do not include generated prose (reason, paraphrased summary) in an ID when
    # the validated structured statement already identifies it. One user turn
    # can supply several independent atoms, even ones sharing the entire quote.
    refs = sorted(quotes)
    statement = None
    if action == "create":
        attrs = sorted((a["subject"], a["key"], a["value"], a["polarity"]) for a in fields["attributes"])
        statement = [fields["kind"], fields["event_date"], attrs or fields["body"]]
    elif action == "pending":
        statement = fields["requested_action"]
    elif action == "resolve":
        statement = fields["clarification_id"]
    proposal_id = stable_id("proposal", [job["role_id"], action, key, refs, statement])
    item = {"action": action, "target_id": key, "expected_revision": revision, "fields": fields,
            "evidence_refs": refs, "reason": row["reason"], "proposal_id": proposal_id,
            "quotes": [{"ref": ref, "quote": text} for ref, texts in quotes.items() for text in texts]}
    if links:
        item["links"]=[dict(link) for link in links]
    if "association_links" in row:
        from persona_memory.associations import association_passage
        links = row["association_links"]
        check(action in {"merge", "create"} and isinstance(links, list) and len(links) <= 6,
              "invalid association links")
        registered = inputs.get("association_candidates", [])
        for link in links:
            check(isinstance(link, dict) and set(link) == {"ref", "entity", "previous_ref"} and
                  link["ref"] in refs and any(all(candidate[k] == v for k, v in link.items())
                                               for candidate in registered), "association outside registered sources")
            ref = link["ref"]
            check(association_passage(fields, ref, link["entity"], sources[ref]["text"], item["quotes"]),
                  "association is not grounded in the cited statement")
        item["association_links"] = links
    return item


def _observations(rows, sources):
    check(isinstance(rows, list) and len(rows) <= 128, "invalid observations array")
    result = []
    rejected = []
    for index, obs in enumerate(rows):
        if not isinstance(obs, dict):
            rejected.append({"index": index, "detail": "invalid observation shape"})
            continue
        ref, quote, kind = (obs.get(k) for k in ("ref", "quote", "kind"))
        if (not text_value(ref) or ref not in sources or not text_value(quote)
                or quote not in sources[ref]["text"] or kind not in ("reported", "hypothetical", "question", "uncertain")):
            rejected.append({"index": index, "detail": "invalid observation evidence or kind"})
            continue
        result.append({"ref": ref, "quote": quote, "kind": kind})
    return result, rejected


def _components(rows):
    """Couple sibling links and competing writes before checking individual rows."""
    groups=[{i} for i in range(len(rows))]
    owners={}
    for index,row in enumerate(rows):
        if not isinstance(row,dict):continue
        links=row.get("links",[])
        targets=[]
        if row.get("action") in ("merge","correct","confirm","revoke","resolve"):
            targets.append(row.get("target_id"))
        pairs=[]
        for link in links if isinstance(links,list) else ():
            if not isinstance(link,dict):continue
            sibling=link.get("target_proposal_index")
            if type(sibling) is int and 0<=sibling<len(rows):pairs.append(sibling)
            if link.get("edge_type")=="SUPERSEDES":targets.append(link.get("target_id"))
        for target in targets:
            if isinstance(target,str):pairs.append(owners.setdefault(target,index))
        for other in pairs:
            joined=groups[index]|groups[other]
            for n in joined:groups[n]=joined
    return [sorted(group) for i,group in enumerate(groups) if i==min(group)]


def _safe_detail(error):
    text=str(error)
    if isinstance(error,SchemaError):
        if "missing keys" in text:return "fields: missing required keys"
        if "unknown or service-owned" in text:return "fields: unknown or service-owned keys"
        return text.split("expected fields ")[0][:100] or "invalid proposal shape"
    for word,reason in (("quote","unverified_quote"),("evidence","unverified_evidence"),("revision","target_revision"),
                        ("number","unsupported_number"),("polarity","unsupported_polarity"),("target","target_unproven"),
                        ("allergy","incomplete_restriction"),("management","not_a_writable_statement")):
        if word in text:return reason
    return "semantic_invariant"


def interpret(job, reply, *, independent_creates=False, lexicon=DEFAULT, preflight=None):
    """Validate atomically against the frozen request, never against model-supplied metadata."""
    path = "response"
    try:
        reply = _output(reply)
        shape("job_id" not in reply or reply["job_id"] == job["job_id"], "job_id mismatch")
        inputs = json.loads(job["messages"][1]["content"])
        sources = {r["ref"]: r for r in inputs["writable"]}
        by_id = {r["memory_id"]: r for r in inputs["candidates"]}
        # Some completed turns only greeted the character. Their refs advance the cursor
        # but they cannot witness a proposal. Older jobs have no such partition.
        skipped = inputs.get("greeting_refs", [])
        refs = job["source_refs"]
        check([r for r in refs if r not in skipped] == list(sources) and
              [r for r in refs if r in skipped] == skipped, "registered source_refs mismatch")
        if job["purpose"] == "clarify":
            check(len(reply["proposals"]) <= 1, "clarification selects at most one target")
        rows=reply["proposals"]
        accepted={}; rejected=[]; notes=[]; failures=[]
        for group in _components(rows):
            valid={}; group_notes=[]; problems={}; keys={}
            for index in group:
                path=f"proposals[{index}]"
                local=[]
                try:
                    item=_one(job,rows[index],inputs,sources,by_id,lexicon,local)
                    valid[index]=item
                    group_notes.extend({"index":index,**note} for note in local)
                except (ValueError,TypeError,KeyError,OverflowError) as exc:
                    problems[index]=exc
            if not problems:
                for index,item in valid.items():
                    try:
                        for link in item.get("links",()):
                            if "target_proposal_index" in link:
                                other=valid.get(link.pop("target_proposal_index"))
                                check(other and other["proposal_id"]!=item["proposal_id"] and other["action"]=="create",
                                      "links: invalid sibling index or self-link")
                                link["target_proposal_id"]=other["proposal_id"]
                        writes=[link["target_id"] for link in item.get("links",()) if link["edge_type"]=="SUPERSEDES"]
                        if item["action"] in {"merge","correct","confirm","revoke","resolve"}:writes.append(item["target_id"])
                        for key in writes:
                            check(keys.setdefault(key,item["proposal_id"])==item["proposal_id"],"two changes for one target")
                    except (ValueError,TypeError,KeyError) as exc:
                        problems[index]=exc
            if problems:
                first=next(iter(problems.values()))
                errors=[(i,problems.get(i,first)) for i in group]
                for i,exc in errors:
                    category="retryable_format" if isinstance(exc,SchemaError) else "semantic_rejected"
                    rejected.append({"index":i,"category":category,"detail":_safe_detail(exc) if i in problems else "dependent_proposal"})
                    failures.append((i,exc,category))
                continue
            accepted.update(valid);notes.extend(group_notes)
        proposals={}
        conflicts=set()
        for index,item in sorted(accepted.items()):
            pid=item["proposal_id"]
            previous=proposals.setdefault(pid,item)
            if previous["fields"]!=item["fields"] or previous.get("links")!=item.get("links"):
                conflicts.add(pid)
        if conflicts:
            # A dependency on a conflicting create is itself undecidable.
            changed=True
            while changed:
                n=len(conflicts)
                for group in _components(rows):
                    ids={accepted[i]["proposal_id"] for i in group if i in accepted}
                    if ids & conflicts:conflicts.update(ids)
                changed=len(conflicts)!=n
            for index,item in accepted.items():
                if item["proposal_id"] in conflicts:
                    rejected.append({"index":index,"category":"semantic_rejected","detail":"conflicting_proposal"})
                    failures.append((index,ValueError("conflicting versions of one atomic proposal"),"semantic_rejected"))
            proposals={k:v for k,v in proposals.items() if k not in conflicts}
            notes=[v for v in notes if accepted[v["index"]]["proposal_id"] not in conflicts]
        if preflight is not None:
            for note in notes:
                pid = accepted[note["index"]]["proposal_id"]
                detail = {k:v for k,v in note.items() if k != "index"}
                affected = proposals[pid].setdefault("downgrades", [])
                if detail not in affected:
                    affected.append(detail)
            from .projection import ActionEvidenceError
            planned=set()
            for group in _components(rows):
                ids=list(dict.fromkeys(accepted[i]["proposal_id"] for i in group if i in accepted))
                pending=[pid for pid in ids if pid in proposals and pid not in planned]
                if not pending:continue
                try:
                    preflight([proposals[pid] for pid in pending])
                except ActionEvidenceError as exc:
                    for i in group:
                        if i in accepted and accepted[i]["proposal_id"] in pending:
                            rejected.append({"index":i,"category":"semantic_rejected","detail":"action_evidence_unverified"})
                            failures.append((i,exc,"semantic_rejected"))
                    for pid in pending:proposals.pop(pid)
                    notes=[n for n in notes if n["index"] not in group]
                else:
                    planned.update(pending)
        if failures and not proposals:
            i,exc,category=next((f for f in failures if f[2]=="semantic_rejected"),failures[0])
            if category=="retryable_format" or not independent_creates or job["purpose"]!="extract":
                detail=_safe_detail(exc) if category=="retryable_format" else str(exc)
                raise ProposalError(f"proposals[{i}]",detail,category)
        result={"job_id":job["job_id"],"proposals":list(proposals.values())}
        if rejected:result["rejected_proposals"]=sorted(rejected,key=lambda v:v["index"])
        if notes:result["downgrades"]=notes
        if "observations" in reply:
            path = "observations"
            result["observations"], dropped = _observations(reply["observations"], sources)
            if dropped:
                result["rejected_observations"] = dropped
        return result
    except ProposalError:
        raise
    except (ValueError, TypeError, KeyError, RecursionError, OverflowError) as exc:
        if getattr(exc,"code",None)=="conflict":
            raise
        category="retryable_format" if isinstance(exc,(SchemaError,json.JSONDecodeError)) else "semantic_rejected"
        raise ProposalError(path,str(exc),category) from exc


__all__ = ["keys_for_lookup", "prepare", "interpret", "ProposalError"]
