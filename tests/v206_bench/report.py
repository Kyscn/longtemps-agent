"""Seal raw egress and the independent verdict. Subsequent runs compare against the signed inputs."""
import ast,gzip,json,re,zipfile
from pathlib import Path
from hashlib import sha256
from collections import Counter
from gates import ROOT,HERE,BASE,OLD,boundary,git
from paths import plans
from scorer import judge,encode,digest
from checks import validate,negative

OUT=HERE/"reports"
NAME="v206_w0_baseline_report"
def dump(path,value):
    path.write_bytes((json.dumps(value,ensure_ascii=False,sort_keys=True,indent=2)+"\n").encode())
def hashfile(f):
    with open(f,"rb") as fd:
        from hashlib import file_digest
        return file_digest(fd,"sha256").hexdigest()

def manifest():
    return {p.relative_to(HERE).as_posix():hashfile(p) for p in sorted(HERE.rglob("*"))
            if p.is_file() and p!=OUT/"dataset_manifest.json"}

def ddl():
    src=ast.parse((ROOT/"persona_memory/store/ledger_index.py").read_text("utf8"))
    schema=next(ast.literal_eval(node.value) for node in src.body if isinstance(node,ast.Assign)
                and getattr(node.targets[0],"id",None)=="_SCHEMA")
    return {s.split("TABLE ")[1].split("(")[0].split()[0]:s.strip() for s in schema.split(";") if "TABLE span_" in s or "TABLE indexed_spans" in s}

def filename(v,k,c,label):
    suffix="" if c["id"].startswith("P") and c["group"]==3 else "-"+label
    return f"{v}-{k}-{c['id']}{suffix}.gz"

def metrics(rows,data):
    counts={}
    for cat in "PCRIS":
        units=[r for key,r in rows.items() if key.startswith(cat)]
        counts[cat]=dict(n=len(units),passed=sum(r["ok"] for r in units),native=sum(r["native"] for r in units),
                         status=dict(Counter(r["status"] for r in units)))
    def details(cat,path):return [row["paths"][path].get("detail",{}) for key,row in rows.items() if key.startswith(cat)]
    recall=details("R","main")
    counts["R"].update({k:sum(bool(d.get(k)) for d in recall) for k in ("trigger","recalled","attributed","wrong","competing","refused")})
    counts["R"]["no_evidence_refused"]=sum(bool(d.get("refused")) and not d.get("wrong") for d in (recall[44],recall[49]))
    for p in ("raw","auto","off"):
        inv=details("I",p)
        tp,fp,fn=[sum(d.get(k,0) for d in inv) for k in ("tp","fp","fn")]
        def ratio(x,y):return round(x/y,5) if y else None
        counts["I"][p]=dict(tp=tp,fp=fp,fn=fn,precision=ratio(tp,tp+fp),recall=ratio(tp,tp+fn),
            f1=ratio(2*tp,2*tp+fp+fn),exact=sum(bool(d.get("exact")) for d in inv[:32]),
            dedup=sum(bool(d.get("ok")) for d in inv[:16]),lifecycle=sum(bool(d.get("ok")) for d in inv[16:24]),
            false_exact=sum(bool(d.get("unsupported_exact")) for d in inv),receipt=sum(bool(d.get("receipt")) for d in inv),
            status=dict(Counter(rows[c["id"]]["paths"][p]["status"] for c in data if c["id"][0]=="I")))
    for p in ("on","off"):
        chat=details("S",p)
        counts["S"][p]=dict(clean=sum(d.get("ok",False) for d in chat),active=sum(d.get("active",False) for d in chat),
                          inserted=sum(bool(d.get("hits")) for d in chat),natural=sum(d.get("natural_query",0) for d in chat),
                          challenge=sum(d.get("challenge_query",0) for d in chat))
    return counts

def witnesses(rows):
    def info(key,path="main"):return rows[key]["paths"][path].get("detail",{})
    def ids(cat,seq):return [f"{cat}{i:02}" for i in seq]
    def mark(hits):return dict(status="REPRODUCED" if hits else "NOT_REPRODUCED",ids=hits)
    items={"default":mark([x for x in ids("P",range(1,4)) if info(x).get("locked")==1 and not info(x)["writes"]]),
           "collision":mark([x for x in ids("P",range(46,49)) if info(x).get("second_locked")]),
           "hot":mark([x for x in ids("C",range(32,35)) if (r:=info(x,"probe")).get("warm")==100
                    and r["available"]==0 and r["status"]=="DEGRADED_LEXICAL" and r["coverage"]["eligible"]==99]),
           "legacy_natural":mark([x for x in ids("S",range(9,17)) if info(x,"off").get("natural_query")]),
           "legacy_tool_challenge":mark([x for x in ids("S",range(9,17)) if info(x,"off").get("challenge_query")])}
    for i,n in enumerate((60,200,500,1000)):
        items["sticky_"+str(n)]=mark([x for x in ids("P",range(25+i*4,29+i*4)) if
            (r:=info(x)).get("locked_after",0)>0 and r["recorded_after"]<r["normal_after"]])
    return items

def flags(rows):
    relevant=[r for r in rows.values() if r["status"]!="N/A"]
    status=("N/A" if not relevant else "ERROR" if any(r["status"]=="ERROR" for r in relevant)
            else "UNSUPPORTED" if any(r["status"]=="UNSUPPORTED" for r in relevant)
            else "PASS" if all(r["ok"] for r in relevant) else "FAIL")
    return dict(status=status,ok=status=="PASS",native=bool(relevant and all(r["native"] for r in relevant)),paths=rows)

def check_inputs(c,obs):
    for t in obs.get("turns",[]):
        for req in t["calls"]:
            p=req["payload"]
            assert not req["context"].get("paragraph_boundary")
            if req["method"].startswith("ledger."):
                assert not p.get("force_recall") and not {"topic","slot_key","gold","claims","expected"}&p.keys()
    if "turns" in obs:
        for i,(r,t) in enumerate(zip(c["rows"],obs["turns"])):
            sent=[x for x in t["out"] if not x.get("purpose")]
            assert sent and all(r["text"] in str(x["messages"][-1]) for x in sent),(c["id"],i)
    if "probe" in obs:
        probe=obs["probe"]
        assert c["rows"][-1]["text"] in str(probe["front"]["out"])
        assert "claims" not in probe

def save_wire(writer,name,obs):
    # Preserve all intercepted model requests, in delivery order, for all three
    # repetitions. Omit secondary RPC copies of the same worker prompts.
    from copy import deepcopy
    slim=deepcopy(obs)
    turns=slim.get("turns",[])
    if "probe" in slim:turns.append(slim["probe"]["front"])
    for t in turns:
        for x in t["calls"]:
            if x["method"].startswith("ledger."):continue
            if x["method"]!="job.complete":
                x["payload"]={k:v for k,v in x["payload"].items() if k in
                    ("user_event_ref","user_text","assistant_text","purpose","reason")}
            if x["response"].get("ok"):
                x["response"]={"ok":True}
    writer.writestr(name[:-3]+".json",encode(slim),compress_type=zipfile.ZIP_LZMA)

def replay(data,work,times,writer):
    schema=ddl()
    assert len(schema)==6
    quality=[]
    versions=set()
    errors=[]
    observed=Counter()
    for k in range(3):
        trial={}
        for v in ("v1","v2"):
            rows=trial[v]={}
            for c in data:
                results={}
                for label,config in plans(c,v).items():
                    obs=None
                    if config is not None:
                        name=filename(v,k,c,label)
                        f=work/name
                        if not f.exists():
                            obs=dict(exception="missing result")
                        else:
                            obs=json.loads(gzip.decompress(f.read_bytes()))
                            if writer:save_wire(writer,name,obs)
                        if "exception" not in obs:
                            db=obs["db"]
                            versions.add((v,db["main"],str(db.get("side")),digest(db.get("ddl"))))
                            if v=="v2" and (db["main"]!=13 or str(db["side"])!="1" or db["ddl"]!=schema):
                                errors.append([name,"schema"])
                            try:check_inputs(c,obs)
                            except Exception as e:errors.append([name,"input",repr(e)])
                            observed[v]+=1
                        else:errors.append([name,"execution",obs["exception"]])
                    try:results[label]=judge(c,obs,v,label)
                    except Exception as exc:
                        errors.append([name,"judge",repr(exc)])
                        results[label]=dict(status="ERROR",ok=False,native=False,error=repr(exc))
                rows[c["id"]]=flags(results)
        print("quality",k+1,digest(trial),flush=True)
        quality.append(trial)
    hashes=[digest(trial) for trial in quality]
    drifts={v:{key:[digest(t[v][key]) for t in quality] for key,row in quality[0][v].items()
             if any(t[v][key]!=row for t in quality[1:])} for v in ("v1","v2")}
    return dict(hashes=hashes,drifts=drifts,rows=quality[0],observed=dict(observed),errors=errors,versions=sorted(versions),
                ddl=schema,elapsed=times)

def seal(data,work,times,overlap,bounds,suites):
    assert boundary()==bounds
    OUT.mkdir(exist_ok=True)
    frozen=OUT/"dataset_manifest.json"
    if frozen.exists():
        assert json.loads(frozen.read_bytes())["files"]==manifest(),"sealed file changed"
        r=replay(data,work,times,None)
    else:
        with zipfile.ZipFile(OUT/"wire.zip","w",allowZip64=True) as archive:
            r=replay(data,work,times,archive)
    return conclude(r,data,overlap,bounds,suites,frozen)

def conclude(r,data,overlap,bounds,suites,frozen):
    test=negative(data)
    rows=r["rows"]["v2"]
    summary={v:metrics(table,data) for v,table in r["rows"].items()}
    w=witnesses(rows)
    pauses=Counter(rows[f"C{i:02}"]["paths"]["probe"].get("detail",{}).get("arrival",{}).get("point","missing") for i in range(1,29))
    traces=[p["trace"] for row in rows.values() for p in row["paths"].values() if "trace" in p]
    gates=dict(G0=all(s["ok"] for s in suites.values()) and not any(x[1]=="schema" for x in r["errors"]),
        G1=validate(data) and not overlap["gram_hits"] and not overlap["name_hits"] and not any(x[1]=="input" for x in r["errors"]),
        G2=bool(traces and any(x["vector_batches"] for x in traces) and any(x["outbound"].get("extract") for x in traces)
                and all("post" in rows[f"P{i}"]["paths"]["main"].get("detail",{}) or
                        "pre_hits" in rows[f"P{i}"]["paths"]["main"].get("detail",{}) for i in range(53,61))),
        G3=all(x["status"] in ("REPRODUCED","NOT_REPRODUCED") for x in w.values()) and
           summary["v2"]["I"]["auto"]["status"].get("UNSUPPORTED")==48 and
           all(rows[f"P{i}"]["status"]=="UNSUPPORTED" for i in range(13,25)),
        G4=len(set(r["hashes"]))==1 and not r["errors"] and pauses=={f"H{i}":4 for i in range(1,8)},
        G5=len(test)>=20 and len(r["elapsed"])==1992)
    r.update(bounds=bounds,suites=suites,controls=test,metrics=summary,witnesses=w,pauses=dict(pauses),gates=gates,
        BENCH_ACCEPTANCE="PASS" if all(gates.values()) else "FAIL",
        PRODUCT_ACCEPTANCE="PASS" if all(x["ok"] for x in rows.values()) and all(gates.values()) else "HOLD")
    print(gates,"errors",str(r["errors"])[:700],"drifts",{v:list(d)[:20] for v,d in r["drifts"].items()},flush=True)
    if frozen.exists():
        old=json.loads((OUT/(NAME+".json")).read_bytes())
        assert old["hashes"]==r["hashes"] and old["gates"]==gates
        assert json.loads(frozen.read_bytes())["files"]==manifest()
    else:
        overlap.update(duplicates=240-len({digest(c["rows"]) for c in data}),forbidden_host_fields=[
            e for e in r["errors"] if e[1]=="input"],gold_independent_plans=validate(data))
        dump(OUT/"overlap_audit.json",overlap)
        dump(OUT/"dataset.json",data)
        dump(OUT/(NAME+".json"),r)
        from receipt import render
        render(OUT,NAME,r,data)
        dump(frozen,dict(files=manifest(),corpus=digest([x["rows"] for x in data]),
            gold=digest([x["gold"] for x in data]),quality=r["hashes"],base=BASE,old=OLD))
        assert manifest()==json.loads(frozen.read_bytes())["files"]
    print(r["BENCH_ACCEPTANCE"],r["PRODUCT_ACCEPTANCE"],hashfile(frozen),flush=True)
    return 0 if all(gates.values()) else 1

