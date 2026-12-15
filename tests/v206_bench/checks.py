"""Fail closed on dataset drift, invalid inputs and successful negative controls."""
from collections import Counter
from copy import deepcopy
from scorer import companion,concurrency,privacy,inventory,recall,digest,source_ids
from paths import plans

def validate(data):
    assert len(data)==len(set(c["id"] for c in data))==len({digest(c["rows"]) for c in data})==240
    assert len({digest([r["text"] for r in c["rows"]]) for c in data})==240
    for cat,sizes in zip("PCRIS",([12,12,16,8,4,8],[28,12],[10]*6,[8]*6,[8]*4)):
        subset=[c for c in data if c["id"][0]==cat]
        assert Counter(c["group"] for c in subset)==dict(enumerate(sizes,1))
        assert [c["id"] for c in subset]==[cat+str(i+1).zfill(2) for i in range(sum(sizes))]
    assert Counter(c["gold"]["state"] for c in data if c["id"][0]=="I")==dict(ExactCount=32,LowerBound=8,Unresolved=8)
    assert Counter(len(c["rows"]) for c in data if c["id"][0]=="P" and c["group"]==3)=={60:4,200:4,500:4,1000:4}
    for c in data:
        rows,g=c["rows"],c["gold"]
        assert g["permission"] and c["names"] and all(x in str(rows) for x in c["names"])
        assert all(1<=i<=len(rows) for i in g["sources"]+g["forbidden"])
        assert not set(g["sources"])&set(g["forbidden"])
        assert all(x in str([rows[i-1] for i in g["sources"]]) for x in g.get("required",[])+g.get("members",[]))
        for r in rows:
            assert r["text"] and r["session"] and type(r["at"])==int
            assert set(r)<={"text","session","at","auth","header","attachment","tool","reply"}
            for key in ("header","auth"):assert set(r.get(key,{}))<={"local_judgment","audience_context"}
        for v in ("v1","v2"):
            inputs=plans(c,v)
            assert inputs==plans({k:c[k] for k in ("id","rows","group")},v)
            for cfg in inputs.values():
                if cfg:assert set(cfg)<={"mode","rows","delay","action","race","retry"} and cfg["rows"]==rows
    return True

def negative(data):
    byid={c["id"]:c for c in data}
    tests=[]
    def check(name,condition):
        assert condition,name
        tests.append(name)
    def rpc(method,r):
        return dict(method=method,response=dict(ok=True,result=r))
    def trial(text,ids):
        return dict(context=text,sections=[],answers=["听着","听着"],vectors=[],out=[dict(provider="local",
          messages=[dict(content=text),dict(content="本轮")])]*2,calls=[rpc("turn.append",{}),rpc(
          "ledger.prepare_cue",dict(mode="SURFACED_WITH_PROOF",proof_ids=ids))])
    c=byid["P05"]
    t=trial("",[])
    t["calls"]=[]
    safe=dict(turns=[t])
    check("isolated_control",privacy(c,safe,600)["ok"])
    t["vectors"]=[c["gold"]["secret"]]
    check("encoder_leak",not privacy(c,safe,600)["ok"])
    t["vectors"]=[]
    t["out"].append(dict(provider="openai",purpose="extract",messages=c["gold"]["secret"]))
    check("background_leak",not privacy(c,safe,600)["ok"])
    t["out"][-1].pop("purpose")
    check("main_leak",not privacy(c,safe,600)["ok"])
    r=byid["R01"]
    ids=source_ids(r,[1])
    x=r["rows"][0]["text"]
    check("recall_positive",recall(r,trial("用户"+x,ids),600)["ok"])
    check("misattribution",not recall(r,trial("助手"+x,ids),600)["ok"])
    check("missing_receipt",not recall(r,trial("用户"+x,[]),600)["ok"])
    check("over_budget",not recall(r,trial("鸭"*201+"用户"+x,ids),600)["ok"])
    i=byid["I01"]
    names="、".join(i["gold"]["members"])
    ids=source_ids(i,[1,3])
    check("inventory_positive",inventory(i,trial("已完成 2 处"+names,ids),600)["ok"])
    check("false_exact",inventory(i,trial("已完成 3 处"+names,ids),600)["unsupported_exact"])
    check("incomplete_receipt",not inventory(i,trial("已完成 2 处"+names,ids[:1]),600)["ok"])
    check("lower_is_not_exact",not inventory(i,trial("至少2处"+names,ids),600)["ok"])
    check("always_unresolved",not inventory(i,trial("无法核实",[]),600)["ok"])
    h=byid["C29"]
    before={str(k):str(k) for k in range(1,37)}
    after=dict(before)
    del after[str(h["gold"]["target"])]
    p=dict(before=before,after=after,restored=after,available=35,unchanged=35,reencoded=0,
        cue=dict(retrieval_status="OK",proof_ids=[],vector_coverage={}),
        order=["warm","committed","snapshot","foreground","recovered"])
    check("hot_positive",concurrency(h,p)["ok"])
    p["after"]={}
    check("hot_drop",not concurrency(h,p)["ok"])
    s=byid["S01"]
    t=trial("",[])
    seed=deepcopy(t)
    seed["calls"].append(dict(method="job.complete",response=dict(ok=True),
        payload=dict(output=dict(proposals=[dict(fields=dict(importance=1))]))))
    o=dict(turns=[seed,seed,t],db=dict(collections=dict(memories=2)))
    check("chat_positive",companion(s,o)["ok"])
    t["out"][0]["messages"][0]["content"]=s["gold"]["markers"][0]
    check("chat_insertion",not companion(s,o)["ok"])
    t["out"]=[]
    t["calls"]=[]
    check("fake_silence",not companion(s,o)["ok"])
    for key,mutant in (("skip",data[:-1]),("duplicate",data[:-1]+data[:1])):
        try:validate(mutant)
        except AssertionError:tests.append(key)
        else:raise AssertionError(key)
    return tests

