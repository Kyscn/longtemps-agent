"""Replay dated public turns through the frozen service and native host bridge."""
from collections import Counter
from contextlib import closing
from datetime import datetime, timedelta, timezone
import json
import hashlib
import math
import os
import struct
import threading
from pathlib import Path
import re
import sqlite3
import sys
import time

from benchmark_io import QWEN, ROOT, StopRun, bridge, pairs, raw, read, save

sys.path.insert(0, str(ROOT))
from persona_memory.app.service import Service
from persona_memory.consolidation import api, grounding
from persona_memory.retrieval.local_embedding import LocalEmbedding as NativeEmbedding
from persona_memory.retrieval.vector import embedding_text


CIVIL = timezone(timedelta(hours=8))
OLLAMA_CHANNEL = threading.Lock()


class LocalEmbedding(NativeEmbedding):
    def request(self, path, body=None, timeout=1):
        with OLLAMA_CHANNEL:
            return super().request(path,body,timeout)


def instant(text):
    dt = datetime.fromisoformat(re.sub(r"\s*\([A-Za-z]+\)", "", text).replace("/", "-"))
    return dt.astimezone(CIVIL) if dt.tzinfo else dt.replace(tzinfo=CIVIL)


def archive_clock(row, scope="full_archive"):
    original = instant(row["question_date"])
    sessions = list(zip(row["haystack_session_ids"],row["haystack_dates"],row["haystack_sessions"],strict=True))
    order = sorted(range(len(sessions)),key=lambda i:(instant(sessions[i][1]),i))
    times = {i:instant(sessions[i][1]) for i in order}
    if any(t.astimezone().replace(tzinfo=None)!=t.replace(tzinfo=None) for t in [original,*times.values()]):
        raise StopRun("native civil clock must be UTC+08:00 for this protocol")
    future = [i for i in order if times[i]>original]
    visible = [i for i in order if scope=="full_archive" or i not in future]
    latest = max((times[i]+timedelta(microseconds=sum(1 for _ in pairs(sessions[i][2]))) for i in visible),default=original)
    cutoff = max(original,latest) if scope=="full_archive" else original
    gold = set(row["answer_session_ids"])
    return dict(scope=scope,question_date=row["question_date"],question_at=original.isoformat(),cutoff=cutoff.isoformat(),
                upstream_clock_conflict=bool(future),future_sessions=[sessions[i][0] for i in future],
                future_gold_sessions=[sessions[i][0] for i in future if sessions[i][0] in gold or
                                      any(m.get("has_answer") for m in sessions[i][2])],indices=visible)


_CACHE_COLUMNS = "provider,model_id,dim,doc_schema_version,text_sha256"


def vector_checksum(key, blob):
    return hashlib.sha256(raw(key)+b"\0"+blob).hexdigest()


def publish_vectors(db,path):
    tmp = path.with_suffix(".building")
    if tmp.exists():
        tmp.unlink()
    with closing(sqlite3.connect(tmp)) as dst:
        dst.execute("CREATE TABLE vectors(provider,model_id,dim,doc_schema_version,text_sha256,embedding,checksum,"
                    "PRIMARY KEY("+_CACHE_COLUMNS+")) WITHOUT ROWID")
        for *key, blob in db.execute("SELECT "+_CACHE_COLUMNS+",embedding FROM memory_vectors"):
            dst.execute("INSERT OR IGNORE INTO vectors VALUES(?,?,?,?,?,?,?)",(*key,blob,vector_checksum(key,blob)))
        dst.commit()
    os.replace(tmp,path)


def import_vectors(s,ctx,space,path):
    docs = s.store.missing_vector_documents(ctx,space)
    stats = dict(eligible=len(docs),hits=0,invalid=0,misses=len(docs),source_available=path.is_file())
    if not path.is_file():
        return stats
    with closing(sqlite3.connect(path.resolve().as_uri()+"?mode=ro&immutable=1",uri=True)) as src:
        src.execute("PRAGMA query_only=ON")
        try:
            keys, vectors = [], []
            for doc in docs:
                sha = hashlib.sha256(embedding_text(doc).encode()).hexdigest()
                key = (*space,sha)
                rec = src.execute("SELECT embedding,checksum FROM vectors WHERE ("+_CACHE_COLUMNS+")=(?,?,?,?,?)",key).fetchone()
                if rec is None:
                    continue
                blob, checksum = rec
                if not isinstance(blob,bytes) or len(blob)!=space[2]*4 or checksum!=vector_checksum(key,blob):
                    stats["invalid"] += 1
                    continue
                vec = struct.unpack("<%df"%space[2],blob)
                if not all(map(math.isfinite,vec)) or abs(math.hypot(*vec)-1)>1e-5:
                    stats["invalid"] += 1
                    continue
                keys.append((*space,ctx["role_id"],doc["memory_id"],doc["revision"],sha))
                vectors.append(vec)
            if keys:
                _,stats["hits"] = s.embedding._save_batch(s.store,keys,vectors,background_role=ctx["role_id"])
        except sqlite3.DatabaseError:
            stats["invalid"] += 1
    stats["misses"] -= stats["hits"]
    return stats


def prewarm(embed):
    result = embed.prewarm(timeout=90)
    space = result["model_space"]
    if (not result["ready"] or not space or space[0]!="ollama" or
            not re.fullmatch(r"qwen3-embedding:0\.6b@(?:sha256:)?[0-9a-fA-F]{64}",space[1]) or space[2] != 1024):
        raise StopRun("embedding prewarm failed")
    identity = embed.request("/api/embed",{"model":"qwen3-embedding:0.6b","input":["Public model identity check"],
                            "keep_alive":"30m"},60)
    if identity.get("model") != "qwen3-embedding:0.6b" or len(identity["embeddings"][0]) != 1024:
        raise StopRun("embedding response identity mismatch")
    return {**result,"returned_model":identity["model"],"dimensions":1024,"http_status":200}


def context(session, turn, worker=False):
    return dict(audience_context="private", local_judgment="ok", role_id="benchmark", user_id="reader", session_id=session, turn_id=turn,
                origin="worker" if worker else "main")


def rpc(s, method, ctx, payload):
    envelope = s.handle(dict(type="request",contract="1.0",request_id="bench",method=method,context=ctx,payload=payload))
    if not envelope["ok"]:
        raise StopRun(method+" "+str(envelope["error"]))
    return envelope["result"]


def rejection(detail):
    if "hypothetical, reported, uncertain or interrogative" in detail:
        return "direct_statement"
    if "factual statement" in detail or "non_assertion" in detail:
        return "non_assertion"
    if "literal" in detail:
        return "literal_body"
    return detail


def extract(s, ctx, ledger, qid, evidence, entries):
    job_id = ""
    attempt = 0
    last = {}
    requests = 0

    def handle(msg):
        nonlocal job_id, attempt, last, requests
        if msg["type"] == "model":
            requests += 1
            last = ledger.call(qid,"extract1","extract",f"{job_id}/{attempt}/{requests}",msg["messages"],msg["tools"])
            entries.append(dict(event="model",job_id=job_id,bare_chat=not bool(last["tool_calls"])))
            if not last["tool_calls"]:
                raise StopRun("G1: native structured request returned bare chat")
            return {"result": last}
        method, p = msg["method"], msg["payload"]
        if method == "job.prepare":
            # Assistant-only archive events have no user statement to extract.
            # The frozen queue still lists their empty user-event references.
            from persona_memory.app.jobs import extraction_queue
            private = s.context(msg["context"],method)
            _, pending = extraction_queue(s,private,s.snapshot(private))
            if not any(t["session_id"]==ctx["session_id"] and t["user_text"].strip() for t in pending):
                return {"result":{"job":None}}
        original = {}
        # Native receipts coarsen some semantic reasons. Observe the original exception
        # only at the service's diagnostic formatter; never change a validation decision.
        def observe(frame, event, arg):
            if event == "call" and frame.f_code is api._safe_detail.__code__:
                exc = frame.f_locals["error"]
                index = frame.f_back.f_locals.get("i")
                if isinstance(index,int):
                    original[index] = (type(exc).__name__,str(exc))
        old = sys.getprofile()
        try:
            if method == "job.complete":
                sys.setprofile(observe)
            reply = s.handle(dict(type="request", contract="1.0", request_id="worker",
                                  method=method, context=msg["context"], payload=p))
        finally:
            sys.setprofile(old)
        if not reply["ok"]:
            entries.append(dict(event="rpc_error",job_id=job_id,method=method,error=reply["error"]))
            return {"error": reply["error"]}
        value = reply["result"]
        if method == "job.prepare" and value.get("job"):
            job = value["job"]
            if job.get("local_only"):
                raise StopRun("native worker requires local-only extraction")
            job_id, attempt, requests = job["job_id"], job.get("validation_attempts",0)+1, 0
            entries.append(dict(event="prepare",job_id=job_id,source_refs=job["source_refs"]))
        if method == "job.validation_failed":
            entries.append(dict(event="validation",job_id=job_id,code=p["code"],diagnostic=p["diagnostic"],state=value["state"]))
            attempt += 1
        if method == "job.complete":
            doc = s.store._db.execute("""SELECT v.value FROM heads h JOIN versions v USING(role,collection,key,revision)
                WHERE h.role=? AND h.collection='batches' AND h.key=?""",(ctx["role_id"],"audit-"+job_id)).fetchone()
            audit = json.loads(doc[0])["validated"]
            proposed = p["output"]["proposals"]
            rejected = []
            for r in audit.get("rejected_proposals",[]):
                prop = proposed[r["index"]]
                detail = r["detail"]
                kind, exact = original.get(r["index"],("",detail))
                code = {"TemporalProjection":"time_projection","TargetAmbiguity":"target_ambiguity"}.get(kind,rejection(exact))
                witnesses = []
                for quote in prop.get("quotes",[]):
                    if not isinstance(quote,dict):
                        continue
                    turn = evidence.get(quote.get("ref"),"")
                    words = quote.get("quote","")
                    # Counterfactual on literal quote context only. No engine monkeypatch.
                    split_pass = bool(words and words in turn and not grounding.direct_statement(turn,words) and any(
                        words in part and grounding.direct_statement(part,words) for part in re.split(r"(?<=\.)\s+(?=[A-Z])",turn)))
                    witnesses.append(dict(user_turn=turn,quote=words,ref=quote.get("ref"),period_split_pass=split_pass))
                rejected.append({**r,"reason":code,"exact":exact,"witnesses":witnesses,"body":(prop.get("fields") or {}).get("body","")})
            entries.append(dict(event="complete",job_id=job_id,proposals=len(proposed),accepted=len(audit["proposals"]),
                                rejected=rejected,downgrades=audit.get("downgrades",[])))
        return {"result":value}
    bridge(dict(action="extract",context=ctx,model=QWEN),handle)


def recall_metrics(s, rows, box, prepared, query, traces, expected, source_by_ref):
    db_sources, candidate_sources, box_sources = set(), set(), set()
    def sources(card):
        refs = [*card.get("evidence_refs",[]),(card.get("source") or {}).get("ref")]
        return {source_by_ref[r] for r in refs if r in source_by_ref}
    counts = Counter()
    for mid, card in rows.items():
        if card["status"] == "current":
            db_sources.update(sources(card))
            for prefix in ("m","utter","reply"):
                if mid.startswith(prefix+"-"):
                    counts[prefix] += 1
            if mid.startswith("m-") and card.get("body","").strip() and card.get("graylist",{}).get("state","green")=="green":
                counts["green"] += 1
    public = [x for rec in (prepared,query) for x in rec.get("public_items",[])]
    candidates = {x["memory_id"] for t in traces for x in t.get("candidates",[]) if x.get("memory_id")}
    candidates.update(x.get("memory_id") for x in public)
    for mid in candidates:
        candidate_sources.update(sources(rows.get(mid,{})))
    for mid in box["box_ids"]:
        box_sources.update(sources(rows.get(mid,{})))
    turns = s.store.records(context("evaluation","question"),"turns").values()
    visible_sources, witnesses = attach_provenance(box,turns,rows,candidates,source_by_ref)
    box["verified_records"] = [(rec.get("verified_answer") or {}).get("records",[]) for rec in (prepared,query)]
    box_sources.update(visible_sources)
    candidate_sources.update(visible_sources)
    # Native verified-answer records may render outside public_items.
    for rec in (prepared,query):
        for item in (rec.get("verified_answer") or {}).get("records",[]):
            source = source_by_ref.get(item.get("evidence_ref") or item.get("ref"))
            if source:
                candidate_sources.add(source)
                words = item.get("user_sentence") or item.get("excerpt") or item.get("summary")
                if words and words in box["material"]:
                    box_sources.add(source)
    return dict(expected=sorted(expected),db=sorted(db_sources & expected),cand=sorted(candidate_sources & expected),
                box=sorted(box_sources & expected),box_witnesses=witnesses,cards={k:counts[k] for k in ("utter","reply","m","green")})


def attach_provenance(box,turns,rows,candidates,source_by_ref):
    """Rebuild descriptive metadata using frozen renderer output and the source records."""
    origin = {t[who+"_event_ref"]:(who,t.get("turn_id"),t[who+"_text"]) for t in turns for who in ("user","assistant")}
    visible_sources, witnesses = visible_provenance(box["material"],turns,
                                                    rows.values(),source_by_ref)
    box.setdefault("renderer_box_ids",list(box["box_ids"]))
    box["box_ids"] = sorted(set(box["renderer_box_ids"]) | {mid for w in witnesses for mid in w["source_card_ids"]})
    box["visible_fragments"] = witnesses
    box["candidates"] = []
    for mid in sorted(c for c in candidates if c):
        card = rows.get(mid,{})
        src = card.get("source") or {}
        refs = sorted({r for r in [*card.get("evidence_refs",[]),src.get("ref")] if r in source_by_ref})
        proof = []
        for ref in refs:
            if ref not in origin:
                continue
            who,tid,words = origin[ref]
            quotes = [v.get("quote","") for v in card.get("quotes",[]) if isinstance(v,dict) and v.get("ref")==ref]
            for quote in quotes or [card.get("body","")]:
                spans = [m.span() for m in _locations(words,quote)]
                proof.append(dict(ref=ref,session=source_by_ref[ref],turn_id=tid,speaker=who,spans=spans))
        speakers = sorted({d["speaker"] for d in proof})
        box["candidates"].append(dict(memory_id=mid,turn_refs=refs,session_ids=sorted({source_by_ref[r] for r in refs}),evidence=proof,
                                      speaker=card.get("speaker") or src.get("speaker") or (speakers[0] if len(speakers)==1 else None),
                                      turn_id=src.get("turn_id"),quotes=card.get("quotes",[])))
    return visible_sources, witnesses


def _locations(text, excerpt):
    words = excerpt.split()
    if not words:
        return ()
    return re.finditer(r"\s+".join(map(re.escape,words)),text)


def _source_pieces(cards, original, start, end):
    """Prove the card covers the displayed characters, even when one turn produced many cards."""
    pieces = []
    for mid, body in cards:
        for location in _locations(original,body):
            left,right = max(start,location.start()),min(end,location.end())
            if left>=right or not original[left:right].strip():
                continue
            offsets = [m.span() for m in _locations(body,original[left:right])]
            if offsets:
                pieces.append(dict(memory_id=mid,turn_start=left,turn_end=right,card_spans=offsets,
                                   card_length=len(body),source_card_range=location.span()))
    complete = {p["memory_id"] for p in pieces if p["turn_start"]==start and p["turn_end"]==end}
    if complete:
        return pieces,sorted(complete) if len(complete)==1 else []
    # A line may straddle two contiguous cards. Overlapping alternatives stay unresolved.
    cursor=start
    for part in sorted(pieces,key=lambda p:(p["turn_start"],p["turn_end"])):
        a,b=part["turn_start"],part["turn_end"]
        if a<cursor or original[cursor:a].strip():
            return pieces,[]
        cursor=b
    return pieces,sorted({p["memory_id"] for p in pieces}) if not original[cursor:end].strip() else []


def visible_provenance(material,turns,cards,source_by_ref):
    """Match visible text to original speaker turns, retaining exact Python character offsets."""
    raw_cards = {}
    for card in cards:
        src = card.get("source") or {}
        mid = card.get("memory_id","")
        if mid.startswith(("utter-","reply-")) and src.get("ref"):
            raw_cards.setdefault(src["ref"],[]).append((mid,card.get("body","")))
    corpus = []
    for turn in turns:
        for speaker in ("user","assistant"):
            ref = turn[speaker+"_event_ref"]
            if ref in source_by_ref:
                date = instant(turn["completed_at"]).date().isoformat()
                corpus.append((speaker,date,source_by_ref[ref],ref,turn.get("turn_id"),turn[speaker+"_text"]))
    sessions, found = set(), []
    offset = 0
    for line in material.splitlines(keepends=True):
        start = offset
        offset += len(line)
        line = line.rstrip("\r\n")
        match = re.match(r"^(用户|助手)(?:（([^）]*)）)?：(.*)$",line)
        if not match:
            match = re.search(r"说话人[：:](用户|助手)(.*?)\s*[｜|， ](?:原话|摘要)[：:](.+)$",line)
        if not match:
            continue
        speaker = "user" if match[1]=="用户" else "assistant"
        rendered = match[3].split("（向用户复述：",1)[0]
        words = rendered.removesuffix("…").strip()
        if not words:
            continue
        pattern = re.compile(r"\s+".join(map(re.escape, words.split())))
        choices = []
        for who,date,sid,ref,tid,body in corpus:
            if who!=speaker:
                continue
            for loc in pattern.finditer(body):
                pieces,ids = _source_pieces(raw_cards.get(ref,()),body,*loc.span())
                choices.append(dict(session=sid,date=date,ref=ref,turn_id=tid,speaker=who,start=loc.start(),
                                    end=loc.end(),source_length=len(body),source_pieces=pieces,resolved_card_ids=ids))
        dated = [r for r in choices if r["date"] in (match[2] or "")]
        choices = dated or choices
        refs = sorted({r["ref"] for r in choices})
        possible = sorted({r["session"] for r in choices})
        if len(possible)==1:
            sessions.update(possible)
        supported = {tuple(r["resolved_card_ids"]) for r in choices}
        certain_ids = list(next(iter(supported))) if len(refs)==1 and len(supported)==1 else []
        visible_start = start+match.start(3)+len(rendered)-len(rendered.lstrip())
        found.append(dict(speaker=speaker,visible=words,possible_sessions=possible,resolved=len(possible)==1,
                          turn_resolved=len(refs)==1,card_resolved=bool(certain_ids),
                          material_start=visible_start,material_end=visible_start+len(words),
                          ellipsis=rendered.endswith("…"),possible_refs=refs,matches=choices,
                          source_card_ids=certain_ids,
                          source_shortened=any(r["start"]>0 or r["end"]<r["source_length"] for r in choices)))
    return sessions,found


def memory_context(row, arm, home, ledger, embed_factory=LocalEmbedding, scope="full_archive"):
    path = home/"memory.sqlite3"
    snapshot = home/"sessions.sqlite3"
    packed = home/"packed.json"
    if packed.exists():
        return read(packed)
    if snapshot.exists():
        with closing(sqlite3.connect(snapshot)) as src, closing(sqlite3.connect(path)) as dst:
            src.backup(dst)
    clock = archive_clock(row,scope)
    at = instant(row["question_date"])
    qid = row["question_id"]
    with Service(path,home/"workspace",clock=lambda:at) as s:
        s.embedding = embed_factory()
        if s.retrieval_arm != "hybrid":
            raise StopRun("hybrid retrieval required")
        space = prewarm(s.embedding)["model_space"]
        if tuple(space) != getattr(ledger,"expected_space",tuple(space)):
            raise StopRun("embedding digest changed since protocol binding")
        db = s.store._db
        db.execute("CREATE TABLE IF NOT EXISTS benchmark_sessions(idx INTEGER PRIMARY KEY, entries TEXT,seconds REAL)")
        db.commit()
        # Empty checkpoint also covers a crash during the very first session.
        if not snapshot.exists():
            with closing(sqlite3.connect(snapshot)) as dst:
                db.backup(dst)
        sources = {}
        sessions = list(zip(row["haystack_session_ids"],row["haystack_dates"],row["haystack_sessions"],strict=True))
        order = clock["indices"]
        question_snapshot = home.parent/"question_time"/arm/"sessions.sqlite3"
        for i in order:
            if scope=="full_archive" and instant(sessions[i][1])>instant(row["question_date"]) and not question_snapshot.exists():
                question_snapshot.parent.mkdir(parents=True,exist_ok=True)
                tmp = question_snapshot.with_suffix(".partial")
                with closing(sqlite3.connect(tmp)) as dst:
                    db.backup(dst)
                os.replace(tmp,question_snapshot)
            sid,date,messages = sessions[i]
            session = f"session-{i}"
            done = db.execute("SELECT 1 FROM benchmark_sessions WHERE idx=?",(i,)).fetchone()
            entries, evidence = [], {}
            started = time.monotonic()
            for j,(user,assistant) in enumerate(pairs(messages)):
                turn = f"s{i}-t{j}"
                ref, ar = "u-"+turn, "a-"+turn
                sources[ref] = sources[ar] = sid
                evidence[ref] = user
                if done:
                    continue
                at = instant(date)
                if at != instant(row["question_date"]):
                    at += timedelta(microseconds=j)
                stamp = at.isoformat()
                rpc(s,"turn.append",context(session,turn),dict(op_id="append-"+turn,user_event_ref=ref,user_text=user,
                    assistant_event_ref=ar,assistant_text=assistant,user_spoken_at=stamp,completed_at=stamp,public=True))
            if done:
                continue
            if arm == "extract1":
                try:
                    extract(s,context(session,"worker",True),ledger,qid,evidence,entries)
                finally:
                    save(home/"last-session.json",dict(index=i,entries=entries))
            db.execute("INSERT INTO benchmark_sessions VALUES(?,?,?)",(i,json.dumps(entries),time.monotonic()-started))
            db.commit()
            with closing(sqlite3.connect(snapshot)) as dst:
                db.backup(dst)
        at = instant(clock["cutoff"])
        worker = context("evaluation","maintenance",True)
        rpc(s,"embedding.sync",worker,dict(model_space=space))
        private = s.context(worker,"embedding.backfill")
        cache_file = home.parent/"extract1"/"vectors.sqlite3"
        if arm=="extract0":
            cache = import_vectors(s,private,space,cache_file)
        else:
            count = s.store.missing_vector_documents(private,space,count_only=True)
            cache = dict(eligible=count,hits=0,misses=count,invalid=0,source_available=False)
        started = time.monotonic()
        sync = rpc(s,"embedding.backfill",worker,dict(batch_size=8))
        if sync["provider"] != "ollama" or sync["remaining"]:
            raise StopRun("vector backfill incomplete")
        cache["backfill_seconds"] = time.monotonic()-started
        if arm=="extract1":
            publish_vectors(db,cache_file)
        maintenance = rpc(s,"maintenance.run",worker,dict(reason="manual"))
        ctx = context("evaluation","question")
        traces = []
        prepared = rpc(s,"turn.prepare",ctx,dict(user_event_ref="question",user_text=row["question"],recent_public=[],
                                                with_inner_state=True,defer_emotion=True,allow_direct_answer=True))
        if isinstance(s.last_trace,dict):
            traces.append(s.last_trace)
        query = rpc(s,"memory.query",ctx,dict(user_event_ref="question",query={}))
        if isinstance(s.last_trace,dict):
            traces.append(s.last_trace)
        if s.embedding.fallback_count or any(t.get("vector",{}).get("partial_missing") for t in traces if isinstance(t.get("vector"),dict)):
            raise StopRun("vector fallback or partial retrieval")
        box = bridge(dict(action="pack",prepared=prepared,query=query,context=ctx,question=row["question"]))
        sessions = [sessions[i] for i in order]
        annotated = {sid for sid,_,ms in sessions if any(m.get("has_answer") for m in ms)}
        expected = (set(row["answer_session_ids"])|annotated) & {sid for sid,_,_ in sessions}
        if qid.endswith("_abs"):
            expected = set()
        metrics = recall_metrics(s,s.store.records(ctx,"memories"),box,prepared,query,traces,expected,sources)
        integrity = db.execute("PRAGMA integrity_check").fetchone()[0]
        if integrity != "ok":
            raise StopRun("SQLite integrity failure")
        result = dict(**box,**metrics,integrity=integrity,embedding=sync,model_space=space,maintenance=maintenance,
                      vector_trace=[t.get("vector") for t in traces],main_bytes=len(box["material"].encode()),
                      tail_bytes=len(box["tail"].encode()),sessions=len(sessions),clock=clock,vector_cache=cache)
        save(packed,result)
        return result
