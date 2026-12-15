"""Offline rc.27 conversion. Legacy heads and revisions are never rewritten by the backfill."""
import argparse
from collections import defaultdict
from contextlib import closing
from datetime import datetime,timezone
import hashlib
import json
import os
from pathlib import Path
import shutil
import sqlite3
import tempfile
import uuid

from persona_memory.store.api import open_store
from . import ClaimInput,LedgerStore,RawSpanInput
from .lexicon import offsets,capture_allowed


def sha(path):
    with path.open("rb") as f:return hashlib.file_digest(f,"sha256").hexdigest()


def save(path,data):
    tmp=path.with_name(path.name+"."+uuid.uuid4().hex+".tmp")
    tmp.write_text(json.dumps(data,ensure_ascii=False,indent=2),"utf8")
    os.replace(tmp,path)


def epoch(value):
    if isinstance(value,int):return value
    stamp=datetime.fromisoformat(value.replace("Z","+00:00"))
    if stamp.tzinfo is None:stamp=stamp.replace(tzinfo=timezone.utc)
    return int(stamp.timestamp())


def restricted(row):
    return row.get("auth_status","allowed")!="allowed" or any(row.get(k) for k in
        ("private","local_only","sensitive","care_source","attachment_refs"))


def legacy(db,role,table):
    return {k:json.loads(v) for k,v in db.execute("""SELECT h.key,v.value FROM heads h JOIN versions v
        USING(role,collection,key,revision) WHERE h.retired=0 AND h.role=? AND h.collection=? ORDER BY h.key""",(role,table))}


def convert(ledger,db,role,report):
    sources={};refs=defaultdict(set);events=defaultdict(list);decisions=[]
    def source(ref,text,speaker,row,clock,aliases):
        if not isinstance(text,str) or not ref or row.get("source_domain","personal")!="personal":return
        if speaker=="user" and not capture_allowed(text):return
        session=row.get("session_id")
        if not session or speaker not in ("user","assistant"):return
        span=RawSpanInput("legacy:"+ref,session,text,epoch(clock),"migrate-v1:span:"+role+":"+ref,
                          speaker,"personal","denied" if restricted(row) else "allowed")
        if ref in sources:
            prior=sources[ref]
            if prior.full_text!=text or prior.speaker!=speaker or prior.session_id!=session:
                raise ValueError("conflicting legacy source identity")
            if prior.auth_status=="denied":span=prior
        sources[ref]=span
        for key in (ref,*aliases):refs[key].add(ref)

    excluded=set()
    for key,row in legacy(db,role,"turns").items():
        if not row.get("completed") or row.get("origin")!="main":continue
        if not capture_allowed(row.get("user_text") or ""):
            excluded.update(row.get(sp+"_event_ref") or key+":"+sp for sp in ("user","assistant"))
            continue
        for speaker in ("user","assistant"):
            ref=row.get(speaker+"_event_ref") or key+":"+speaker
            clock=row.get("at") if speaker=="user" else row.get("completed_at")
            if clock is None:clock=row.get("completed_at") if speaker=="user" else row.get("at")
            source(ref,row.get(speaker+"_text"),speaker,row,clock,[key])
    for key,row in legacy(db,role,"evidence").items():
        if row.get("origin","main")!="main":continue
        ref=row.get("ref",key)
        if ref in excluded:continue
        source(ref,row.get("text"),row.get("speaker","user"),row,row.get("at",row.get("created_at")),[key])

    mutes=legacy(db,role,"mutes")
    muted={}
    for key,row in mutes.items():
        if row.get("active",True) and row.get("status") not in ("revoked","inactive","expired"):
            muted[row.get("memory_id") or row.get("target") or row.get("target_id") or row.get("target_key") or row.get("source_ref") or row.get("key") or key]=key
    from persona_memory.store.network import affected_ids
    hidden = {item["target"] for item in legacy(db,role,"feedback").values()
              if item.get("target") and (item.get("mute") or item.get("wrong"))}
    hidden.update(legacy(db,role,"profiles").get("current",{}).get("revoked_refs",()))
    muted.update(dict.fromkeys(affected_ids(db,role,hidden.union(muted))))
    for key,card in legacy(db,role,"memories").items():
        off=key in muted or card.get("status") in ("muted","revoked","superseded") or (card.get("graylist") or {}).get("state")=="red" or restricted(card)
        bindings=set()
        card_source=card.get("source")
        source_ref=card_source.get("ref") if isinstance(card_source,dict) else card_source
        quote_refs=[item.get("ref") for item in card.get("quotes",[]) if isinstance(item,dict)]
        for ref in (source_ref,*quote_refs,*card.get("source_refs",[]),*card.get("evidence_refs",[])):
            bindings.update(refs.get(ref,()))
        off = off or bool(bindings.intersection(muted))
        matches=set()
        for ref in bindings:
            span=sources[ref]
            if span.speaker!="user" or span.auth_status!="allowed":continue
            strings=[q.get("quote") for q in card.get("quotes",[]) if isinstance(q,dict) and q.get("ref")==ref]
            for q in [*strings,card.get("quote"),card.get("body")]:
                if q and offsets(span.full_text,q):
                    matches.add((ref,q));break
        if len(matches)==1:
            ref,q=matches.pop()
            standing=card.get("agreement_mode")=="standing"
            modality = {"event":"occurred","preference":"preference","plan":"plan"}.get(card.get("kind"),"state")
            reliable = (card.get("owner_role","user")=="user"
                        and (card.get("graylist") or {}).get("state") not in ("red","yellow")
                        and card.get("source_domain","personal")=="personal")
            event=ClaimInput(quote=q,modality="commitment" if standing else modality,predicate_class="assistant_directive" if standing else "unclassified",
                predicate=card.get("kind","legacy"),value_type="other",value_key=q,value_text=q,entity_key=key,
                claim_kind="user_assertion",polarity="affirm",epistemic="asserted" if reliable else "reported",stance="literal",
                valid_from=sources[ref].created_at)
            index=len(events[ref]);events[ref].append(event)
            if off:decisions.append((key,sources[ref].turn_id,sources[ref].turn_id+"."+str(index)))
        else:
            report["ungrounded_legacy_cards"].append(dict(role=role,key=key))
            if off:
                for ref in sorted(bindings):decisions.append((key,sources[ref].turn_id,None))
                if not bindings:decisions.append((key,"legacy-card:"+key,None))
    for key in muted:
        if not any(d[0]==key for d in decisions):
            for turn in sorted(refs.get(key,())) or [None]:
                decisions.append((key,sources[turn].turn_id if turn else "legacy-card:"+key,None))
    for ref,span in sorted(sources.items(),key=lambda item:(item[1].created_at,item[0])):
        ledger._ingest(db,role,span,tuple(events[ref]),(),False,preserve_created_at=True,
                       audience_context="private" if span.auth_status=="allowed" else None, local_judgment="ok")
    for key,turn,event in decisions:
        ledger._govern(db,role,"DISABLE",turn,0,"migrate-v1:mute:"+json.dumps([role,key,turn,event]),event,None,None)


def migrate_db(db_path,backup_dir,*,dry_run=False,roles=None):
    path=Path(db_path).resolve(strict=True)
    folder=Path(backup_dir).resolve()
    with closing(sqlite3.connect(path.as_uri()+"?mode=ro",uri=True)) as src:
        src.execute("PRAGMA query_only=ON")
        src.execute("BEGIN")
        version=src.execute("PRAGMA user_version").fetchone()[0]
        if version not in (11,13):raise ValueError("expected rc.27 or migrated schema")
        tables=[n for n, in src.execute("SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%'")]
        counts={t:src.execute('SELECT count(*) FROM "'+t.replace('"','""')+'"').fetchone()[0] for t in tables}
        live={r[0] for r in src.execute("SELECT role FROM roles")}
        if "pm_characters" in tables:live={r[0] for r in src.execute("SELECT id FROM pm_characters WHERE state='live'")}
        selected=sorted(live if roles is None else live.intersection(roles))
        report=dict(source=str(path),source_version=version,source_sha256=sha(path),source_rows=counts,
                    dry_run=dry_run,roles=selected,ungrounded_legacy_cards=[])
        if dry_run:return report
        folder.mkdir(parents=True,exist_ok=True)
        stamp=datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%S%fZ")+"_"+uuid.uuid4().hex[:8]
        cold=folder/f"pre_v2_{stamp}.sqlite3"
        staging=cold.with_suffix(".tmp")
        with closing(sqlite3.connect(staging)) as dest:
            src.backup(dest)
            dest.execute("PRAGMA journal_mode=DELETE")
            if dest.execute("PRAGMA integrity_check").fetchone()[0]!="ok":raise ValueError("backup integrity")
        os.replace(staging,cold)
        manifest={**report,"backup":str(cold),"backup_sha256":sha(cold)}
        unique=folder/f"backup_manifest_{stamp}.json"
        save(unique,manifest)
        canonical=folder/"backup_manifest.json"
        if not canonical.exists() or json.loads(canonical.read_text("utf8"))["source"]!=str(path):
            save(canonical,manifest)
        report.update(manifest_path=str(unique),backup_sha256=manifest["backup_sha256"])
    with closing(open_store(path)) as store, store._transaction(True) as db:
        ledger=LedgerStore.from_store(store)
        def amounts():return {t:db.execute("SELECT count(*) FROM "+t).fetchone()[0] for t in
                              ("v2_raw_spans","v2_bitemporal_events","v2_sovereignty_log")}
        before=amounts()
        for role in selected:convert(ledger,db,role,report)
        report["added"]={k:n-before[k] for k,n in amounts().items()}
    return report


def rollback_db(manifest_path,target_db_path=None):
    m=json.loads(Path(manifest_path).read_text("utf8"))
    cold=Path(m["backup"]).resolve(strict=True);target=Path(target_db_path or m["source"]).resolve()
    if cold==target or sha(cold)!=m["backup_sha256"]:raise ValueError("invalid rollback source")
    with tempfile.TemporaryDirectory(dir=target.parent) as temp:
        staged=Path(temp)/"restore.sqlite3";shutil.copyfile(cold,staged)
        if sha(staged)!=m["backup_sha256"]:raise ValueError("invalid staged copy")
        if target.exists():
            with closing(sqlite3.connect(target,timeout=0)) as db:
                # Leave WAL under normal locking so SQLite closes the shared SHM
                # left by a read-only observer. Exclusive WAL uses a private index.
                db.execute("PRAGMA journal_mode=DELETE")
                db.execute("PRAGMA locking_mode=EXCLUSIVE")
                db.execute("BEGIN EXCLUSIVE")
                db.rollback()
        sidecars=[Path(str(target)+s) for s in ("-wal","-shm","-journal")]
        if target.exists() and any(sidecar.exists() for sidecar in sidecars):
            raise ValueError("database still has live sidecars")
        # For a missing target, quarantine orphan sidecars until the replacement succeeds.
        moved=[]
        try:
            for sidecar in sidecars:
                if sidecar.exists():
                    saved=Path(temp)/sidecar.name
                    os.replace(sidecar,saved)
                    moved.append((sidecar,saved))
            os.replace(staged,target)
        except OSError:
            for original,saved in reversed(moved):os.replace(saved,original)
            raise
    digest=sha(target)
    if digest!=m["backup_sha256"]:raise ValueError("restore mismatch")
    return dict(target=str(target),sha256=digest)


if __name__=="__main__":
    parser=argparse.ArgumentParser()
    parser.add_argument("db");parser.add_argument("backup_dir",nargs="?")
    parser.add_argument("--dry-run",action="store_true");parser.add_argument("--role",action="append")
    parser.add_argument("--rollback",action="store_true",help="db is the manifest; optional second path is the destination")
    args=parser.parse_args()
    print(json.dumps(rollback_db(args.db,args.backup_dir) if args.rollback else
          migrate_db(args.db,args.backup_dir,dry_run=args.dry_run,roles=args.role),ensure_ascii=False,indent=2))
