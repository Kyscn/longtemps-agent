"""Host observations. Never persist dialog, model input or private material."""
import hashlib
import json
import sys
from pathlib import Path

ROOT=Path(__file__).resolve().parents[2]
sys.path[:0]=[str(ROOT/"tests/v206_bench"),str(ROOT/"tests/v206_w1"),str(ROOT)]
import resource_limit
from worker import execute
from paths import plans
from scorer import judge, materials, result, source_ids, clipped, calls


def observe(case,path,debug=False):
    obs=execute(plans(case,"v2")[path])
    verdict=judge(case,obs,"v2",path)
    key=case["id"]
    g=case["gold"]
    checks=[]
    for i in g.get("checks",[len(obs["turns"])]):
        t=obs["turns"][i-1]
        cue=result(t,"ledger.prepare_cue")
        p=result(t,"turn.prepare")
        ids=cue.get("proof_ids",[])
        wanted=source_ids(case,g["sources"])
        actual=materials(t)
        if debug:
            print(key,path,i,ids,cue.get("evidence_status"),actual[:300],file=sys.stderr)
        clean=not (p.get("public_items") or p.get("related_memory") or p.get("verified_answer") or
                   p.get("followup") or p.get("hot_memory",{}).get("top_memories") or
                   "往事检索：" in actual or "【热记忆参考" in actual or "【已核实记忆约束" in actual or calls(t,"memory.query"))
        state=all(k in p for k in ("profile_text","care_state","emotion_text"))
        checks.append(dict(material_sha256=hashlib.sha256(actual.encode()).hexdigest(),position=i,clean=clean,state=state,ids=ids,context_ids=cue.get("context_ids",[]),status=cue.get("evidence_status"),
            backed=bool(wanted) and all(any(x==s or x.startswith(s+"/") for x in ids) for s in wanted),
            pure=all(any(x==s or x.startswith(s+"/") for s in wanted) for x in ids),
            literal=bool(cue.get("text")) and cue["text"] in clipped(actual,600),
            quote=all(case["rows"][j-1].get({"assistant":"reply","external":"tool"}.get(g.get("owner"),"text"),"") in cue.get("text","") for j in g["sources"]),
            gate=result(t,"ledger.privacy").get("recall_gate",{}).get("intent")))
    return dict(ok=verdict["ok"],native=verdict["native"],detail=verdict["detail"],checks=checks)


if __name__=="__main__":
    case,path=json.load(sys.stdin)
    print(json.dumps(observe(case,path,"--debug" in sys.argv)))
