"""Small, source-bound open conversations. Only completed user speech supplies an outcome."""
import re
from datetime import date,timedelta

from .common import change,instant,stable_id
from persona_memory.consolidation.grounding import direct_statement


DATE=re.compile(r"\d{4}[-/]\d{1,2}[-/]\d{1,2}|\d{1,2}月\d{1,2}[日号]|(?:下下|下|本|这)?(?:星期|周|礼拜)[一二三四五六日天]?|大后天|后天|明天|明早|明晚|今天|今晚")
LABELS=re.compile(r"面试|答辩|考试|复诊|手术|旅行|出差|演出|搬家|比赛|演讲|体检|看展|聚餐|约会|交稿|交作品|汇报|报名|开学|毕业|见客户|见导师")
UPDATE=re.compile(r"改到|改期|改成|挪到|推迟|延期|提前到|换到")
DECLINE=re.compile(r"不想(?:再)?聊|别(?:再|主动)?(?:提|问)|不要(?:再|主动)?(?:提|问)|先不聊|以后别提")
CANCEL=re.compile(r"取消了?|不打算.{0,8}了|不去了")
FINISH=re.compile(r"通过了?|没(?:有)?通过|录取了?|结束了|做完了|考完了|面完了|拿到.{0,8}(?:结果|通知|录用)|没过|顺利完成|已经.{0,12}(?:完成|办好)|(?:面试|考试|答辩|复诊|比赛)完了")
CASUAL=re.compile(r"^(?:(?:我)?(?:终于)?(?:忙完了?|有空了|回来了|下班了|闲下来了)|早上好|上午好|下午好|晚上好|早安|早呀|你好[啊呀]?|嗨|哈[喽啰]|聊会儿(?:天)?|随便聊聊|在吗)[啊呀啦呢嘛哦~～。，！!?？\s]*$")
INDIRECT=re.compile(r"假设|如果|举个?例|测试|演一段|台词|写个故事|假装|他说|她说|别人说|也许|可能|不一定|[“「『”」』\x22]|[?？]|(?:吗|么|呢)[。！! ]*$")
OTHER_SPEAKER=re.compile(r"^(?:听说|听[他她]说|据说|我(?:的)?(?:朋友|同事|同学|室友|同桌|家人)|(?:他|她|你|朋友|同事|同学|室友|别人|人家))")
UNRESOLVED=re.compile(r"还(?:没|未)|尚未|等(?:待)?(?:通知|结果)|不知道|不确定|能不能|会不会")


def scheduled(text,at):
    match=DATE.search(text)
    if not match:
        return None
    raw=match[0]
    today=instant(at).astimezone().date()
    try:
        if raw[0].isdigit():
            numbers=[int(x) for x in re.findall(r"\d+",raw)]
            if len(numbers)==3:
                day=date(*numbers)
            else:
                day=date(today.year,*numbers)
                if day<today: day=day.replace(year=day.year+1)
        elif raw in ("今天","今晚","明天","明早","明晚","后天","大后天"):
            day=today+timedelta(days={"明天":1,"明早":1,"明晚":1,"后天":2,"大后天":3}.get(raw,0))
        else:
            weekday="一二三四五六日".find(raw[-1].replace("天","日"))
            weeks=2 if raw.startswith("下下") else int(raw.startswith("下"))
            # “下周” is a range. Wait until the week ends instead of inventing a day.
            day=today+timedelta(days=weeks*7-today.weekday()+(6 if weekday<0 else weekday))
            if day<today and not raw.startswith(("本","这")): day+=timedelta(days=7)
        return {"words":raw,"end":day.isoformat()}
    except ValueError:
        return None


def visible(s,c,row):
    if row.get("user_id")!=c["user_id"]:
        return False
    for ref in {row["source_ref"],row.get("latest_ref",row["source_ref"])}:
        hit=s.store.mood_witness(c,ref)
        if not hit or not hit.get("text") or hit.get("restricted"): return False
    return True


def suggest(s,c,event,snap):
    if not CASUAL.fullmatch(event["text"].strip()): return None
    now=instant(c["at"])
    rows=s.store.records(c,"followups")
    from .reply_basis import hidden
    suppressed = hidden(s,c)
    eligible=[]
    for key,row in rows.items():
        if key in suppressed or row.get("status")!="open" or row.get("asked_at") or date.fromisoformat(row["due"])>=now.astimezone().date(): continue
        if row.get("lease_ref")!=event["ref"] and row.get("lease_until") and instant(row["lease_until"])>now: continue
        if visible(s,c,row): eligible.append((key,row))
    if not eligible: return None
    key,row=max(eligible,key=lambda pair:(pair[1]["session"]==c["session_id"],pair[1].get("project")==c.get("project_id"),pair[1]["due"],pair[0]))
    if row.get("lease_ref")!=event["ref"] and not getattr(s.store,"read_only",False):
        row={**row,"lease_ref":event["ref"],"lease_until":(now+timedelta(minutes=5)).isoformat()}
        s.commit(c,stable_id("offer",key,event["ref"],snap["epoch"]),snap,[change("followups",key,row)])
    return {"id":key,"topic":row["topic"],"source_ref":row["latest_ref"],"question":row["topic"]+"后来怎么样了？"}


def _target(rows,text,ctx,previous):
    named=[pair for pair in rows.items() if pair[1]["topic"] in text]
    if len(named)==1: return named[0]
    if named:
        for field,value in (("session",ctx["session_id"]),("project",ctx.get("project_id"))):
            matches=[pair for pair in named if value and pair[1].get(field)==value]
            if len(matches)==1: return matches[0]
    asked=[pair for pair in (named or rows.items()) if previous and pair[1].get("asked_session")==ctx["session_id"]
           and pair[1].get("asked_ref")==previous[-1].get("user_event_ref")]
    return asked[0] if len(asked)==1 else (None,None)


def finish(s,c,event,turn):
    text=event["text"].strip()
    offered=event.get("prepared",{}).get("followup")
    all_rows=s.store.records(c,"followups")
    open_rows={k:v for k,v in all_rows.items() if v.get("status")=="open" and v.get("user_id")==c["user_id"]}
    changes=[]
    shown=None
    if offered and (row:=open_rows.get(offered["id"])) and row.get("lease_ref")==event["ref"]:
        row={k:v for k,v in row.items() if k not in {"lease_ref","lease_until"}}
        if offered["topic"] in turn["assistant_text"] and re.search(r"怎么样|如何|还顺利|后来|顺利吗|[?？]",turn["assistant_text"]):
            row.update(asked_ref=event["ref"],asked_at=turn["completed_at"],asked_session=c["session_id"])
            shown=offered
        changes.append(change("followups",offered["id"],row))
    if INDIRECT.search(text) or OTHER_SPEAKER.search(text) or not text or len(text)>360: return changes,shown
    key,old=_target(open_rows,text,c,event.get("recent_public",[]))
    when=scheduled(text,event["at"])
    if old and (DECLINE.search(text) or CANCEL.search(text) or UPDATE.search(text) or FINISH.search(text)):
        if not visible(s,c,old) or old.get("updated_at") and instant(old["updated_at"])>instant(event["at"]): return changes,shown
        revised={**old,"latest_ref":event["ref"],"updated_at":event["at"]}
        if DECLINE.search(text): revised["status"]="muted"
        elif CANCEL.search(text): revised["status"]="cancelled"
        elif UPDATE.search(text):
            if not when: return changes,shown
            revised.update(due=when["end"],when=when["words"],asked_at=None,asked_session=None,lease_until=None,lease_ref=None)
        elif not UNRESOLVED.search(text): revised.update(status="done",result_ref=event["ref"])
        else: return changes,shown
        changes.append(change("followups",key,revised))
        return changes,shown
    if UPDATE.search(text) or CANCEL.search(text) or DECLINE.search(text) or FINISH.search(text): return changes,shown
    plan=re.search(r"(?:我(?:准备|打算|计划|约好|报名|还没|还没有)|我(?:明|后|下|周|星期|本周)|准备去|打算去)",text)
    topic=LABELS.search(text)
    if not when and not plan: return changes,shown
    if re.match(r"^(?:他|她|同事|朋友|你|帮我|请|替我)",text) or re.search(r"不(?:会|要|能|想|打算|准备)|别去",text): return changes,shown
    if not topic and not plan: return changes,shown
    subject=topic[0] if topic else re.sub(r"^(?:我|准备|打算|计划|约好|要去|要|想去|去|还没有|还没)+","",DATE.sub("",text)).strip("，。！! ")
    if not 2<=len(subject)<=22 or not direct_statement(text,subject): return changes,shown
    due=when["end"] if when else instant(event["at"]).astimezone().date().isoformat()
    if any(v["topic"]==subject and (v["due"]==due or not when and v["session"]==c["session_id"])
           for v in open_rows.values()): return changes,shown
    identifier=stable_id("plan",c["role_id"],c["user_id"],event["ref"])
    row={"topic":subject,"due":due,"when":when["words"] if when else "未约定日期","status":"open",
         "source_ref":event["ref"],"latest_ref":event["ref"],"session":c["session_id"],
         "project":c.get("project_id"),"user_id":c["user_id"],"updated_at":event["at"]}
    changes.append(change("followups",identifier,row))
    return changes,shown
