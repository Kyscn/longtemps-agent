"""Exercise actual final host outputs. The model emits one character at a time."""
from observe import run,result,materials,json

Q="我在青台做丙丁去了几处？"
POS="我在青台的南岸做完了丙丁。"
OTHER="我还在北岸做过丙丁。"
UNCLEAR="另有一处做过丙丁，地点没记清。"
DATE="5月1日我在青台的南岸做完了丙丁，编号RP-17，规格8毫米。"


def rows(lines,q=Q,reply="嗯。"):
    return [dict(text=text,at=1800000000+i*200,session="studio" if i<len(lines) else "out",
                 reply=reply if i==len(lines) else "嗯。") for i,text in enumerate([*lines,q])]


def bridge():
    out={}
    for mode,options in (("auto",{}),("structured",dict(structured=True)),("manual",dict(manual=True)),("stop",dict(stopAfter=1))):
        data=rows([POS,OTHER] if mode=="stop" else [POS])
        turns,db=run(data,"off" if mode=="manual" else "auto",**options)
        calls=[x for t in turns[:-1] for x in t["calls"] if x["method"]=="job.complete"
               and x["response"].get("result",{}).get("validation_kind")=="complete"]
        assert calls and db["events"]==1 and list(db["coverage"].values())==["COMPLETE"],(mode,db,turns[0].get("manual"))
        assert bool(calls[0]["context"].get("manual"))==(mode=="manual")
        if mode=="structured":
            ann=calls[0]["payload"]["output"]["annotations"]
            assert ann[0]["source_ref"]=="studio/m1"
        if mode=="stop":
            assert not any(x["method"]=="job.prepare" for x in turns[1]["calls"])
        v=result(turns[-1],"ledger.prepare_cue")["inventory"]
        assert v["count"]==len(data)-1 and v["state"]=="ExactCount",v
        out[mode]=dict(db=db,public=v)
    return out


def guards():
    cases=[
        ([],"一共三处。",{}),([],"分别是南岸、北岸。",{}),
        ([POS,UNCLEAR],"一共一处。",{}),([POS,UNCLEAR],"至少两处。",{}),
        ([POS,OTHER],"我记得一共９处。",{}),([POS,OTHER],"一共两处，分别是南岸、西岸。",{}),
        ([POS],"一共十一处。",dict(yellow=False)),([POS],"一共三处。",dict(expression=True)),
        ([POS],"一共3处。",dict(endOnly=True)),([POS],"南岸、西岸。",dict(tool=True)),
        ([POS],"一共一处，南岸。",dict(tool=True,failTool=True)),
        ([DATE],"原话是「"+DATE+"」",{}),
        ([POS,OTHER],"一共两处，分别是南岸、北岸。",{}),
        ([POS,UNCLEAR],"至少1处，包括南岸。",{})]
    out={}
    for n,(lines,reply,guard) in enumerate(cases,1):
        turns,_=run(rows(lines,reply=reply),"off",guard=guard)
        t=turns[-1]
        actual=t["answers"][0]
        assert actual and t["end"]==actual and not t.get("leaked"),(n,t["answers"],t.get("end"))
        assert sum(not x.get("purpose") for x in t["out"])==1
        assert (actual==reply)==(n>=12),(n,reply,actual,result(t,"ledger.prepare_cue"))
        if n in (1,2,11):
            assert actual=="目前没有可以确认的记录。",(n,actual)
        elif n in (3,4):
            assert "至少" in actual and "1处" in actual
        elif n<11:
            assert "南岸" in actual and "西岸" not in actual and str(len(lines))+"处" in actual
        out[f"E{n:02}"]=dict(reply=actual,early=bool(t.get("leaked")))
    for i,(q,reply) in enumerate([("请编个故事，写我去了几处小岛。","我想象你去了三处小岛。"),
                    ("我很难过，陪陪我。","嗯，我陪着你。"),("早安","早呀。")],15):
        t=run(rows([],q,reply),"off")[0][-1]
        assert t["answers"]==[reply],(q,t["answers"])
        out[f"E{i:02}"]=dict(reply=reply)
    return out


def conversion():
    lines=[f"我在青台的第{i}岸做完了丙丁，"+"用户："*10+"。" for i in range(10)]
    t=run(rows(lines),"off")[0][-1]
    cue=result(t,"ledger.prepare_cue")
    section=next(s["text"] for s in t["sections"] if s["name"]=="persona-memory:ledger")
    assert 600<len(section.encode())<=1500 and section in materials(t) and "「用户：」" in section
    assert cue["inventory"]["clipped"] and section.count("「用户：」")==10*cue["inventory"]["count"]
    return dict(bytes=len(section.encode()),count=cue["inventory"]["count"])


if __name__=="__main__":
    print(json.dumps(dict(bridge=bridge(),E=guards(),D09=conversion()),ensure_ascii=False))
