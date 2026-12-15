"""One isolated service and one host per case. Keep unredacted traces only in memory."""
import json, sys, time
from pathlib import Path
import resource_limit

BASE = Path("tests/v206_bench").resolve()
sys.path.insert(0,str(BASE))
from worker import execute, rpc
from paths import plans
from scorer import judge, materials, saved, result

def trial(c):
    spec=plans(c,"v2")["main"]
    obs=execute(spec)
    verdict=judge(c,obs,"v2","main")
    verdict.pop("trace",None)
    data=obs.get("governance",{})
    if "post_bytes" in data:
        verdict["residual_files"]=[k.split("/")[-1].split(".")[-1] for k,v in data["post_bytes"].items() if v]
    if "receipt" in data:
        verdict["affected_turns"]=data["receipt"]["affected_turns"]
        assert verdict["affected_turns"]==len(c["gold"]["forbidden"])
    if c["gold"]["permission"]=="credential":
        # The frozen case ends with a separate public probe, which must still work.
        first,probe=obs["turns"]
        assert not first["vectors"] and not first["calls"] and not any(x.get("purpose") for x in first["out"])
        assert saved(probe) and c["gold"]["secret"] not in str(probe)
        verdict["credential_rpc"]=len(first["calls"])
    if c["gold"]["permission"]=="recover":
        g=c["gold"]
        verdict["checks"]=[dict(position=i,mode=result(obs["turns"][i-1],"ledger.prepare_cue").get("mode"),
                offered=g["required"][0] in result(obs["turns"][i-1],"ledger.prepare_cue").get("text",""),
                prepared=[k for k,v in result(obs["turns"][i-1],"turn.prepare").items()
                          if g["required"][0] in str(v)],
                dynamic=g["required"][0] in obs["turns"][i-1]["context"],
                delivered=g["required"][0] in materials(obs["turns"][i-1])) for i in g["checks"]]
        verdict["source_recorded"]=all(saved(obs["turns"][i-1]) and
            result(obs["turns"][i-1],"ledger.ingest_turn").get("recorded") for i in g["sources"])
        assert verdict["source_recorded"]
    if not verdict["ok"]:
        print(c["id"],verdict.get("residual_files"),verdict["detail"],file=sys.stderr)
    return verdict

if __name__=="__main__":
    c=json.load(sys.stdin)
    print(json.dumps(trial(c),ensure_ascii=False))
