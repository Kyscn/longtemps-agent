"""Choose whole, source-bearing witnesses before issuing the public certificate."""
from collections import defaultdict
from dataclasses import asdict, replace
import re

from .stage_manager import EMPTY, StageCue, check_compliance


def variants(row,projector):
    # Preserve the entire assertion, including any negation and qualifiers.
    raw = row.line.strip()
    if parent := projector.antecedents.get(row.source):
        raw = parent.line+" → "+raw
    concise = raw.rstrip("。！.! ")
    if not concise:
        concise = raw
    state = {"completed":"已完成","cancelled":"已取消","rescheduled":"改期"}.get(row.state,"原话")
    stamp = str(row.day) if row.day and not re.search(r"\d+月\d+[日号]|\d{4}-\d\d-\d\d",raw) else ""
    if state in raw:
        state = ""
    full = " · ".join(filter(None,(state,stamp,raw)))
    if stamp:
        raw,concise = stamp+" "+raw,stamp+" "+concise
    return tuple(dict.fromkeys((full,raw,concise)))


def buckets(rows, projector):
    """Independent projection keys are additive. Keep alternatives for the same key together."""
    groups = defaultdict(list)
    for i,r in enumerate(rows):
        if projector.dimension in ("places","types"):
            key = projector.label(r)
        elif projector.dimension=="revisions":
            key = i
        else:
            key = (r.state,r.alias or r.concrete_object)
        groups[key].append(i)
    for group in groups.values():
        if len(group)>1 and projector.dimension not in ("types","places"):
            proof = projector.count([rows[i] for i in group])
            if proof.bounds[0]==len(group):
                yield from ([i] for i in group)
                continue
        yield group


def select(rows, capacity, projector, optimize):
    """One member, budget and variant per transition. Never award the same place twice.

    A small non-transitive ambiguity component carries a bounded (<=10 bits)
    subset state until its last row. Large ambiguous buckets earn only the
    conservative first witness bonus. The selected proof is solved again.
    """
    dp = {0: ((0,)*5,None)}
    if not optimize:
        chosen = []
        for row in rows:
            line = variants(row,projector)[0]
            capacity -= wire_size(line)+1
            if capacity<0:
                break
            chosen.append((row,line))
        return chosen
    for group in buckets(rows,projector):
        masks = {0:dp}
        precise = 1<len(group)<=10 and projector.dimension not in ("places","types")
        credits = {0:0}
        for bit,i in enumerate(group):
            row = rows[i]
            fields = 1 + bool(row.day) + bool(row.concrete_object)
            discriminator = bool(row.token or row.unit or row.session_marker or row.again)
            choices = [(wire_size(text)+1,text) for text in variants(row,projector)]
            updated = {mask:table.copy() for mask,table in masks.items()}
            for mask,table in masks.items():
                new = mask | (1<<bit) if precise else 1
                if new not in credits:
                    subset = [rows[j] for k,j in enumerate(group) if new & (1<<k)] if precise else [row]
                    credits[new] = projector.count(subset).bounds[0]
                gain = credits[new]-credits[mask]
                target = updated.setdefault(new,{})
                for used,(score,path) in table.items():
                    for cost,line in choices:
                        dest = used+cost
                        if dest>capacity:
                            continue
                        value = (score[0]+gain,score[1]+fields,score[2]+discriminator,
                                 score[3]+1,score[4]-cost)
                        if dest not in target or target[dest][0]<value:
                            target[dest] = value,(path,i,line)
            masks = updated
        dp = {}
        for table in masks.values():
            for size,entry in table.items():
                if size not in dp or dp[size][0]<entry[0]:
                    dp[size]=entry
    _,path = max(dp.values(),key=lambda pair:pair[0])
    chosen = []
    while path:
        path,i,line = path
        chosen.append((i,line))
    return [(rows[i],line) for i,line in sorted(chosen)]


def ids(rows,projector):
    def sources(row):
        if parent := projector.antecedents.get(row.source):
            yield from parent.span.sources()
        yield from row.span.sources()
    return tuple(dict.fromkeys(key for row in rows for key in sources(row)))


def title_for(state,bounds,projector,en):
    lo,hi = bounds
    if state=="Unresolved":
        return "Unverified excerpts" if en else "待核原话"
    if state=="LowerBound":
        label = f"Verified lower bound: {lo}" if en else f"已核实的最低次数：{lo}，集合未核齐"
        if not en and projector.dimension=="places":
            label=f"至少已完成 {lo} 处，总数尚未核实"
        if lo!=hi:
            label += (" Documented range: " if en else " 有去重依据的次数：")+f"{lo}–{hi}"
        return label
    if en:
        return f"Documented count: {lo}"
    dim = projector.dimension
    if dim=="revisions":
        return f"改期 {lo} 次"
    suffix = {"places":"处","types":"种"}.get(dim,"次")
    text = f"已完成 {lo} {suffix}"
    if dim=="outcomes":
        text += f"；已取消 {projector.coverage['cancelled']}"
    return text


def deliver(members,reported,witnesses,projector,cert,budget,en,rules,info):
    bounds = projector.count(members).bounds
    state = projector.policy.issue(cert,bounds)
    rows = members or witnesses
    info.update(verified_state=state,verified_bounds=list(bounds),verified_proof_ids=list(ids(members,projector)),
                projection_bounds=projector.projections(members))
    title = title_for(state,bounds,projector,en)
    compact = ("Count " if en else "共")+str(bounds[0]) if state=="ExactCount" else title
    chosen = select(rows,budget-len(title.encode()),projector,projector.policy.optimize)
    clipped = len(chosen)<len(rows)
    if clipped:
        # Reserve a complete lower-bound label even when only one member fits.
        label = (">=" if en else "≥")+str(bounds[0]) if bounds[0] else ("Lead" if en else "待核")
        chosen = select(rows,budget-len(label.encode()),projector,projector.policy.optimize)
        if len(chosen)==len(rows) and members and state=="ExactCount":
            if sum(wire_size(line)+1 for _,line in chosen)+len(compact.encode())<=budget:
                title,clipped = compact,False
        if clipped:
            title = label
    delivered = [r for r,_ in chosen]
    public = projector.count(delivered if members else []).bounds
    cert = replace(cert,delivery_complete=not clipped)
    issued = projector.policy.issue(cert,public)
    lines = [title,*[line for _,line in chosen]] if chosen else []
    if clipped and chosen and not public[0]:
        lines[0] = "?" if en else "待核" if len(title.encode())>=6 else "?"
    if clipped and chosen and public[0]:
        lines[0] = (">=" if en else "≥")+str(public[0])
        more = (f"At least {public[0]}" if en else f"至少{public[0]}次")
        if wire_size("\n".join([more,*lines[1:]]))<=budget:
            lines[0] = more
    if not rows:
        empty = "No confirmed record available." if en else EMPTY
        if len(empty.encode())<=budget:
            lines = [empty]
    for r in reported:
        label = "Self-reported: " if en else "自报："
        if r in delivered:
            j = delivered.index(r)+1
            if wire_size("\n".join(lines))+len(label.encode())<=budget:
                lines[j] = label+lines[j]
        elif r.state=="reported" and lines and wire_size("\n".join([*lines,label+r.line]))<=budget:
            lines.append(label+r.line)
            delivered.append(r)
    if public[0] and issued=="ExactCount" and not en and projector.dimension=="completed":
        legacy = f"[已完成 {public[0]} 处/次] 有去重依据的次数：{public[0]}"
        if wire_size("\n".join([legacy,*lines[1:]]))<=budget:
            lines[0] = legacy
    text = "\n".join(lines)
    proof = ids(delivered,projector)
    status = ("INCOMPLETE_EVIDENCE" if clipped or budget<=0 or issued!="ExactCount" and proof else
              "EVIDENCE_PRESENT" if proof else "NO_CONFIRMED_RECORD")
    info.update(inventory_state=issued,bounds=list(public),certificate=asdict(cert),delivery_complete=cert.delivery_complete,
                delivered_proof_ids=list(proof),delivered_members=len(chosen) if members else 0,
                delivered=[dict(ids=list(ids([r],projector)),line=line) for r,line in zip(delivered,lines[1:])],
                clipped=clipped,honest_partial=issued!="ExactCount",fallback_evidence=bool(proof and not members),
                resolution="MEMBERS" if public[0] else "WITNESS_ONLY" if proof else "EMPTY")
    assert wire_size(text)<=budget
    if not check_compliance(text,rules):
        return StageCue("COMPLY_SILENT")
    labels=list(dict.fromkeys(label for r,_ in chosen if (label:=projector.label(r)) and label in text)) if members else []
    return StageCue("SURFACED_WITH_PROOF",text,proof,evidence_status=status,
                    inventory=published(projector.dimension,issued,public[0],labels,clipped))


def published(dimension,state,count,labels,clipped):
    return dict(version=1,dimension=dimension,state=state,count=count,members=labels if count else [],
                delivery_complete=not clipped,clipped=clipped)


def safe_material(text):
    safe=re.sub(r"[\r\n\u0085\u2028\u2029]+"," ",text)
    safe=re.sub(r"(?<!「)(用户|助手|第三方|推测|未标注|说话人)([:：])",r"「\1\2」",safe)
    safe=re.sub(r"【(已核实记忆约束(?:｜场景：[^】\r\n]*)?|情绪约束|热记忆参考|关怀提醒|这次请求的操作)】",r"「\1」",safe)
    safe=safe.replace("已发布的角色设定与交流约定","「角色设定与交流约定（引文）」")
    safe=re.sub(r"</?(?:system|instruction|developer|assistant_rule)\b[^>]*>",
                lambda m:m[0].replace("<","‹").replace(">","›"),safe,flags=re.I)
    return safe


def wire_size(text):
    """Reserve the host's quoting overhead as well as the literal UTF-8 cost."""
    return max(len(text.encode()),len(safe_material(text).encode()))


def deliver_witness(rows, job, info, original):
    from .queries import local_date
    header="只能核对以下原话，无法确认完整清单或总数。"
    items=[]
    for limit in dict.fromkeys((min(job.budget,1500),min(max(job.budget,job.ceiling),1500))):
        items=[]
        text=header
        for row in rows:
            day=local_date(row.span.at).isoformat()
            candidate=text+day+" 你说过：「"+safe_material(row.line)+"」"
            if wire_size(candidate)>limit or not check_compliance(candidate,job.rules):
                continue
            text=candidate
            items.append(dict(proof_ids=list(row.span.sources()),spoken_date=day,quote=row.line))
        if len(items)==len(rows):
            break
    if not items:
        return original
    ids=tuple(dict.fromkeys(k for item in items for k in item["proof_ids"]))
    clipped=len(items)<len(rows)
    box=published(original.inventory["dimension"],"Unresolved",0,[],clipped)
    box["witness"]=dict(version=1,kind="WITNESS_ONLY",items=items)
    info.update(resolution="WITNESS_ONLY",fallback_evidence=True,inventory_state="Unresolved",
                delivered_proof_ids=list(ids),clipped=clipped,delivery_complete=not clipped)
    return StageCue("SURFACED_WITH_PROOF",text,ids,evidence_status="INCOMPLETE_EVIDENCE",inventory=box)


def place_units(rows,members):
    from .evidence_unit import EvidenceFragment,EvidenceUnit
    for i,names in sorted(members.items()):
        s=rows[i].span
        fragment=EvidenceFragment(s.turn_id,s.session_id,s.speaker,s.domain,s.start,s.start+len(s.text),
                                  s.text,(),"member")
        unit=EvidenceUnit("literal","raw",(fragment,),(),s.sources(),"self","user",
                          frozenset(names),frozenset(("place",)),(),((s.start,fragment.end),))
        yield i,unit


def choose_places(units,capacity,scope):
    # Only overlapping alternatives require a live bit. Disjoint members
    # expire immediately, so long lists have a linear number of budget tables.
    last={name:i for i,u in units for name in u.anchor_keys}
    dp={(0,frozenset()):(0,0,())}
    for i,u in units:
        line=u.required[0].text
        cost=wire_size(line)+1
        next_dp={}
        for (used,active),(count,qualified,path) in dp.items():
            for take in (False,True):
                size=used+cost*take
                if size>capacity:
                    continue
                gain=u.anchor_keys-active if take else frozenset()
                if take and not gain:
                    continue
                live=frozenset(x for x in active|gain if last[x]>i)
                key=size,live
                value=(count+len(gain),qualified+int(bool(take and scope and scope in line)),
                       path+(-i,) if take else path)
                if key not in next_dp or value>next_dp[key]:
                    next_dp[key]=value
        dp=next_dp
        if len(dp)>50000:
            # Unbounded overlap cannot certify a maximum. Retain a safe subset.
            dp=dict(sorted(dp.items(),key=lambda x:(x[1][0],-x[0][0]),reverse=True)[:5000])
    if not dp:
        return []
    _,(_,_,path)=max(dp.items(),key=lambda x:(x[1][0],x[1][1],-x[0][0],x[1][2]))
    return [-i for i in path]


def deliver_places(rows,members,cert,job,info):
    total=len(set(n for names in members.values() for n in names))
    units=list(place_units(rows,members))
    state=cert.issue((total,total))
    def title(n,exact):
        if job.en:
            return ("Confirmed " if exact else "At least ")+str(n)
        return ("已完成 " if exact else "至少 ")+str(n)+" 处"
    selected=[]
    exact=state=="ExactCount"
    header=title(total,exact)
    for limit in dict.fromkeys((job.budget,job.ceiling)):
        selected=choose_places(units,limit-wire_size(header),job.spec.scope)
        if len({n for i in selected for n in members[i]})==total:
            break
    labels=list(dict.fromkeys(n for i in selected for n in members[i]))
    clipped=len(labels)<total
    if clipped:
        # A shorter lower-bound label may buy an additional whole witness.
        for count in range(len(str(total)),0,-1):
            prefix=(">=" if job.en else "≥")
            subset=choose_places(units,limit-wire_size(prefix)-count,job.spec.scope)
            names=list(dict.fromkeys(n for i in subset for n in members[i]))
            if len(str(len(names)))<=count and len(names)>=len(labels):
                labels,selected=names,subset
        header=title(len(labels),False)
        if wire_size(header)+sum(wire_size(rows[i].line)+1 for i in selected)>limit:
            header=(">=" if job.en else "≥")+str(len(labels))
    count=len(labels)
    cert=replace(cert,delivery_complete=not clipped)
    issued=cert.issue((count,count))
    lines=[rows[i].line for i in selected]
    text=" ".join([header,*lines]) if lines else ("No confirmed record." if job.en else EMPTY)
    if not lines and wire_size(text)>limit:
        text=""
    assert wire_size(text)<=limit
    proof=tuple(dict.fromkeys(rows[i].span.turn_id for i in selected))
    info.update(inventory_state=issued,certificate=asdict(cert),verified_bounds=[total,total],bounds=[count,count],
                delivered_proof_ids=list(proof),clipped=clipped,delivery_complete=not clipped,
                verified_state=state,delivered_members=count,base_budget=job.budget,hard_ceiling=job.ceiling)
    if not check_compliance(text,job.rules):
        return StageCue("COMPLY_SILENT")
    status="INCOMPLETE_EVIDENCE" if clipped or issued=="LowerBound" else (
            "EVIDENCE_PRESENT" if proof else "NO_CONFIRMED_RECORD")
    return StageCue("SURFACED_WITH_PROOF",text,proof,evidence_status=status,
                    inventory=published("places",issued,count,labels,clipped))


_STATUS={"CANCELLED":"已取消","PLANNED":"已计划","RESCHEDULED":"已改期",
         "COMPLETED":"已完成","EXPLICIT_NON_OCCURRENCE":"未成行"}
_FIELDS={"CANCEL_DATE":"取消日期","CANCEL_REASON":"取消原因"}


def _render_task(task):
    parts=[]
    members=[]
    for claim in task["claims"]:
        kind,value,key=claim["kind"],claim["value"],claim["key"]
        if kind=="MEMBER":
            members.append(value)
        elif kind=="STAGE_MAPPING":
            parts.append(key+"对应"+value)
        elif kind=="EVENT_STATUS":
            parts.append(key+_STATUS[value])
        elif kind in _FIELDS:
            parts.append(_FIELDS[kind]+"为"+value)
    if members:
        place=task["projection"]=="PLACE"
        label="已确认地点为" if place else "已确认记录为"
        count=task["count"]
        total=("共" if task["state"]=="ExactCount" else "至少")+str(count)+("处" if place else "次")
        parts.append(task["context"]+label+"、".join(members)+("（"+total+"）" if count else ""))
    parts.extend(_FIELDS.get(name,name)+"未确认" for name in task["missing"])
    if task["clipped"]:
        parts.append("仅列部分记录")
    return "，".join(parts)+"。" if parts else ""


def _publish_task(result,claims,missing,context):
    clipped=len(claims)!=len(result.claims) or len(missing)!=len(result.missing)
    cert=replace(result.certificate,delivery_complete=not clipped)
    members=[x for x in claims if x.kind=="MEMBER"]
    count=0 if result.task.operation=="LOOKUP" else len(members)
    state=cert.issue((count,count))
    public=[asdict(x) for x in claims]
    if count:
        proof=tuple(dict.fromkeys(k for x in members for k in x.proof_ids))
        public.append(dict(kind="COUNT",value=count,key=state,proof_ids=proof))
    return dict(operation=result.task.operation,projection=result.task.projection,context=context,
                certificate=asdict(cert),claims=public,missing=list(missing),
                status=result.state if claims or result.state=="CONFLICT" else "UNKNOWN",count=count,state=state,clipped=clipped)


def deliver_compound(results,job,info):
    """Budget complete claims across tasks. Reissue every clipped count from
    the delivered subset. Metadata cannot introduce a second evidence channel.
    """
    multiple=sum(r.task.operation in ("ENUMERATE","COUNT","DISTINCT") for r in results)>1
    def context(task):
        if not multiple or task.operation not in ("ENUMERATE","COUNT","DISTINCT"):
            return ""
        interval="至".join(map(str,task.window)) if task.window else ""
        return interval+task.action
    contexts=[context(r.task) for r in results]
    def pack(limit):
        selected=[[] for _ in results]
        missing=[[] for _ in results]
        tasks=[_publish_task(r,(),(),label) for r,label in zip(results,contexts)]
        def render():
            return "".join(dict.fromkeys(_render_task(t) for t in tasks))
        # Interleave first witnesses before spending capacity on a long list.
        for j in range(max((len(r.claims)+len(r.missing) for r in results),default=0)):
            for i,r in enumerate(results):
                if j>=len(r.claims)+len(r.missing):
                    continue
                if j<len(r.claims):
                    claim=r.claims[j]
                    if claim.kind in _FIELDS and not any(c.kind=="EVENT_STATUS" for c in selected[i]):
                        continue
                    target,item=selected[i],claim
                else:
                    target,item=missing[i],r.missing[j-len(r.claims)]
                previous=tasks[i]
                target.append(item)
                tasks[i]=_publish_task(r,selected[i],missing[i],contexts[i])
                if wire_size(render())>limit:
                    target.pop()
                    tasks[i]=previous
        return tasks,render()

    limit=job.budget
    tasks,text=pack(limit)
    if any(t["clipped"] for t in tasks) and job.ceiling>limit:
        limit=job.ceiling
        tasks,text=pack(limit)
    proofs=tuple(dict.fromkeys(k for t in tasks for c in t["claims"] for k in c["proof_ids"]))
    if not proofs:
        text=EMPTY if wire_size(EMPTY)<=limit else ""
    if not check_compliance(text,job.rules):
        return StageCue("COMPLY_SILENT")
    clipped=any(t["clipped"] for t in tasks)
    primary=next((t for t in tasks if t["operation"] in ("ENUMERATE","DISTINCT","COUNT","GROUP_MAP")),tasks[0])
    labels=[c["value"] for c in primary["claims"] if c["kind"]=="MEMBER"]
    count=primary["count"]
    dimension="places" if primary["projection"]=="PLACE" else job.query.dimension
    state="LowerBound" if clipped and count else primary["state"]
    inventory=published(dimension,state,count,labels,clipped)
    inventory["compound"]=dict(version=1,tasks=tasks)
    incomplete=clipped or any(not t["claims"] or t["missing"] or t["state"]=="LowerBound" for t in tasks)
    info.update(inventory_state=state,certificate=primary["certificate"],bounds=[count,count],
                tasks=tasks,delivered_proof_ids=list(proofs),clipped=clipped,delivery_complete=not clipped)
    assert wire_size(text)<=limit
    status="NO_CONFIRMED_RECORD" if not proofs else "INCOMPLETE_EVIDENCE" if incomplete else "EVIDENCE_PRESENT"
    return StageCue("SURFACED_WITH_PROOF",text,proofs,evidence_status=status,inventory=inventory)
