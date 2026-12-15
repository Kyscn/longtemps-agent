import json
import re
from collections import Counter, defaultdict
from functools import lru_cache
from hashlib import sha256
from pathlib import Path

from persona_memory.skills import skill_digest
from . import extract_retry
from .common import change, digest, instant, public_job, require, stable_id
from .conversation import profile_snapshot, topics
from .persona_bridge import rescore
from .reflections import make_note, profile_notes


WRITER_VERSION = "0.6.0-rc.12"


def _model_id(value):
    if (not isinstance(value, str) or len(value) > 120 or not value.isprintable()
            or not re.fullmatch(r"[\w.-]+/[\w.-]+(?:[/:][\w.-]+)*", value)
            or re.search(r"https?:|bearer|credential|password|api[_-]?key|token|secret|sk-|gh[pousr]_|AKIA|AIza", value, re.I)):
        return None
    return value


def _lineage(item, previous, c, profile, mood, model, skill):
    action, fields = item["action"], item["fields"]
    sources = set(previous.get("source_memory_ids") or ())
    sources.update(link["target_id"] for link in item.get("links", ()) if link.get("target_id"))
    if action in ("merge", "correct"):
        sources.add(item["target_id"])
    record = {"owner_role": fields["owner_role"], "owner_name": fields["owner_name"],
              "writer_version": WRITER_VERSION, "extractor_model": model, "skill_rev": skill,
              "source_memory_ids": sorted(sources)}
    if action == "create":
        revision = profile.get("source_hash") or profile.get("revision")
        labels = sorted({i["label"] for i in mood.get("items", ()) if i.get("label")})
        record.update(birth_recorded_at=c["at"], birth_persona_rev=str(revision) if revision is not None else None,
                      birth_emotion_stamp=f"rev:{mood.get('revision', 0)}:{','.join(labels)}" if labels else "neutral")
    else:
        record.update({k:previous[k] for k in ("birth_recorded_at", "birth_persona_rev", "birth_emotion_stamp")
                       if k in previous})
    return record


_THANKS = re.compile(r"(?:谢谢|多谢|谢啦)(?:啦|了|哦|哟|呀|啊)?[。！!～~\s]*")
_ASK = r"(?:什么|为啥|为什么|怎么|怎样|如何|哪[一几个位天里种些]|谁|几点|几时|多少|是否|要不要|能否|能不能|可不可以|是不是|有没有)"
_QUESTION_FRAME = re.compile(r"^(?:请问\s*)?(?:[你您](?:现在|此刻|刚才|还|最|的|觉得|想|是|有)?\s*)?" + _ASK)
_ASK_WHEN_SAID = re.compile(r"(?:请问\s*)?我(?:是)?(?:在)?(?:什么时候|何时|哪(?:一|个)?(?:天|次|轮|回|时候)|"
                            r"哪(?:一|个)?(?:次|段)对话(?:里|中)?)(?:(?:跟|对|和)你)?"
                            r"(?:说过|提过|说起过|提到过|讲过|告诉过你)[\w\s·-]{1,40}[？?]")
_SLOT_QUESTION = re.compile(r"为什么|为何|什么时候|何时|何处|怎么|如何|什么|哪(?:一|几)?(?:个|种|类|里|儿|位|座|层|片|处|天|项|份)?|"
                            r"多少|几点|几时|谁")
_EXTRA_CLAIM = re.compile(r"[我你您他她]|了|过|着|刚|已|正在|今天|明天|昨天|其实|先|然后|另外|而且|并且|同时|"
                          r"想知道|想问|需要|决定|打算|搬家|喜欢|开始用|改|换|确认|记得|说|告诉|据|假如|如果|"
                          r"假设|要是|请|设定|保存|置顶|撤销|取消置顶|更正|删除|不是|以及|还是|是否|否则")


def _single_slot_question(text):
    from persona_memory.consolidation.grounding import direct_statement
    # A single clause with no numbers, quotations or punctuation before the
    # question mark. Every possible quote shares that question's sentence.
    if not re.fullmatch(r"[\u3400-\u9fff A-Za-z·-]{3,48}[？?]",text):
        return False
    clause = text[:-1].strip()
    if _EXTRA_CLAIM.search(clause) or direct_statement(text,clause):
        return False
    markers = list(_SLOT_QUESTION.finditer(clause))
    if len(markers) != 1:
        return False
    marker, = markers
    before, after = clause[:marker.start()],clause[marker.end():]
    # Require a topic attached to the requested field by a relation word.
    # A second predicate such as "搬家需要哪种…" stays on the ordinary path.
    relation = re.fullmatch(r"(.{2,28}?)(?:属于|是|用|在|到|从|选)",before)
    if not relation or len(after) > 7:
        return False
    # Another relation in the topic can be a distinct assertion without a
    # comma ("车在北门…用哪个…"). A nominal modifier such as "备用的" is fine.
    topic = relation[1].replace("用的","的")
    return not re.search(r"是|在|属于|放到|搬到|选用",topic)


def no_statement(text):
    """Skip only whole non-writable utterances. A mixed utterance or a memory action still gets a worker."""
    from persona_memory.consolidation.grounding import _EMPTY_ASSERTION, only_questions
    from persona_memory.consolidation.sources import greeting_only
    text = text.strip()
    from ..retrieval.inline_text import reading_instruction
    if reading_instruction(text) or greeting_only(text) or _THANKS.fullmatch(text):
        return True
    if only_questions(text):
        return True
    if _EMPTY_ASSERTION.fullmatch(text) and not re.search(r"记牢|置顶|记住", text):
        return True
    # An utterance can contain a quoted assertion, a request to change a record,
    # or a free-choice pronoun ("什么都可以"). Leave those for the regular validator.
    if re.search(r"[「『“‘\x22\x27]|都|也|因为|但是|不过|其实|请记|记住|置顶|撤回|改成|改为", text):
        return False
    if text.count("我") == 1 and _ASK_WHEN_SAID.fullmatch(text):
        return True
    if _single_slot_question(text):
        return True
    clauses = [part.strip() for part in re.split(r"[，,。；;！!？?\n]+", text) if part.strip()]
    return bool(clauses) and all(_QUESTION_FRAME.match(part) or part.endswith(("吗", "吗呀", "吗啊"))
                                 for part in clauses)


def settle_nonwritable(s,c,p,pending):
    from persona_memory.consolidation.api import prepare as make
    sessions = defaultdict(list)
    for turn in pending:
        sessions[turn["session_id"]].append(turn)
    for session, turns in sessions.items():
        for offset in range(0,len(turns),20):
            chunk = turns[offset:offset+20]
            if p.get("reason") == "threshold" and (len(chunk) < 20 or not all(no_statement(t["user_text"]) for t in chunk)):
                continue
            quiet = [t for t in chunk if no_statement(t["user_text"])]
            if not quiet:
                continue
            snap = s.snapshot(c)
            refs = [t["user_event_ref"] for t in quiet]
            batch_id = stable_id("batch",session,refs)
            job = make({"batch_id":batch_id,"role_id":c["role_id"],"session_id":session,"purpose":"extract",
                        "expected_epoch":snap["epoch"]+1,"writable_turns":quiet}, [], snap["policy"])
            register(s,c,snap,job,{"session_id":session,"batch_id":batch_id,"settlement":"no_user_statement","manual_run":extract_retry.manual_run(c,p),
                                    "extract_fingerprint":extract_retry.fingerprint()})
            complete(s,c,{"job_id":job["job_id"],"op_id":"settle-"+job["job_id"],"output":{"proposals":[]}})


def initial_evidence(s,c):
    from persona_memory.workspaces.api import read_initial
    initial = read_initial(s.workspace,c["role_id"])
    if not initial["text"].strip():
        return None
    return {"ref":"initial-"+initial["source_hash"],"source_hash":initial["source_hash"],
            "origin":"initial","speaker":"user","role_id":c["role_id"],"at":c["at"],"text":initial["text"]}


@lru_cache(maxsize=1)
def habit_validator_version():
    from persona_memory.persona import growth
    return sha256(Path(growth.__file__).read_bytes()).hexdigest()


def habit_protocol(snap):
    from .inner_life import authority
    current=snap["profiles"].get("current",{})
    return digest([habit_validator_version(),authority(snap),current.get("initial_ref"),current.get("source_hash"),
                   current.get("growth_boundaries"),current.get("revoked_refs"),current.get("suppressed_initial_clauses")])


@lru_cache(maxsize=1)
def subconscious_protocol():
    from . import inner_life
    # Both the published persona and optional method changes have validators.
    return digest([habit_validator_version(),sha256(Path(inner_life.__file__).read_bytes()).hexdigest()])


def build_profile(s,c,snap,p):
    from persona_memory.persona.api import profile_job
    initial = initial_evidence(s,c)
    current = snap["profiles"].get("current",{})
    kind = p.get("profile_kind")
    meta = {}
    reviewed = [v for v in snap["batches"].values() if v.get("status")=="complete" and v.get("purpose")=="profile"]
    if initial and current.get("source_hash") != initial["source_hash"] and kind in (None,"initial"):
        kind, sources = "initial",[initial]
        pending = snap["policies"].get("pending", {})
        if pending.get("status") == "pending" and pending.get("initial", {}).get("source_hash") == initial["source_hash"]:
            return None
    else:
        blocked = set(current.get("revoked_refs",()))
        completed_refs = {v["user_event_ref"] for v in s.store.records(c,"turns").values()
                          if v.get("completed") is True and not v.get("care_source") and v.get("origin")=="main"
                          and v.get("user_id","local-user")==c["user_id"] and v["user_event_ref"] not in blocked}
        main = sorted((v for v in snap["evidence"].values() if v.get("origin")=="main"
                       and v.get("speaker")=="user" and v["ref"] in completed_refs),key=lambda v:instant(v["at"]))
        references = p.get("source_refs")
        auto = p.get("reason")=="auto" and references is None
        if references is not None:
            require(isinstance(references,list) and all(x in completed_refs for x in references),
                    "人设来源未登记")
            main = [snap["evidence"][ref] for ref in references if ref in snap["evidence"]]
        completed_refs.intersection_update(snap["evidence"])
        standing = [m for m in snap["memories"].values() if m.get("agreement_mode")=="standing"
                    and m.get("status")=="current" and set(m.get("evidence_refs",())) <= completed_refs
                    and not any(m["memory_id"] in i.get("memory_ids",[])
                    for i in current.get("entries",[]))]
        kind = kind or ("standing" if standing else "habit")
        if kind == "standing" and standing:
            refs = set(standing[0].get("evidence_refs",[]))
            sources = [row for row in main if row["ref"] in refs]
        elif kind == "habit":
            from persona_memory.persona.growth import habit_review_sources
            from persona_memory.store.profile_evidence import since_habit_review
            main = [v for v in main if not no_statement(v["text"])]
            if len(main) < 2:
                return None
            sources = main[-20:]
            if auto:
                meta["habit_protocol"] = habit_protocol(snap)
            fresh = since_habit_review(s.store,c,snap["epoch"],failed_protocol=meta.get("habit_protocol")) if references is None else None
            fresh_refs = None
            if fresh is not None:
                turn_refs, prior_memory_refs = fresh
                memory_refs = set()
                for mid, previous_refs in prior_memory_refs.items():
                    memory = snap["memories"].get(mid,{})
                    refs = set(memory.get("evidence_refs",()))
                    if memory.get("status") == "current" and refs <= completed_refs:
                        memory_refs.update(refs - previous_refs)
                fresh_refs = turn_refs | memory_refs
                if not fresh_refs.intersection(v["ref"] for v in main):
                    return None
                if memory_refs:
                    # A newly filed fact can come from an older turn outside the most recent twenty.
                    sources = sorted(main,key=lambda v:v["ref"] in memory_refs)[-20:]
            if auto:
                sources = habit_review_sources(main,snap,fresh_refs)
        elif kind == "subconscious":
            sources = profile_notes(snap)
            # profile_notes projects method_text into text (with legacy note support).
            signature = digest(sorted({row["text"] for row in sources}))
            protocol = subconscious_protocol()
            meta.update(method_signature=signature,subconscious_protocol=protocol)
            manual_run = extract_retry.manual_run(c,p)
            if auto:
                meta["auto_review"] = True
            if manual_run:
                meta["manual_run"] = manual_run
            for batch in snap["batches"].values():
                if (batch.get("profile_kind")!=kind or batch.get("method_signature")!=signature
                        or batch.get("subconscious_protocol")!=protocol
                        or batch.get("worker_user","local-user")!=c["user_id"]):
                    continue
                if auto and batch.get("status") in ("complete","validation_failed"):
                    return None
                if references is None and manual_run and batch.get("status")=="complete" and batch.get("manual_run")==manual_run:
                    return None
        else:
            return None
        if not sources:
            return None
        content_review = kind=="subconscious" and (auto or p.get("reason")=="manual") and references is None
        if not content_review and (kind != "habit" or references is not None):
            if any(r.get("profile_kind")==kind and set(r.get("source_refs",[]))==
                   {v["ref"] for v in sources} for r in reviewed):
                return None
    local_only=private_sources(snap,(r["ref"] for r in sources))
    snap["evidence"].update({r["ref"]:r for r in sources})
    job = profile_job(sources,{**snap,"epoch":snap["epoch"]+1},kind)
    return job,{"local_only":local_only,"source_evidence":sources,"profile_kind":kind,"session_id":c["session_id"],**meta}


def extraction_queue(s,c,snap,*,include_quarantined=False):
    done = {ref for v in snap["batches"].values() if v.get("purpose")=="extract" and v.get("status")=="complete"
            and v.get("worker_user","local-user")==c["user_id"] for ref in v.get("source_refs",[])}
    blocked = set(snap["profiles"].get("current",{}).get("revoked_refs",()))
    from .reply_basis import hidden
    muted=hidden(s,c)
    blocked.update(muted)
    for row in s.store.get_records(c,list(muted)) if muted else ():
        blocked.update(row.get("evidence_refs",()))
    all_turns = sorted((t for t in s.store.records(c,"turns").values() if t.get("completed") and not t.get("care_source") and t.get("origin")=="main"
                        and t.get("user_id","local-user")==c["user_id"]
                        and t["user_event_ref"] not in blocked),
                       key=lambda t:(instant(t["at"]),t["session_id"],t["turn"]))
    # The full public turn stays in SQLite. Workers see only independent remarks,
    # including when an earlier pasted turn is selected as read-only overlap.
    for i,t in enumerate(all_turns):
        if t.get("pasted_text_captured"):
            intro=t.get("pasted_text_intro","")
            all_turns[i]={**t,"user_text":intro,"text":intro,"assistant_text":""}
        elif t.get("read_inline_text") or any(b.get("kind")=="长文本摘录" for b in t.get("memory_basis",())):
            all_turns[i]={**t,"assistant_text":""}
    if not include_quarantined:
        done.update(extract_retry.quarantined(extract_retry.records(snap,c)))
    return all_turns,[t for t in all_turns if t["user_event_ref"] not in done]


def queue_status(s,c):
    snap=s.snapshot(c)
    all_turns,queue=extraction_queue(s,c,snap,include_quarantined=True)
    health=extract_retry.records(snap,c)
    pending_refs={t["user_event_ref"] for t in queue}
    isolated=pending_refs & extract_retry.quarantined(health)
    failed=isolated | ({r["source_refs"][0] for r in health if len(r["source_refs"])==1} & pending_refs)
    active=s.store.records(c,"memories",curated=True)
    owned={t["user_event_ref"] for t in all_turns}
    sources=[owned.intersection(m.get("evidence_refs",())) for m in active.values() if m.get("status")=="current"]
    quarantine = [r for r in health if r["status"]=="quarantined" and r["source_refs"][0] in isolated]
    rescuable = sum(not (r.get("rescue_attempts") or r.get("rescue_blocked")) for r in quarantine)
    errors = [event for row in health for event in row.get("recent_errors",[row])
              if event.get("code") in ("invalid_input","INVALID_JSON")]
    codes = Counter(event["code"] for event in sorted(errors,key=lambda event:event.get("at",""),reverse=True)[:32])
    embedding = s.embedding.health(s.store,c)
    level = "healthy"
    if isolated or queue or embedding["missing_vectors"] or embedding["consecutive_failures"] or embedding["provider"]=="unavailable":
        level = "degraded"
    if any(r.get("rescue_attempts") for r in quarantine):
        level = "attention"
    from .telemetry import summary
    return {"telemetry":summary(s,c,len(isolated)),"quarantined_rescuable":rescuable,"recent_failure_codes":dict(codes),
            "embedding":embedding,"health_level":level,"total":len(all_turns),"processed":len(all_turns)-len(queue),"pending":len(queue)-len(isolated),
            "quarantined":len(isolated),"failed":len(failed),"validation_failures":sum(r["total_failures"] for r in health),
            "long_term":sum(bool(refs) for refs in sources),"linked_rounds":len(set().union(*sources)),
            "pending_exports":len(s.store.unfinished_exports(c["role_id"]))}


def private_sources(snap, refs, memories=()):
    evidence=snap.get("evidence",{})
    used=set(refs)
    for memory in memories:
        used.update(memory.get("evidence_refs",()))
        used.add((memory.get("source") or {}).get("user_event_ref"))
    return any(evidence.get(ref,{}).get("local_only") for ref in used)


def build_extract(s,c,snap,p,*,only_ref=None):
    from persona_memory.consolidation.api import keys_for_lookup,prepare as make
    all_turns,queue=extraction_queue(s,c,snap,include_quarantined=True)
    health=extract_retry.records(snap,c)
    isolated=extract_retry.quarantined(health,extract_retry.manual_run(c,p))
    if p.get("reason")=="rescue":
        candidates = {r["source_refs"][0] for r in health if r["status"]=="quarantined"
                      and not (r.get("rescue_attempts") or r.get("rescue_blocked"))}
        queue = [t for t in queue if t["user_event_ref"] in candidates]
        if not _model_id(p.get("rescue_model")):
            return None
        queue = queue[:1]
    else:
        queue=[t for t in queue if t["user_event_ref"] not in isolated]
    if p.get("source_session_id"):
        queue=[t for t in queue if p["source_session_id"]==t["session_id"]]
    if only_ref:
        queue=[t for t in queue if t["user_event_ref"]==only_ref]
    if not queue:
        return None
    session = queue[0]["session_id"]
    writable = extract_retry.select(queue,health,20) if p.get("reason")=="threshold" else extract_retry.select(queue,health)
    if p.get("reason")=="threshold" and len(writable)<20:
        return None
    from persona_memory.consolidation.corrections import before_update
    writable = before_update(writable)
    overlap = [t for t in all_turns if t["session_id"]==session and t["turn"] < writable[0]["turn"] and t["user_text"].strip()][-2:]
    batch = {"batch_id":stable_id("batch",session,[t["user_event_ref"] for t in writable]),
             "role_id":c["role_id"],"session_id":session,"expected_epoch":snap["epoch"]+1,
             "purpose":"extract","writable_turns":writable,"overlap_turns":overlap,"topic_table":topics()}
    from persona_memory.associations import worker_candidates
    batch["association_candidates"] = worker_candidates(s,c,writable,all_turns)
    from .dedup import lookup
    specs = keys_for_lookup(batch)
    snap,archived = lookup(s,c,snap,batch,specs)
    batch["expected_epoch"] = snap["epoch"]+1
    prev = {}
    source_turns = {t["user_event_ref"]:t for t in writable}
    for spec in specs:
        source = source_turns.get(spec.get("user_evidence_ref"), writable[0])
        query_ctx = {**c, "session_id":session, "project_id":source.get("project_id")}
        for row in s.store.active_candidates(query_ctx,spec,c["at"]):
            prev[row["memory"]["memory_id"]] = row
    for row in archived:
        prev[row["memory"]["memory_id"]] = row
    from persona_memory.consolidation.corrections import previous_targets
    prev.update(previous_targets(s.store,c,writable,overlap))
    # The worker session is bound to a user as well as a role. A previous target
    # spanning anyone else's evidence cannot be sent into this worker's file-capable job.
    blocked = set(snap["profiles"].get("current",{}).get("revoked_refs",()))
    prev = {mid:r for mid,r in prev.items() if not (r["memory"].get("user_record") or r["memory"].get("assistant_record"))
            and r["memory"].get("attachment",{}).get("host_type")!="inline_text" and all(
        ref not in blocked and snap["evidence"].get(ref,{}).get("user_id","local-user")==c["user_id"]
        for ref in r["memory"].get("evidence_refs",()))}
    for row in prev.values():
        witness_refs = dict.fromkeys(a.get("evidence") for a in row["memory"].get("attributes",[]))
        row["quotes"] = [{"ref":ref,"quote":snap["evidence"][ref]["text"][:300]} for ref in witness_refs
                         if ref in snap["evidence"]][:4]
    from .situation import build_situation,visible
    prev={mid:r for mid,r in prev.items() if r.get("worker_grant_id") or visible(r["memory"],snap,c,allow_archive=True)}
    if not only_ref:  # The synchronous explicit-name shortcut is already bound to a single target.
        batch["situation"],prev=build_situation(s,c,snap,all_turns,writable,prev)
    job=make(batch,list(prev.values()),snap["policy"])
    local_only = any(t.get("local_only") or t.get("pasted_text_captured") or t.get("attachment_cursor")
                     for t in [*writable,*overlap])
    associated=[r.get("previous_ref") for r in batch.get("association_candidates",())]
    local_only=local_only or private_sources(snap,associated,(row["memory"] for row in prev.values()))
    return job,{"rescue":p.get("reason")=="rescue", "local_only":local_only,
                "session_id":session,"batch_id":batch["batch_id"],
                "grant_ids":list(dict.fromkeys(r["worker_grant_id"] for r in archived)),
                **extract_retry.claim_meta(snap,c,p,job["source_refs"])}


def build_clarify(s,c,snap,p):
    from persona_memory.consolidation.api import prepare as make
    turns = s.store.records(c,"turns")
    for q in snap["clarifications"].values():
        if q.get("status")!="asked" or instant(q["expires_at"])<=instant(c["at"]):
            continue
        pres = q["presentation"]
        answers = [t for t in turns.values() if t["session_id"]==pres["session_id"] and
                   t.get("reply_to")==pres["visible_event_ref"] and t["user_event_ref"] in snap["evidence"]]
        answers=[{**t,"user_text":t.get("pasted_text_intro",""),"text":t.get("pasted_text_intro",""),"assistant_text":""}
                 if t.get("pasted_text_captured") else t for t in answers]
        if not answers:
            continue
        answer = max(answers,key=lambda t:t["turn"])
        if any(b.get("purpose")=="clarify" and b.get("status")=="complete" and
               answer["ref"] in b.get("source_refs",[]) for b in snap["batches"].values()):
            continue
        cid = q["question_ref"]
        candidates = [{"memory_id":k,"revision":v} for k,v in q["candidate_revisions"].items()]
        batch = {"batch_id":stable_id("resolve",cid,answer["ref"]),"role_id":c["role_id"],
                 "session_id":answer["session_id"],"expected_epoch":snap["epoch"]+1,"purpose":"clarify",
                 "writable_turns":[answer],"overlap_turns":[],"clarification":{**q,"candidate_refs":candidates,
                 "answer_ref":answer["ref"]}}
        prev = s.store.get_records(c,[m["memory_id"] for m in candidates])
        return make(batch,prev,snap["policy"]),{"local_only":bool(answer.get("local_only") or private_sources(snap,(),prev)),"session_id":answer["session_id"],"question_ref":cid}
    return None


def stale_profile_sources(batch,snap):
    captured=snap.get("captured_refs",set())
    if any(ref in captured and ref not in snap["evidence"] for ref in batch.get("source_refs",())):
        return True
    return any(row.get("origin")=="main" and
               snap["evidence"].get(row["ref"],{}).get("text")!=row["text"]
               for row in batch.get("source_evidence",()))


def prepare(s,c,p):
    purpose = p["purpose"]
    makers = {"extract":build_extract,"profile":build_profile,"clarify":build_clarify}
    require(purpose in makers,"未知后台任务")
    if purpose == "extract" and p.get("reason")!="rescue":
        _, pending=extraction_queue(s,c,s.snapshot(c))
        if p.get("source_session_id"):
            pending = [t for t in pending if t["session_id"] == p["source_session_id"]]
        settle_nonwritable(s,c,p,pending)
        # Recover completed explicit requests from an older version or from a
        # process that stopped after saving the turn but before extraction.
        if p.get("reason") != "threshold":
            from .explicit_memory import names, settle
            for turn in pending:
                atoms=names(turn["user_text"])
                if atoms:
                    settle(s,c,turn,atoms)
    if p.get("reason")=="rescue":
        require(purpose=="extract","补救仅适用于抽取")
        snap = s.snapshot(c)
        _, queue = extraction_queue(s,c,snap,include_quarantined=True)
        turns = {t["user_event_ref"]:t for t in queue}
        changes = []
        for row in extract_retry.records(snap,c):
            if row["status"]!="quarantined" or row.get("rescue_attempts") or row.get("rescue_blocked"):
                continue
            turn = turns.get(row["source_refs"][0])
            if turn and (p.get("rescue_local_only") or turn.get("local_only") or turn.get("pasted_text_captured") or turn.get("attachment_cursor")):
                key = extract_retry.key_for(c,row["source_refs"])
                changes.append(change("batches",key,{**row,"rescue_blocked":True}))
        if changes:
            s.commit(c,stable_id("rescue-private",snap["epoch"]),snap,changes)
    snap = profile_snapshot(s,c,s.snapshot(c))
    if purpose=="profile":
        obsolete=[(key,b) for key,b in snap["batches"].items() if b.get("purpose")=="profile"
                  and b.get("status")=="prepared" and b.get("worker_user","local-user")==c["user_id"]
                  and stale_profile_sources(b,snap)]
        if obsolete:
            changes=[change("batches",key,{"status":"superseded","purpose":"profile","profile_kind":b.get("profile_kind"),
                        "worker_user":c["user_id"],"settlement":"source_projection_changed"}) for key,b in obsolete]
            s.commit(c,stable_id("profile-sources",snap["epoch"],[key for key,_ in obsolete]),snap,changes)
            snap=profile_snapshot(s,c,s.snapshot(c))
    from .runtime_authority import generation
    lease=generation()
    for b in snap["batches"].values():
        if lease is not None and b.get("authority")!=lease:
            continue
        if b.get("rescue") or p.get("reason")=="rescue":
            continue
        if (b.get("status")=="prepared" and b.get("purpose")==purpose and
                b["job"]["expected_epoch"]==snap["epoch"] and
                b.get("worker_session")==c["session_id"] and
                b.get("worker_user","local-user")==c["user_id"] and
                (not p.get("profile_kind") or b.get("profile_kind")==p["profile_kind"]) and
                (not p.get("source_session_id") or b.get("session_id")==p["source_session_id"])):
            if purpose=="extract" and (b.get("permission_version")!=c.get("governance",0) or b.get("extract_fingerprint") != extract_retry.fingerprint()
                    or b.get("manual_run") != extract_retry.manual_run(c,p)):
                continue
            if purpose=="profile" and b.get("profile_kind")=="habit" and b.get("habit_protocol") != (
                    habit_protocol(snap) if p.get("reason")=="auto" and p.get("source_refs") is None else None):
                continue
            if purpose=="profile" and b.get("profile_kind")=="subconscious":
                if (b.get("subconscious_protocol")!=subconscious_protocol()
                        or bool(b.get("auto_review"))!=(p.get("reason")=="auto" and p.get("source_refs") is None)
                        or b.get("manual_run")!=extract_retry.manual_run(c,p)):
                    continue
            if b.get("grant_ids"):
                from .dedup import grants_valid
                if not grants_valid(c,snap,b["grant_ids"]):
                    continue
            if purpose == "profile" and b.get("profile_kind") == "initial":
                from persona_memory.persona.api import profile_job
                fresh = initial_evidence(s,c)
                if not fresh or b["source_refs"] != [fresh["ref"]]:
                    continue
                # The manuscript and epoch identify the task. Reissue the current instructions on retry.
                snap["evidence"][fresh["ref"]] = fresh
                return {"state":"ready", "job":public_job(profile_job([fresh],snap,"initial"))}
            job = b["job"]
            if purpose == "extract":
                from persona_memory.consolidation.jobs import extract_messages
                # Keep the registered ID, epoch, evidence and candidate revisions across an upgrade.
                frozen = json.loads(job["messages"][1]["content"])
                job = {**job, "messages": extract_messages(frozen)}
            return {"state":"ready","job":extract_retry.public_retry(public_job(job),b)}
    if purpose=="profile" and not p.get("profile_kind"):
        built = next((part for kind in ("initial","standing","habit","subconscious")
                      if (part:=build_profile(s,c,snap,{**p,"profile_kind":kind})) is not None),None)
    else:
        built = makers[purpose](s,c,snap,p)
    if not built:
        return {"state":"idle","job":None}
    job,meta = built
    if meta.get("rescue") and meta.get("local_only"):
        k = extract_retry.key_for(c,job["source_refs"])
        s.commit(c,stable_id("rescue-private-source",k,snap["epoch"]),snap,
                 [change("batches",k,{**snap["batches"][k],"rescue_blocked":True})])
        return {"state":"blocked","job":None}
    register(s,c,snap,job,meta)
    return {"state":"ready","job":extract_retry.public_retry(public_job(job),meta)}


def register(s,c,snap,job,meta):
    row = {**meta,"status":"prepared","purpose":job["purpose"],"job":job,"source_refs":job["source_refs"],
           "at":c["at"],"worker_session":c["session_id"],"worker_user":c["user_id"]}
    from .runtime_authority import generation
    lease=generation()
    if lease is not None:
        row["authority"]=lease
    if job["purpose"]=="extract":
        from ..ledger.annotations import bind_job
        bind_job(row,c)
    key = job["job_id"]
    changes = [change("batches",key,row)]
    if job["purpose"]=="extract":
        from ..ledger.annotations import pending_coverage
        changes.extend(pending_coverage(s.store,c,row))
    if meta.get("rescue"):
        failure_key = extract_retry.key_for(c,job["source_refs"])
        old = snap["batches"][failure_key]
        require(len(job["source_refs"])==1 and not old.get("rescue_attempts"),"补救预算已用","conflict")
        changes.append(change("batches",failure_key,{**old,"rescue_attempts":1}))
    # Two worker processes may freeze the same epoch and clock. A reservation from
    # a different process must hit the epoch check, not replay the winner's receipt.
    operation = stable_id("reserve-rescue",s.instance,key) if meta.get("rescue") else "register-"+key
    s.commit(c,operation,snap,changes)


def profile_failed(s,c,p,kind):
    snap=s.snapshot(c)
    reg=snap["batches"].get(p["job_id"],{})
    automatic = reg.get("habit_protocol") if kind=="habit" else reg.get("auto_review")
    require(reg.get("purpose")=="profile" and reg.get("profile_kind")==kind and automatic
            and reg.get("status")=="prepared","没有这个自动人设复查任务","conflict")
    require(reg["worker_session"]==c["session_id"] and reg.get("worker_user","local-user")==c["user_id"],
            "工作会话与领取者不符","denied")
    require(reg["job"]["expected_epoch"]==snap["epoch"],"人设复查版本已变更","conflict")
    require(p["code"] in ("invalid_input","INVALID_JSON") and isinstance(p["diagnostic"],str),"无效的校验回执")
    receipt={k:v for k,v in reg.items() if k not in ("job","source_evidence")}
    receipt.update(status="validation_failed",code=p["code"],diagnostic=p["diagnostic"][:256],failed_at=c["at"])
    return s.commit(c,p["op_id"],snap,[change("batches",p["job_id"],receipt)],result={"state":"validation_failed"})


def changes_for(s,c,snap,reg,proposals,op,network_links=None,*,committed_profile,committed_mood,extractor_model,skill_rev):
    from persona_memory.persona.api import plan_action
    from persona_memory.provenance import add_source_locations, source_location
    changes,exports,refs,checks = [],[],[],[]
    for item in proposals:
        action,fields,mid = item["action"],item["fields"],item["target_id"]
        evidence_refs = item["evidence_refs"]
        ref = evidence_refs[0]
        ev = snap["evidence"][ref]
        lineage = {}
        if action in ("create", "merge", "correct"):
            lineage = _lineage(item, snap["memories"].get(mid, {}), c, committed_profile,
                               committed_mood if committed_mood.get("user_id", c["user_id"]) == c["user_id"] else {},
                               extractor_model, skill_rev)
        if action == "mention":
            continue
        refs.extend(evidence_refs)
        if action in ("confirm","revoke","correct","resolve","pending"):
            role_ctx = {**c,**{k:ev[k] for k in ("session_id","turn_id","origin")}}
            view = {**snap,"ctx":role_ctx}
            if action in ("revoke", "resolve") and "feedback" not in view:
                view["feedback"] = s.store.records(c, "feedback")
            request = {"op_id":op,"user_event_ref":ref,"action":action,
                       "target_id":mid,"expected_revision":item["expected_revision"],"fields":fields}
            if action == "pending":
                request.update(action="clarification_register",requested_action=fields["requested_action"],
                               candidate_ids=fields.get("candidate_ids",list(snap["memories"])[:8]),deferred=True)
            elif action == "resolve":
                request.update(action="clarification_answer",question_ref=reg["question_ref"])
                view["clarification_resolution"] = item
            else:
                view["action_interpretation"] = {**request,"quote":item["quotes"][0]["quote"]}
            from persona_memory.consolidation.projection import ActionEvidenceError
            from persona_memory.persona.common import VersionConflict
            try:
                plan = plan_action(request,view,c["at"])["changeset"]
            except VersionConflict:
                raise
            except ValueError as exc:
                raise ActionEvidenceError("action evidence unverified") from exc
            if plan:
                if action == "correct":
                    for update in plan["changes"]:
                        if update["collection"] == "memories" and update["key"] == mid:
                            update["value"].update(lineage)
                changes.extend(plan["changes"])
                checks.extend(plan["preconditions"])
                exports.extend(plan["export_keys"])
            continue
        if action == "create":
            mid = stable_id("m",c["role_id"],item["proposal_id"])
            row = {"memory_id":mid,"role_id":c["role_id"],"status":"current","storage":"active",
                   "first_user_evidence_at":ev["at"],"last_reconfirmed_at":None,"last_manual_restore_at":None,
                   "confirmations_after_creation":0,"pinned":False,"agreement_mode":None,"kind_status":"resolved",
                   "source_user":c["user_id"],"source":{**source_location(ev),"user_id":c["user_id"],"turn_id":ev["turn_id"],"ref":ref,"user_event_ref":ref}}
            old_revision = None
        else:
            row = snap["memories"].get(mid)
            require(row and row["revision"] == item["expected_revision"],"目标已更新","conflict")
            old_revision = row["revision"]
        row = {**row,**fields,**lineage,"evidence_refs":list(dict.fromkeys(row.get("evidence_refs",[])+evidence_refs))}
        from .mood_evidence import record_support
        mood = snap.get("subconscious",{}).get("mood",{})
        feelings = mood.get("items",()) if mood.get("user_id")==c["user_id"] else ()
        record_support(row,item,snap["evidence"],feelings)
        for link in item.get("links",()):
            from persona_memory.store.network import TYPES
            dst=link.get("target_id") or stable_id("m",c["role_id"],link["target_proposal_id"])
            if "target_revision" in link:
                previous=snap["memories"].get(dst)
                require(previous and previous["status"]=="current" and previous["revision"]==link["target_revision"],"关系目标版本已变化","conflict")
                checks.append({"collection":"memories","key":dst,"revision":link["target_revision"]})
                if link["edge_type"]=="SUPERSEDES":
                    retired={**previous,"status":"superseded","valid_to":c["at"]}
                    if previous.get("entry_role")=="plan":retired["plan_state"]="superseded"
                    changes.append(change("memories",dst,retired))
                    exports.append({"object_kind":"memory","object_id":dst})
            require(network_links is not None,"关系需要事务登记")
            network_links.append({"src_mid":mid,"dst_mid":dst,"edge_type":TYPES[link["edge_type"]],
                                  "weight":.95 if link["edge_type"]=="SUPERSEDES" else .8,"evidence_ref":ref})
        if item.get("association_links"):
            links = [*row.get("association_links",[]),*item["association_links"]]
            row["association_links"] = list({(l["entity"],l["ref"],l["previous_ref"]):l for l in links}.values())
        add_source_locations(row, (snap["evidence"][r] for r in evidence_refs))
        checks.append({"collection":"memories","key":mid,"revision":old_revision})
        changes.append(change("memories",mid,row))
        exports.append({"object_kind":"memory","object_id":mid})
    rescore(changes,snap["policy"],c["at"])
    return changes,exports,checks,refs


BENIGN_DOWNGRADES = frozenset({
    ("agreement_mode", "scoped_agreement_as_ordinary"),
    ("agreement_mode", "defaulted_to_ordinary"),
    ("event_time", "non_plan_event_time_dropped"),
    ("plan", "unspecified_clock"),
    ("plan_or_date", "time_not_established"),
})


def apply_graylist(c, snap, items, changes, links):
    """Stage evidence changes only after all proposal components have passed their preflight."""
    from persona_memory.consolidation import graylist as gray
    from persona_memory.store.network import CONFLICTS
    writes = {w["key"]: w["value"] for w in changes if w["collection"] == "memories"}
    visible = dict(snap["memories"])
    for mid in visible.keys() & writes.keys():
        visible[mid] = writes[mid]
    for item in items:
        action = item["action"]
        if action not in ("create", "merge", "correct"):
            continue
        mid = stable_id("m", c["role_id"], item["proposal_id"]) if action == "create" else item["target_id"]
        row = writes.get(mid)
        if not row or row.get("status") != "current":
            continue
        refs = item["evidence_refs"]
        sources = [gray.event_source(snap["evidence"][r], r) for r in refs]
        targets = []
        replaces = any(v["edge_type"] == "SUPERSEDES" for v in item.get("links", ()))
        if action == "create" and row.get("attributes") and not replaces:
            for key, old in visible.items():
                source = old.get("source") or {}
                if (key == mid or old.get("status") != "current" or old.get("storage") != "active"
                        or old.get("user_record") or old.get("assistant_record") or old.get("attachment")
                        or (old.get("source_user") or source.get("user_id", "local-user")) != c["user_id"]
                        or not gray.available(old, c["at"]) or not gray.conflicts(row, old)):
                    continue
                targets.append(key)
                if not any(l["src_mid"] == mid and l["dst_mid"] == key and l["edge_type"] == CONFLICTS for l in links):
                    links.append(dict(src_mid=mid, dst_mid=key, edge_type=CONFLICTS, weight=.8, evidence_ref=refs[0]))
                previous = old.get("graylist") or gray.initial(old, c["at"], gray.known_sources(old, snap["evidence"]))
                revised = gray.update(previous, "negative", sources, c["at"])
                if revised != previous:
                    if key not in writes:
                        writes[key] = dict(old)
                        changes.append(change("memories", key, writes[key]))
                    writes[key]["graylist"] = revised
                    visible[key] = writes[key]
        g = row.get("graylist")
        if g:
            g = row["graylist"] = gray.retier(g,row)
        first_provisional = row.get("kind_status") == "provisional" and (
            action == "create" or snap["memories"].get(mid, {}).get("kind_status") != "provisional" or not g)
        risky_downgrades = [
            d for d in item.get("downgrades", ())
            if (d.get("field"), d.get("reason")) not in BENIGN_DOWNGRADES
        ]
        reason = ("validator_downgrade:" + risky_downgrades[0]["field"] if risky_downgrades else
                  "slot_conflict" if targets else "provisional" if first_provisional else "")
        if reason and gray.state(row) != "red":
            fresh = gray.initial(row, c["at"], sources, reason=reason, conflicts=targets)
            if g:
                fresh = {**g, "state":"yellow", "reason":reason,
                         "conflict_targets":sorted(set(g["conflict_targets"]) | set(targets)),
                         "evidence_sources":list(dict.fromkeys([*g["evidence_sources"], *sources]))}
                fresh = gray.retier(fresh,row)
            row["graylist"] = fresh
        elif action == "merge" and g and not reason:
            unresolved = [key for key in g["conflict_targets"] if visible.get(key, {}).get("status") == "current"
                          and gray.conflicts(row, visible[key])]
            row["graylist"] = gray.update({**g,"conflict_targets":unresolved}, "merge", sources, c["at"])
        visible[mid] = row


def complete(s,c,p):
    from persona_memory.consolidation.api import _output, interpret
    from persona_memory.persona.api import publish_profile
    snap = profile_snapshot(s,c,s.snapshot(c))
    reg = snap["batches"].get(p["job_id"])
    require(reg and reg.get("status")=="prepared","没有这个待处理任务","conflict")
    from .runtime_authority import generation
    lease=generation()
    require(lease is None or reg.get("authority")==lease,"任务授权已失效","denied")
    job = reg["job"]
    require(reg.get("worker_session")==c["session_id"] and reg.get("worker_user","local-user")==c["user_id"],
            "工作会话与领取者不符","denied")
    require(job["role_id"]==c["role_id"] and job["expected_epoch"]==snap["epoch"],"后台任务版本已过期","conflict")
    if job["purpose"] == "extract":
        require(reg.get("extract_fingerprint") == extract_retry.fingerprint(), "整理手册已变更", "conflict")
    network_links=[]
    completion={"state":"complete","epoch":0}
    downgrade_count=0
    annotation_request=None
    if job["purpose"]=="profile":
        data = json.loads(p["output"]) if isinstance(p["output"],str) else p["output"]
        require(not stale_profile_sources(reg,snap),"人设来源已变更","conflict")
        sources = reg["source_evidence"]
        if reg["profile_kind"]=="initial":
            fresh = initial_evidence(s,c)
            require(fresh and fresh["source_hash"]==sources[0]["source_hash"],"手稿已变更","conflict")
        snap["evidence"].update({v["ref"]:v for v in sources})
        cs = publish_profile({**data,"job_id":job["job_id"],"expected_epoch":snap["epoch"],
                              "profile_kind":reg["profile_kind"],"op_id":p["op_id"]},sources,snap)
        changes,exports,checks,refs = cs["changes"],cs["export_keys"],cs["preconditions"],cs["evidence_refs"]
        if reg["profile_kind"]=="subconscious":
            from .inner_life import review_will
            changes.extend(review_will(c,snap,data,sources))
        for w in changes:
            if w["collection"]=="policies":
                w["value"].update(s.capacity)
    else:
        if reg.get("grant_ids"):
            from .dedup import lookup_registered
            for r in lookup_registered(s,c,snap,reg["grant_ids"]):
                snap["memories"][r["memory"]["memory_id"]] = r["memory"]
        data = _output(p["output"],with_files=job["purpose"]=="extract")
        data=dict(data)
        annotations=data.pop("annotations",[])
        note_requests = []
        if isinstance(data,dict) and "document_changes" in data:
            require(job["purpose"]=="extract","只有公开记忆整理任务可以提交工作笔记")
            data = dict(data)
            note_requests = data.pop("document_changes")
            require(isinstance(note_requests,list),"文档变更必须为数组")
        from persona_memory.consolidation.jobs import literal_location
        from persona_memory.consolidation.lexicon import load_override
        changes,exports,checks,refs=[],[],[],[]
        def stage(proposals):
            edges=[]
            writes,publications,guards,evidence=changes_for(s,c,snap,reg,proposals,p["op_id"],edges,
                committed_profile=snap["profiles"].get("current", {}),committed_mood=snap["subconscious"].get("mood", {}),
                extractor_model=_model_id(p.get("extractor_model")),skill_rev=skill_digest("consolidation_scoring"))
            changes.extend(writes)
            exports.extend(publications)
            checks.extend(guards)
            refs.extend(evidence)
            network_links.extend(edges)
        extracting=job["purpose"]=="extract"
        items=interpret(job,literal_location(job,data),independent_creates=extracting,
                        lexicon=load_override(s.workspace),preflight=stage if extracting else None)
        if not extracting:
            stage(items["proposals"])
        apply_graylist(c, snap, items["proposals"], changes, network_links)
        if job["purpose"]=="extract":
            rejected=items.get("rejected_proposals",[])
            downgrade_count=len(items.get("downgrades",[]))
            failed=set()
            for err in rejected:
                rejected_item=data["proposals"][err["index"]]
                rejected_refs=rejected_item.get("evidence_refs") if isinstance(rejected_item,dict) else None
                if isinstance(rejected_refs,list):
                    failed.update(ref for ref in rejected_refs if isinstance(ref,str) and ref in job["source_refs"])
            annotation_request=dict(job_id=job["job_id"],annotations=annotations,
                                    rejected=sorted(failed or (job["source_refs"] if rejected else [])))
            completion.update(validator_downgrades=downgrade_count,rejected_proposals=len(rejected),
                              validation_kind="semantic_rejected" if rejected and not items["proposals"] else "complete")
        audit = {"kind":"proposal_audit","job_id":job["job_id"],"source_refs":job["source_refs"],"validated":items}
        if note_requests:
            from .worker_files import apply_notes
            documents, publications, preconditions, rejected_notes = apply_notes(s,c,snap,reg,note_requests,changes)
            if rejected_notes:
                audit["rejected_notes"] = rejected_notes
                completion["rejected_notes"] = len(rejected_notes)
            changes.extend(documents)
            exports.extend(publications)
            checks.extend(preconditions)
        # 诊断和旧目标版本保留在程序侧。角色的公开回合与主线文件不会带入存封候选原文。
        changes.append(change("batches","audit-"+job["job_id"],audit))
    key = job["job_id"]
    record = {k:v for k,v in reg.items() if k not in ("job","source_evidence","grant_ids")}
    record.update(status="complete",completed_at=c["at"],batch_id=reg.get("batch_id",key))
    changes.append(change("batches",key,record))
    exports.append({"object_kind":"batch","object_id":key})
    if job["purpose"]=="extract":
        rid = "record-"+key
        note = make_note(c, record["batch_id"], reg["session_id"], rid, job["source_refs"], changes, snap)
        if note:
            changes.append(change("subconscious",rid,note))
            exports.append({"object_kind":"subconscious","object_id":rid})
    result=s.commit(c,p["op_id"],snap,changes,refs=refs,exports=exports,checks=checks,
                    result=completion,network_links=network_links,validator_downgrades=downgrade_count,
                    annotation_request=annotation_request)
    # Empty semantic rejections advance the queue without republishing role state.
    if completion.get("validation_kind")!="semantic_rejected" or any(w["collection"]!="batches" for w in changes):
        from .hot_memory import refresh_snapshot
        refresh_snapshot(s, c)
    if any(w["collection"]=="subconscious" and w["key"]=="will" for w in changes):
        from .inner_life import refresh
        refresh(s,c)
    return result
