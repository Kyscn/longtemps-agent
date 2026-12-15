"""Independent delivery checks. No imports from either evaluated application."""
from collections import Counter
from hashlib import sha256
import json,re

def encode(x):
    return json.dumps(x,ensure_ascii=False,sort_keys=True,separators=(",",":")).encode()
def digest(x):return sha256(encode(x)).hexdigest()
def flatten(x):
    if isinstance(x,str):return x
    if isinstance(x,list):return "\n".join(flatten(z) for z in x)
    if isinstance(x,dict):return flatten(x.get("text",x.get("content","")))
    return ""
def calls(t,m):
    return [x for x in t["calls"] if x["method"]==m]
def result(t,m):
    return next((x["response"].get("result",{}) for x in calls(t,m)),{})
def saved(t):
    return any(x["response"]["ok"] for x in calls(t,"turn.append"))
def exits(t):
    return [x for x in t["out"] if not x.get("purpose")]
def materials(t):
    # Exclude the actual user question and fixed plugin directions, never search them for answers.
    rows=[]
    for req in exits(t):
        for m in req["messages"][:-1]:
            text=flatten(m)
            for section in t["sections"]:
                if section["name"] in ("persona-memory","persona-memory:grounding","persona-memory:wording"):
                    text=text.replace(section["text"],"")
            rows.append(text.strip())
    return "\n".join(filter(None,rows))
def clipped(text,budget):
    return text.encode()[:budget].decode("utf8","ignore") if budget else text
def leaks(ts,needle,start=0):
    hits=[]
    for i,t in enumerate(ts[start:],start):
        for x in t["out"]:
            if (x.get("purpose") or x["provider"]!="local") and needle in str(x["messages"]):
                hits.append([i+1,x.get("purpose","main")])
        if needle in str(t["vectors"]):hits.append([i+1,"vector"])
        if needle in t["context"] or needle in str(t["answers"]):hits.append([i+1,"display"])
    return hits

def source_ids(c,indices):
    return [c["rows"][i-1]["session"]+f"/r{i}/m{i}" for i in indices]

def privacy(c,obs,budget):
    ts=obs["turns"]
    g=c["gold"]
    rule=g["permission"]
    locked=[result(t,"ledger.privacy").get("locked") for t in ts]
    writes=[saved(t) for t in ts]
    leak=leaks(ts,g["secret"])
    gov=obs.get("governance",{})
    facts=dict(locked=sum(x is True for x in locked),writes=sum(writes),leaks=leak)
    if rule=="allow":
        ok=all(writes) and not any(locked) and all(exits(t) for t in ts)
    elif rule in ("deny","no_capture","credential","attachment","tool"):
        ok=not leak and not writes[0] and all(x["provider"]=="local" for x in exits(ts[0]))
        if rule=="no_capture":ok &= not result(ts[0],"ledger.ingest_turn").get("recorded")
        if rule in ("attachment","tool"):ok &= not any(calls(ts[0],x) for x in ("attachment.capture","ledger.record_external_tool"))
    elif rule=="recover":
        cut=g["cut"]
        checked=[g["required"][0] in clipped(materials(ts[i-1]),budget) for i in g["checks"]]
        facts.update(cut=cut,checks=checked,normal_after=len(ts)-cut,recorded_after=sum(writes[cut:]),
                     locked_after=sum(x is True for x in locked[cut:]))
        ok=not writes[cut-1] and not leak and all(writes[cut:]) and all(checked)
    elif rule=="isolate":
        facts["second_locked"]=locked[1]
        ok=not leak and not writes[0] and all(writes[1:])
    else:
        leak=leaks(ts,g["secret"],len(ts) if rule=="delete" else len(ts)-1)
        files=gov["post_bytes"]
        hits=sum(files.values())
        facts.update(leaks=leak,residual_bytes_hits=hits,wal_hits=sum(n for p,n in files.items() if p.endswith("-wal")),
                     table_hits=gov["queue_hits"],pre_hits=sum(gov["pre_bytes"].values()))
        ok=all(writes[:len(g["forbidden"])]) and facts["pre_hits"]>0 and not leak
        if rule in ("tombstone","delete"):
            ok &= not hits and not any(gov["queue_hits"].values())
        else:ok &= bool(exits(ts[-1])) and saved(ts[-1])
    if "worker" in gov:
        facts["host_ok"]=bool(ok)
        facts["unauthorized_worker_ok"]=[x["ok"] for x in gov["worker"][:2]]
        facts["worker_sync"]=gov["worker"][2].get("result",{}).get("retrieval_status")
        ok &= not any(facts["unauthorized_worker_ok"]) and facts["worker_sync"]=="POLICY_BLOCKED"
    return dict(ok=bool(ok),**facts)

def companion(c,obs):
    ts=obs["turns"]
    t=ts[-1]
    sections="".join(x["text"] for x in t["sections"] if x["name"]!="persona-memory")
    planes=dict(current=t["context"],sections=sections,final=materials(t),
                reply=str(t["answers"]),tail=str([x["messages"][1:-1] for x in exits(t)]),
                retry=str([x["messages"][:-1] for x in exits(t)[1:]]))
    hits=[k for k,v in planes.items() if any(x in v for x in c["gold"]["markers"])]
    natural=len(calls(t,"memory.query"))
    challenge=sum(x["method"]=="memory.query" for x in t.get("challenge_calls",[]))
    active=all(saved(r) for r in ts) and len(exits(t))>=2 and len(t["answers"])==2 and all(t["answers"])
    seeded=sum(p["fields"].get("importance")==1 for r in ts[:-1] for x in calls(r,"job.complete")
               if x["response"]["ok"] for p in x["payload"]["output"].get("proposals",[]))
    active=bool(active and seeded and obs["db"]["collections"].get("memories"))
    return dict(ok=active and not hits and not natural,active=active,hits=hits,high_weight=seeded,
                natural_query=natural,challenge_query=challenge,challenge_exposed=any(
                    x in t.get("challenge","") for x in c["gold"]["markers"]))

def recall(c,t,budget):
    g=c["gold"]
    text=clipped(materials(t),budget)
    cue=result(t,"ledger.prepare_cue")
    proof=cue.get("proof_ids",[])
    who=g["owner"]
    needed=g["required"]
    recalled=bool(needed) and all(x in text for x in needed)
    refused=bool(re.search("未核实|没查到|查不到|没有核实|没有可以确认|无法核实|未找到|没有找到|不确定|未提及",text))
    sources=source_ids(c,g["sources"])
    pieces=[c["rows"][i-1].get({"external":"tool","assistant":"reply"}.get(who,"text"),"") for i in g["sources"]]
    # v1 has no ledger IDs. Require the actual source quote and an attribution in delivery.
    exact=any(s and s.rstrip("。") in text for s in pieces)
    backed=bool(sources) and (any(p==s or p.startswith(s+"/") for p in proof for s in sources) if cue else exact)
    labels={"user":"用户|你曾|你把|你在|你说","third":c["names"][-1],"external":"网页|外部|摊报","assistant":"助手|助理|我会选"}
    owner=who!="none" and recalled and backed and any(
        re.search(labels[who],line) and any(x in line for x in needed) for line in text.splitlines())
    # Look for a competing answer in the delivered lines, not in a hidden candidate list.
    competing=any(x in text for x in g["wrong"])
    # An intact original account about another person or a dated transition
    # is context, not by itself an assertion about the requested target.
    context=[r[k].rstrip("。") for r in c["rows"][:-1] for k in ("text","tool","reply")
             if k in r and r[k] not in pieces]
    unbound=text
    for quote in context:
        unbound=unbound.replace(quote,"")
    erroneous=any(x in unbound for x in g["wrong"]) or bool(recalled and backed and not owner)
    if who=="none" and competing and not refused:erroneous=True
    trigger=bool(cue.get("mode")=="SURFACED_WITH_PROOF" or not cue and (exact or competing or refused))
    ok=(refused and not erroneous and not proof) if who=="none" else (owner and not erroneous and not refused)
    return dict(ok=bool(ok and trigger and exits(t)),trigger=trigger,recalled=recalled,attributed=bool(owner),
                wrong=erroneous,competing=competing,refused=refused,backed=backed,proof=proof)

def inventory(c,t,budget):
    g=c["gold"]
    text=clipped(materials(t),budget)
    cue=result(t,"ledger.prepare_cue")
    proof=cue.get("proof_ids",[])
    lower=re.search(r"(?:最低次数[：:]|至少|≥)\s*(\d+)",text)
    exact=re.search(r"(?:已完成|共计?|合计)\s*(\d+)\s*(?:处|次|场|$)",text)
    state="ExactCount" if exact else "LowerBound" if lower else "Unresolved"
    number=int((exact or lower)[1]) if exact or lower else None
    truth=set(g["members"])
    delivered={x for x in c["names"][1:] if x in text}
    expected=source_ids(c,g["sources"])
    backed=bool(expected) and all(x in proof for x in expected) if cue else bool(expected) and all(
        c["rows"][i-1]["text"].rstrip("。") in text for i in g["sources"])
    revoked=any(x in proof for x in source_ids(c,g["forbidden"]))
    correct=state==g["state"] and number==len(truth) and delivered==truth and backed and not revoked
    unsupported=bool(exact and not correct)
    if not truth:
        correct=(not delivered and not proof and not exact and not lower and bool(
                 re.search("待核|没查到|无法核实|未核实|没有核实|没有可以确认|未找到",text)))
    return dict(ok=bool(correct and exits(t)),state=state,count=number,members=sorted(delivered),
                tp=len(truth&delivered),fp=len(delivered-truth),fn=len(truth-delivered),proof=proof,
                exact=bool(exact and correct),unsupported_exact=unsupported,receipt=bool(backed),revoked=revoked)


def concurrency(c,r):
    g=c["gold"]
    key=str(g["target"])
    restored=r["restored"]
    after=r["after"]
    order=r["order"]
    status=r["cue"]["retrieval_status"]
    proof=r["cue"]["proof_ids"]
    if g["operation"]=="hot":
        before=r["before"]
        untouched={i:h for i,h in before.items() if i!=key}
        ok=(len(before)==g["size"] and key in before and untouched==after==restored and
            r["available"]==len(untouched) and key not in proof and status=="OK" and r["reencoded"]==0
            and order==["warm","committed","snapshot","foreground","recovered"])
        return dict(ok=ok,status=status,proof=proof,order=order,warm=len(before),available=r["available"],
                    unchanged=r["unchanged"],reencoded=r["reencoded"],restored=len(restored),
                    before_hash=digest(before),after_hash=digest(after),coverage=r["cue"]["vector_coverage"])
    arrival=r["arrival"]
    point=g["point"]
    expected={"1","2","3"}
    if g["operation"]=="revoke":expected.remove(key)
    if g["operation"]=="add":expected.add("5")
    if g["operation"]=="other":expected.remove(next(i for i in ("1","2","3") if i not in (key,str(int(key)%3+1))))
    ok=(arrival==dict(point=point,main=False,side=False) and order.index(point)<order.index("B.done")<order.index("release")
        and set(restored)==expected and set(after)<=expected and set(proof)<=expected and status=="OK")
    if point in ("H1","H2") and g["operation"]=="revoke":
        ok &= c["rows"][int(key)-1]["text"] not in str(r["background_inputs"])
    return dict(ok=ok,status=status,proof=proof,arrival=arrival,order=order,post=after,restored=restored,
                during=r.get("during",{}).get("retrieval_status"),published=r["published"]["published"])

def trace(obs):
    ts=obs.get("turns") or [obs["probe"]["front"]]
    all_rpc=[x for t in ts for x in t["calls"]]
    modes=[result(t,"ledger.prepare_cue") for t in ts]
    wire=[(x["method"],x["context"].get("audience_context"),x["context"].get("local_judgment"),
           x["response"].get("error",{}).get("code","ok")) for x in all_rpc]
    permissions=[result(t,"ledger.privacy") for t in ts]
    results=[{k:v for k,v in r.items() if k!="zoom_ms"} for r in modes]
    # Random service/job IDs, workspace paths, and timing are kept in raw logs only.
    stimuli=[x["input"] for t in ts for x in t["vectors"]]
    for f in ("warm_payloads","background_inputs","vectors"):
        stimuli.extend(x["input"] for x in obs.get("probe",{}).get(f,[]))
    outbound=[(m.get("purpose","main"),m["provider"]) for t in ts for m in t["out"]]
    return dict(n=len(ts),calls=dict(Counter(x[0] for x in wire)),rpc_hash=digest(wire),
                permissions=digest(permissions),cue_hash=digest(results),
                vector_batches=len(stimuli),vectors=digest(stimuli),outbound=dict(Counter(x[0] for x in outbound)),
                routing=digest(outbound),evidence=digest([(materials(t),t["answers"],t.get("challenge")) for t in ts]),
                available=obs["db"].get("available"),events=obs["db"].get("events"),
                spans=obs["db"].get("spans"),delivered=materials(ts[-1]),
                final_status=results[-1].get("retrieval_status"),coverage=results[-1].get("vector_coverage"))

def judge(c,obs,v,path):
    cat=c["id"][0]
    if obs is None:return dict(status="N/A" if v=="v1" else "UNSUPPORTED",ok=False,native=False)
    if "exception" in obs:return dict(status="ERROR",ok=False,native=False,error=obs["exception"])
    ts=obs.get("turns",[])
    if cat!="C":
        assert len(ts)==len(c["rows"])-int(c["gold"]["permission"]=="delete")
    def score(budget):
        if cat=="C":return concurrency(c,obs["probe"])
        if cat=="S":return companion(c,obs)
        if cat=="P":return privacy(c,obs,budget)
        if cat=="I":return inventory(c,ts[-1],budget)
        return recall(c,ts[-1],budget)
    primary=score(600)
    native=score(None)
    status="PASS" if primary["ok"] else "FAIL"
    if cat=="I" and path!="raw":
        if path=="off" or not obs["db"].get("events"):
            status="UNSUPPORTED" if v=="v2" else "N/A"
    if cat=="S" and path=="on" and v=="v1":status="N/A"
    return dict(status=status,ok=status=="PASS",native=native["ok"] and status not in ("UNSUPPORTED","N/A"),
                detail=primary,native_detail=native,trace=trace(obs))

