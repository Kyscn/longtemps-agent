"""Service/SQLite cases. Direct store commits set up fixtures only where stated."""
from contextlib import contextmanager
from copy import deepcopy
import json
from pathlib import Path
from tempfile import TemporaryDirectory

from .audit_probes import S, check, day, fresh_rows, proposal

CTX = dict(S["trusted_context_example"])


def commit(store, rows, *, op="seed", exports=(), epoch=None):
    current = store.role_snapshot(CTX)["epoch"] if epoch is None else epoch
    changeset = {"op_id":op,"expected_epoch":current,"evidence_refs":[],"preconditions":[],
                 "export_keys":[{"object_kind":"memory","object_id":key} for key in exports],
                 "changes":[{"collection":c,"key":key,"operation":"upsert","value":v} for c,key,v in rows]}
    return store.commit(CTX,changeset)


def seed(store, memories):
    from persona_memory.policy.api import score
    source = S["evidence"][0]
    rows = [("policies","current",S["policy"]),("evidence",source["ref"],source)]
    rows += [("memories",m["memory_id"],dict(m,score=m.get("score") or score(m,S["policy"],day(0)))) for m in memories]
    return commit(store,rows)


def rpc(service, method, ctx, p, require_ok=True):
    reply = service.handle({"type":"request","contract":"1.0","request_id":"audit-"+method,
                            "method":method,"context":ctx,"payload":p})
    if not require_ok:
        return reply
    check(method+" response "+str(reply.get("error","")), reply.get("ok"), True)
    return reply["result"]


@contextmanager
def opened(folder, clock):
    from persona_memory.app import Service
    with Service(Path(folder)/"audit.db", Path(folder)/"ws", clock=clock) as service:
        yield service


def turn(service, text, *, ref="s007/130",session="s007"):
    c = dict(CTX,session_id=session,turn_id="turn-"+ref)
    p = {"user_event_ref":ref,"user_text":text,"recent_public":[]}
    return c, rpc(service,"turn.prepare",c,p)


def extract_meal(service):
    src = S["evidence"][0]
    p = {"op_id":"append-meal","user_event_ref":src["ref"],"user_text":src["text"],
         "assistant_event_ref":"s007/125","assistant_text":"记下了。","completed_at":day(0)}
    c, _ = turn(service,src["text"],ref=src["ref"])
    first = rpc(service,"turn.append",c,p)
    repeated = rpc(service,"turn.append",c,p)
    check("duplicate turn", (repeated["turn_ref"],repeated["duplicate"]), (first["turn_ref"],True))
    w = dict(c, origin="worker")
    job = rpc(service,"job.prepare",w,{"purpose":"extract"})["job"]
    check("extract task claimed",bool(job),True)
    complete = {"op_id":"finish-meal","job_id":job["job_id"],"output":{"proposals":[proposal()]}}
    first = rpc(service,"job.complete",w,complete)
    repeated = rpc(service,"job.complete",w,complete)
    check("duplicate completion", repeated, first)
    rows = service.store.scan_active(CTX,None,10)["rows"]
    check("single meal",len(rows),1)
    return rows[0]


def venue():
    with TemporaryDirectory() as folder:
        clock = [0]
        with opened(folder,lambda:day(clock[0])) as service:
            commit(service.store,[("policies","current",S["policy"])])
            m = extract_meal(service)
            clock[0] = 45
            c, prepared = turn(service,"上次那碗汤太咸，那家店叫什么？")
            query = rpc(service,"memory.query",c,{"user_event_ref":"s007/130","query":S["query_example"]})
            public = [*prepared["public_items"],*query["public_items"]]
            check("venue name in public items",any("松桥面馆" in v["text"] for v in public),True)
            return {"memory_id":m["memory_id"],"public_items":public,"day":45,
                    "source":m.get("evidence_refs",m["source"]),"model":"fixed synthetic response"}


def alias():
    from persona_memory.store.api import open_store
    with open_store(":memory:") as store:
        seed(store,[dict(S["memory"],entity_aliases={"松桥面馆":["薄荷"]})])
        rows = store.active_candidates(CTX,{"entities":["薄荷"]},day(45))
        ids = [r["memory"]["memory_id"] for r in rows]
        return check("two-character alias only",ids,["m0072"])


def persist_capacity():
    clock = [0]
    moves = []
    with TemporaryDirectory() as folder:
        for d in (0,30,60):
            clock[0] = d
            with opened(folder,lambda:day(clock[0])) as service:
                if not d:
                    seed(service.store,fresh_rows())
                c = dict(CTX,origin="worker",turn_id=f"maint-{d}")
                run = rpc(service,"maintenance.run",c,{"reason":"capacity"})
                n = len(service.store.scan_active(CTX,None,100)["rows"])
                obs = {k:run[k] for k in ("moved","pressure_pending")}
                obs["active"] = n
                exp = {"moved": 4 if d == 60 else 0, "pressure_pending":d < 60,"active":9 if d == 60 else 13}
                moves.append(check(f"day{d} after reopen",obs,exp))
    return moves


def denied():
    outputs = []
    for archived in (False,True):
        with TemporaryDirectory() as folder, opened(folder,lambda:day(45)) as service:
            canary = S["isolation"]["archive_only_canary"]
            target = dict(S["memory"],storage="archived",body=canary,archived_at=day(44))
            seed(service.store,[target] if archived else [])
            c, prep = turn(service,"那碗汤太咸的店叫什么？")
            query = rpc(service,"memory.query",c,{"user_event_ref":"s007/130","query":S["query_example"]})
            outputs.append({"prepare":prep,"query":query})
    check("normal client cannot observe archive state",outputs[1],outputs[0])
    check("no canary in returned object",S["isolation"]["archive_only_canary"] in json.dumps(outputs),False)
    return {"equal":True,"archived_query":outputs[1]["query"],"control_query":outputs[0]["query"]}


def stale():
    from persona_memory.store.api import open_store
    m = S["memory"]
    with open_store(":memory:") as store:
        receipt = seed(store,[m])
        commit(store,[("memories",m["memory_id"],dict(m,status="revoked"))],op="revoke")
        try:
            observed = commit(store,[("memories",m["memory_id"],m)],epoch=receipt["epoch"],op="stale-write")
        except ValueError as exc:
            observed = getattr(exc,"code",str(exc))
        check("stale post-revoke",observed,"conflict")
        rows = store.active_candidates(CTX,S["query_example"],day(45))
        check("cannot find revoked item",rows,[])
        return {"stale":observed,"visible":rows}


def duplicate():
    with TemporaryDirectory() as folder, opened(folder,lambda:day(0)) as service:
        commit(service.store,[("policies","current",S["policy"])])
        meal = extract_meal(service)
        c, _ = turn(service,"请把松桥面馆的那次经历置顶。")
        rpc(service,"memory.query",c,{"user_event_ref":"s007/130","query":S["query_example"]})
        a = {"op_id":"pin-meal","user_event_ref":"s007/130","action":"pin","target_hint":"松桥面馆"}
        pin = rpc(service,"memory.action",c,a)
        check("pin ready",pin["state"],"ready")
        check("retried pin",rpc(service,"memory.action",c,a),pin)
        new,_ = turn(service,"嗯。",ref="s007/131")
        reply = rpc(service,"memory.action",new,dict(a,op_id="weak",user_event_ref="s007/131",action="confirm"),False)
        rows = service.store.scan_active(CTX,None,10)["rows"]
        check("n after pin/query/weak confirmation",
              [(r["memory_id"],r["confirmations_after_creation"]) for r in rows],[(meal["memory_id"],0)])
        return {"count":len(rows),"n":rows[0]["confirmations_after_creation"],"weak_response":reply}


def append(service, ref, text):
    c, prep = turn(service,text,ref=ref)
    rpc(service,"turn.append",c,{"user_event_ref":ref,"op_id":"append-"+ref,"user_text":text,
            "assistant_event_ref":ref+"-assistant","assistant_text":"好的。","completed_at":day(0)})
    return c, prep


def restore_idempotent():
    with TemporaryDirectory() as folder:
        clock = [0]
        with opened(folder,lambda:day(clock[0])) as service:
            src = S["evidence"][0]
            append(service,src["ref"],src["text"])
            archived = dict(S["memory"],storage="archived",archived_at=day(45),
                            score=S["score_cases"][1],evidence_refs=[src["ref"]])
            commit(service.store,[("memories","m0072",archived)],op="archived-fixture")
            clock[0] = 46
            c,_ = turn(service,"请深度回忆「松桥面馆」那次汤太咸的经历，那家店叫什么？",ref="e-recall")
            tx = rpc(service,"session.transition",c,{"user_event_ref":"e-recall","op_id":"deep",
                           "intent":"recall_once","target_hint":"松桥面馆"})
            check("one-time grant",tx["state"],"recall_once")
            recall = rpc(service,"recall.prepare",c,{"user_event_ref":"e-recall","query":S["query_example"]})["job"]
            check("positive scoped retrieval",recall["source_refs"],["m0072"])
            rpc(service,"recall.complete",c,{"op_id":"end","job_id":recall["job_id"],"output":S["isolation"]["approved_answer"]})
            check("deep read alone",service.store.get_records(CTX,["m0072"]),[])
            c,_ = turn(service,"把松桥面馆那次经历从存封恢复到活跃记忆。",ref="e-restore")
            restore = {"action":"restore","op_id":"restore","user_event_ref":"e-restore","target_hint":"松桥面馆"}
            r = rpc(service,"memory.action",c,restore)
            check("restored",r["state"],"ready")
            before = service.store.get_records(CTX,["m0072"])[0]
            check("n on restore",before["confirmations_after_creation"],0)
            check("restore time matches virtual clock",before["last_manual_restore_at"],day(46))
            clock[0] = 48
            check("restore retry receipt",rpc(service,"memory.action",c,restore),r)
            after = service.store.get_records(CTX,["m0072"])[0]
            check("unchanged on restore retry",after,before)
            c,_ = turn(service,"就是松桥面馆，那次汤真的太咸。",ref="e-confirm")
            confirm = {"action":"confirm","op_id":"confirm","user_event_ref":"e-confirm","target_hint":"松桥面馆"}
            result = rpc(service,"memory.action",c,confirm)
            check("confirm ready",result["state"],"ready")
            check("idempotent confirmation",rpc(service,"memory.action",c,confirm),result)
            final = service.store.get_records(CTX,["m0072"])
            check("id and n",[(v["memory_id"],v["confirmations_after_creation"]) for v in final],[("m0072",1)])
            return {"deep_sources":recall["source_refs"],"id":"m0072","restore_at":after["last_manual_restore_at"],
                    "replayed_at":day(48),"n":final[0]["confirmations_after_creation"]}


def revoke_service():
    with TemporaryDirectory() as folder, opened(folder,lambda:day(0)) as service:
        name = "小松"
        c,_ = append(service,"old-name","以后叫我小松。")
        attr = {"subject":"user","key":"nickname","value":name,"polarity":"affirmed","evidence":"old-name"}
        m = dict(S["memory"],memory_id="nick",body="使用小松这个昵称。",entities=[name],attributes=[attr],
                 kind="agreement",agreement_mode="standing",topics=[],source_refs=["old-name"],
                 score={"tier":"P0","raw":93.0,"display":93,"archive_candidate":False})
        entry = {"entry_id":"e-nick","text":m["body"],"scope":"every_turn","source_refs":["old-name"],
                 "memory_ids":["nick"],"memory_revisions":{"nick":1},"topics":[]}
        commit(service.store,[("memories","nick",m),("profiles","current",{"entries":[entry]})],op="nick-fixture")
        worker = dict(c,origin="worker")
        held = rpc(service,"job.prepare",worker,{"purpose":"extract"})["job"]
        check("delayed job exists",bool(held),True)
        withdraw,prep = turn(service,S["growth"]["revoke"],ref="revoke")
        check("nickname exists before withdrawal",name in prep["profile_text"],True)
        change = rpc(service,"memory.action",withdraw,{"user_event_ref":"revoke","action":"revoke",
                     "op_id":"revoke-nick","target_hint":name})
        check("committed revoke",change["state"],"ready")
        _, first = turn(service,"早上好。",ref="post-1",session="new-one")
        check("immediate new session after revoke",name in json.dumps(first,ensure_ascii=False),False)
        stale = rpc(service,"job.complete",worker,{"op_id":"release","job_id":held["job_id"],
                    "output":{"proposals":[]}},False)
        check("stale job rejected",stale.get("error",{}).get("code"),"conflict")
        _, second = turn(service,"你好。",ref="post-2",session="new-two")
        check("new session after releasing old job",name in json.dumps(second,ensure_ascii=False),False)
        return {"before":prep["profile_text"],"after":first["profile_text"],"stale":stale["error"]["code"],
                "after_stale":second["profile_text"],"scope":"service request preparation only"}


def publish_recovery():
    from persona_memory.store.api import open_store
    from persona_memory.workspaces import api
    from unittest.mock import patch
    with TemporaryDirectory() as folder:
        root = Path(folder)/"files"
        db = Path(folder)/"data.db"
        role = root/"角色资料"/CTX["role_id"]
        def publish_one(store, job):
            receipt = api.publish(job,store.snapshot_for_export(job),root)
            store.ack_export(dict(receipt,lease_token=job["lease_token"]))
            return receipt
        def stop(stage):
            if stage=="after_replace":
                raise InterruptedError(stage)
        m = dict(S["memory"],score=S["score_cases"][0])
        edit = "人工附记：虚构的橘色伞。".encode()
        with open_store(db) as store:
            commit(store,[("memories","m0072",m)],exports=["m0072"])
            original = publish_one(store,store.lease_exports("role-a",1)[0])["relative_path"]
            (role/original).write_bytes(edit)
            archived = dict(m,storage="archived",archived_at=day(45),score=S["score_cases"][1],archive_reason="容量整理")
            commit(store,[("memories","m0072",archived)],op="archive",exports=["m0072"])
            job = store.lease_exports("role-a",1)[0]
            try:
                with patch.object(api,"_checkpoint",stop):
                    publish_one(store,job)
            except InterruptedError:
                pass
            check("both paths at cut",len(list(role.rglob("m0072.md"))),2)
            check("db immediately archived",store.get_records(CTX,["m0072"]),[])
        with open_store(db) as restarted:
            again = restarted.lease_exports("role-a",1)[0]
            check("same pending job",again["job_id"],job["job_id"])
            published = publish_one(restarted,again)
            check("recovered original edit",published["result"],"conflict")
            bodies = [p.relative_to(role).as_posix() for p in role.rglob("m0072.md")]
            check("single archived body",bodies,["存封记忆/条目/2027-01/经历/m0072.md"])
            check("restored file content","松桥面馆" in (role/bodies[0]).read_text(encoding="utf-8"),True)
            copies = [p.relative_to(root).as_posix() for p in root.rglob("*") if p.is_file() and p.read_bytes()==edit]
            check("recoverable user edit",bool(copies),True)
            zones = sorted(p.name for p in role.iterdir() if p.is_dir())
            check("six zones",zones,sorted(["人设","临时记忆","长期记忆","存封记忆","潜意识","最高意志"]))
            check("drained",restarted.lease_exports("role-a",1),[])
            return {"current_body":bodies,"edit_backup":copies,"zones":zones,"old_active_db_rows":0}


def habit():
    result = {}
    for scenario in ("stable","limited","duplicate"):
        lines = S["growth"]["time_limited_feedback" if scenario=="limited" else "stable_feedback"]
        with TemporaryDirectory() as folder, opened(folder,lambda:day(0)) as service:
            refs = []
            for i,text in enumerate(lines if scenario!="duplicate" else [lines[0]]):
                ref = f"h-{i}"
                c,_ = append(service,ref,text)
                refs.append(ref)
                if scenario=="duplicate":
                    duplicate=rpc(service,"turn.append",c,{"user_event_ref":ref,"op_id":"append-"+ref,
                        "user_text":text,"assistant_event_ref":ref+"-assistant","assistant_text":"好的。",
                        "completed_at":day(0)})
                    check("same completed turn",duplicate["duplicate"],True)
            worker = dict(c,origin="worker")
            job = rpc(service,"job.prepare",worker,{"purpose":"profile","profile_kind":"habit"})["job"]
            if scenario=="duplicate":
                result[scenario] = check("same source replay insufficient for habit",job,None)
                continue
            text = "先讲具体例子。" if scenario=="stable" else "总是说得简短。"
            out = {"evidence_refs":refs,"fields":{"scope":"habit","text":text}}
            r = rpc(service,"job.complete",worker,{"job_id":job["job_id"],"op_id":"complete","output":out},False)
            _, fresh = turn(service,"你好。",ref="fresh",session="new-habit")
            check(scenario+" decision",r["ok"],scenario=="stable")
            check(scenario+" published profile",text in fresh["profile_text"],scenario=="stable")
            result[scenario] = {"accepted":r["ok"],"new_profile":fresh["profile_text"]}
    return result


def clarify():
    result = {}
    for expire in (True,False):
        clock = [0]
        with TemporaryDirectory() as folder, opened(folder,lambda:day(clock[0])) as service:
            memories = []
            for key,name in [("oak","橡树学舍"),("snow","雪木凉亭")]:
                memories.append(dict(S["memory"],memory_id=key,entities=[name],body="我去过"+name+"。",
                                     attributes=[dict(S["memory"]["attributes"][0],value=name)]))
            seed(service.store,memories)
            text = "把那个记牢。"
            c,_ = turn(service,text,ref="ambiguous")
            p = rpc(service,"memory.action",c,{"user_event_ref":"ambiguous","action":"pin","op_id":"pin",
                                             "target_hint":None})
            check("pending on ambiguous reference",p["state"],"pending")
            key = p["question_ref"]
            def status():
                return service.store.role_snapshot(c)["clarifications"][key]["status"]
            check("no visible receipt yet",status(),"pending")
            if expire:
                clock[0] = 7
                rpc(service,"maintenance.run",dict(c,origin="worker"),{"reason":"timer"})
                result["day7"] = check("expired exactly on day 7",status(),"expired")
                continue
            # Host shows the actual neutral question and delivers its public event ID.
            rpc(service,"turn.append",c,{"op_id":"ask","user_event_ref":"ambiguous","user_text":text,
                "assistant_event_ref":"visible-1","assistant_text":p["question"],"completed_at":day(0)})
            rpc(service,"clarification.presented",c,{"op_id":"receipt","question_ref":key,"visible_event_ref":"visible-1"})
            check("visible receipt",status(),"asked")
            reply = "我说的是雪木凉亭。"
            c,_ = append(service,"choice",reply)
            worker = dict(c,origin="worker")
            job = rpc(service,"job.prepare",worker,{"purpose":"clarify"})["job"]
            check("bound reply gives worker a job",bool(job),True)
            out = {"proposals":[{"action":"resolve","target_id":"snow","expected_revision":1,
                    "fields":{},"evidence_refs":["choice"],"quotes":[{"ref":"choice","quote":reply}],
                    "reason":"真实用户答复唯一指向该虚构地点。"}]}
            rpc(service,"job.complete",worker,{"op_id":"resolve","job_id":job["job_id"],"output":out})
            rows = sorted((m["memory_id"],m["pinned"],m["confirmations_after_creation"])
                          for m in service.store.get_records(CTX,["oak","snow"]))
            check("resolved pin, n unchanged",rows,[("oak",False,0),("snow",True,0)])
            result["after_answer"] = check("question closed",status(),"answered")
            result["records"] = rows
    return result
