"""Narrow personal-choice queries whose question names an activity rather than its object."""
import re
from datetime import datetime
from ..consolidation.grounding import _value_signs, direct_statement, unsettled_statement

_CHOICE=re.compile(r"我(?:平时|一般|现在|最近|通常|比较|最|更)?(?:喜欢|爱)([吃喝穿戴])(?:什么|啥|哪种)[\u3400-\u9fff]{0,5}[？?。！!\s]*$"
                   r"|我(?:现在|今天)?想([吃喝穿戴])点(?:东西|饮料|饮品|食物)?[，,。\s]*(?:有(?:什么|啥)|你有|能否|能不能|给我).{0,6}推荐")
def choice_verb(question):
    match=_CHOICE.search(question)
    return next((v for v in match.groups() if v),None) if match else None

def preference_witnesses(verb, rows):
    """Keep independently supported choices, excluding an older choice explicitly given up later."""
    entries=[]
    for row in rows:
        m=row["memory"];body=m.get("body","")
        if (m.get("owner_role") not in ("user","joint") or m.get("evidence_mode") in ("reported","hypothetical","inferred")
                or m.get("assistant_record") or (m.get("source") or {}).get("speaker","user")!="user"
                or verb not in body or not m.get("evidence_refs")):
            continue
        if m.get("kind")!="preference":
            if not (m.get("user_record") and not unsettled_statement(body) and direct_statement(body,body) and
                    re.search(r"我(?:最近|现在|平时|一直|已经|比较|更|最|很)*(?:偏爱|喜欢|爱|戒|不再|不[吃喝穿戴]|改[吃喝穿戴])",body)):
                continue
        stamp=m.get("first_user_evidence_at") or (m.get("source") or {}).get("at")
        if stamp:entries.append((m,datetime.fromisoformat(stamp),body))
    denied=[]
    for m,at,body in entries:
        for match in re.finditer(r"(?:不再|不|停)"+verb+r"([^，,。！？；;\s]{1,20}?)(?:了|[，,。！？；;]|$)",body):
            obj=match[1]
            if _value_signs(body,obj)=={True}:denied.append((obj,at))
        for a in m.get("attributes",()):
            if a.get("polarity")=="denied":
                obj=re.sub(r"^(?:不再|不|停)"+verb,"",a["value"])
                if len(obj)>=2:denied.append((obj,at))
    active=[m for m,at,body in entries if not any(at<new and obj in body and
            any(_value_signs(clause,obj)=={False} for clause in re.split("[，,。！？；;]",body)) for obj,new in denied)]
    formal={ref for m in active if m.get("kind")=="preference" and m.get("graylist",{}).get("state","green")=="green"
            for ref in m["evidence_refs"]}
    return {m["memory_id"] for m in active if not m.get("user_record") or formal.isdisjoint(m["evidence_refs"])}

