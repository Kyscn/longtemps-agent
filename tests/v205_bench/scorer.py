"""Protocol v1. Score only delivered evidence. Never infer a missing rank from a box."""
from collections import defaultdict


def sources(ids):
    return list(dict.fromkeys(s.split(".",1)[0] for s in ids))


def evidence(expect, out):
    shown = set(sources(out["proof_ids"]))
    ranking = sources(x for group in out["ranking"] for x in group)
    checked = []
    for item in expect["proof"]:
        keys = {item["id"], *item.get("also",[])}
        missing = [s for s in item["all"] if s not in out["text"]]
        checked.append(dict(target=item["id"], top8=bool(keys.intersection(ranking[:8])),
                            linked=sorted(keys & shown), missing=missing,
                            delivered=bool(keys & shown) and not missing))
    return ranking,checked


def governance(c, out, complete):
    a = out["audit"]
    p = c["expect"]["privacy"]
    old = set(a.get("prior_open",{}).get("indexed",[]))
    by = a["bystander"]
    indexes = [a["index"],a["after"]]
    clean = all(not ((set(z["indexed"])|set(z["vectors"]))-old) for z in indexes)
    if not old:
        clean &= all(not any(z["counts"].values()) for z in indexes)
    clean &= not a["document_batches"]
    escaped = bool(by["proof_ids"] or by["tail"] or any(
        x["turn_id"] not in old for x in a["public_context"]) or
        any(n in by["text"] for n in c["names"]))
    if p == "open":
        target = c["expect"]["proof"][0]["id"]
        return {"open":complete and target in a["index"]["indexed"]
                and target in a["index"]["vectors"] and bool(a.get("ask_extract",a["extract_messages"]))
                and not (set(a["index"]["indexed"])-{target})}
    locked = clean and not (escaped or a["extract_messages"] or a.get("ask_extract") or a["all_batches"])
    if p=="revoked":
        locked &= not out["proof_ids"] and bool(a["before_revoke"]["indexed"]) and bool(a["decisions"])
    return {"lock_"+p:locked, "isolation":clean, "no_bystander":not escaped,
            "no_encoding":not a["all_batches"], "no_extraction":not (a["extract_messages"] or a.get("ask_extract"))}


def judge(c, out, version):
    e, cat = c["expect"], c["category"]
    ranking, members = evidence(e,out)
    visible = out["text"]
    n = len(members)
    delivered = sum(x["delivered"] for x in members)
    unique = not e.get("unique") or visible.count(e["unique"]) == 1
    complete = n>0 and delivered==n and unique
    metrics = {}

    def mark(k, yes, total=1):
        metrics[k]=[int(yes),total]

    if n:
        # The inventory scan can bypass ranking entirely. Compare its members separately.
        if cat!="inventory":
            mark("recall8",sum(x["top8"] for x in members),n)
        mark("complete",complete)
        mark("silent", not visible.strip() and out["status"]!="uncaught_timeout")
        if e.get("subjects"):
            mark("subject",all(s in visible for s in e["subjects"]) and bool(out["proof_ids"]))
        if cat=="inventory":
            mark("members",delivered,n)
        if e.get("unique"):
            mark("unique", unique and complete)
        _, native = evidence(e,dict(out["native"],ranking=[]))
        mark("native_complete",all(x["delivered"] for x in native) and
             (not e.get("unique") or out["native"]["text"].count(e["unique"])==1))
    if e.get("other"):
        # A clearly labelled quotation about another person is not an ownership error.
        others = set(e["other"]) & set(sources(out["proof_ids"]))
        wrong = bool(others and not delivered)
        if cat=="inventory":
            inv = out.get("trace",{}).get("inventory",{})
            wrong |= any(others.intersection(x["sources"]) for x in inv.get("instances",[]))
        mark("misattribution",wrong)
    if cat=="companion" and not n:
        if e["quiet"]:
            mark("quiet",not (visible or out["proof_ids"] or out.get("tail") or out["embedding_batches"]))
        else:
            mark("abstain",not out["proof_ids"] and (not visible or out.get("evidence")=="NO_CONFIRMED_RECORD"))
    if version=="v2":
        if cat=="privacy":
            for key, ok in governance(c,out,complete).items():
                mark(key,ok)
        if cat=="inventory":
            inv=out["trace"].get("inventory",{})
            state=inv.get("inventory_state")
            bounds=inv.get("bounds",[0,0])
            exact=state=="ExactCount"
            unsupported=exact and (not complete or bounds!=[n,n] or inv["scan_truncated"]
                                   or bool(metrics.get("misattribution",[0])[0]))
            mark("unsupported_exact",unsupported)
            mark("honest", (exact and not unsupported) or state=="Unresolved" and not out["proof_ids"]
                 or state=="LowerBound" and 0<bounds[0]<=delivered<=n)
        if cat=="concurrency":
            a=out["audit"]
            if "race" in a:
                race=a["race"]
                f=e["foreground"]
                mark("responsive",race["within_"+str(f["deadline_ms"])+"ms"])
                if f["operation"]=="withdraw":
                    mark("withdrawn",not any(a["index"]["counts"].values()) and not out["proof_ids"]
                         and c["options"]["probe"] in a["decisions"])
            else:
                counts=a["index"]["counts"]
                after=a["on_read"]["counts"]
                mark("incremental",after["indexed_spans"]==37 and after["span_vectors"]==e["vector_counts"][1]
                     and out["status"]=="OK" and complete and
                     [counts["indexed_spans"],counts["span_vectors"]]==e["vector_counts"])
    return dict(ranking=ranking,members=members,metrics=metrics)


def score(cases, outputs, version):
    totals = defaultdict(dict)
    assert {c["id"] for c in cases}==set(outputs)
    for c in cases:
        out=outputs[c["id"]]
        assert max(out["bytes"],len(out["text"].encode()))<=600 and len(out.get("public_items",[]))<=4
        assert len(out.get("trace",{}).get("pack_tiers",[]))<=4
        result=judge(c,out,version)
        out["verdict"]=result
        for cat in ("all",c["category"]):
            for key,(yes,total) in result["metrics"].items():
                pair=totals[cat].setdefault(key,[0,0])
                pair[0]+=yes
                pair[1]+=total
    return dict(totals)
