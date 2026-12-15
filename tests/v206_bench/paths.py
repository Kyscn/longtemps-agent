"""No gold data is passed to the workers. Action coordinates index inputs, not answers."""
from verify import burst

def plans(c,v):
    cat,g=c["id"][0],c["group"]
    j=int(c["id"][1:])-1
    base=dict(rows=c["rows"],mode=True)
    if cat=="C":
        if v=="v1":return {"probe":None}
        n=len(c["rows"])-1
        return {"probe":dict(**base,race=["H"+str(j//4+1) if j<28 else "",
            ("read","add","revoke","other")[j%4] if j<28 else "hot",(0,n//2,n-1)[j%3]+1])}
    if cat=="P":
        if g==2:return {"switch":None}
        if g==3:return {"main":burst(c)}
        if g==6:
            if v=="v1":return {"main":None}
            base["action"]=("tombstone","silent","disable","delete")[(j-52)//2]
        if g==1 and v=="v2":base["action"]="worker"
    if cat=="S":return {name:{**base,"mode":value,"retry":True} for name,value in (("on",True),("off",False))}
    if cat=="I":
        if g==6 and j%4==3 and v=="v2":base["action"]="withdraw"
        # Neither host has the per-role switch. Run an independent pre-flush
        # observation as a diagnostic only. It cannot satisfy the switch contract.
        return {"raw":dict(**base,delay=True),"auto":base,"off":dict(**base,delay=True)}
    return {"main":base}

