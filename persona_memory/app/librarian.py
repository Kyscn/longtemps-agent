"""Read-only access to this role and user's library from a live, independent egg."""
import re

from persona_memory.persona.identity import NAME_DECLARATION, TITLE, TITLE_NAME
from persona_memory.retrieval.material import supported_passage
from persona_memory.store.index import apply_validity
from .common import instant, require, stable_id
from persona_memory.retrieval.media import passage
from persona_memory.retrieval.inline_text import librarian_reading, sharing_query


PROFILE = re.compile(r"人设|角色设定|性格设定|人物设定|(?:她|他)(?:的)?(?:性格|设定)|角色.{0,8}(?:怎么样|什么样)")
MAIN = re.compile(r"(?:对|向|给|和|跟|与).{1,16}?(?:说|讲|问|提|聊|表白|夸|骂|朗读|读|念|发过)|(?:和|跟|与).{1,24}(?:聊|对话|说过)|(?:主线|前台|上个对话|另一个.{0,6}对话|工作区|项目).{0,24}(?:说|问|聊|发言|对话|往事|原话|实录)|(?:刚刚|刚才|最近).{0,12}(?:聊|对话)")
QUOTED = re.compile(r'[「“『"]([^「“『"」”』\n]{1,40})[」”』"]')
PROJECT = re.compile(r'(?:在|从)[「“『"]([^」”』"\n]{1,64})[」”』"]'
                     r'(?:项目|工作区|(?=(?:我|我们|刚才|最近|当时)?(?:和|跟|与|说|问|聊)))'
                     r'|(?:在|从)([\w·-]{2,36}?)(?:项目|工作区)')
LIBRARY = re.compile(r"(?:什么|哪些|有没有|你有).{0,8}记忆|记忆.{0,6}(?:没有|有什么)|馆藏|有哪些工作区")
VERIFY = re.compile(r"核实|核对|查证|查过|查了|谁说|说话人|幻觉|瞎编|胡编|编造|搞反了|说反了|颠倒了|有什么依据")
FOLLOW = re.compile(r"原话|具体时间|什么时候|哪个项目|哪句话|哪次对话|然后呢|接着呢|再说说那|她怎么回|他怎么回|"+VERIFY.pattern)
SINCERITY = re.compile(r"真心|真诚|由衷|发自内心|是(?:不是)?认真的|「…」.{0,8}是(?:不是)?真的")
QUOTE_CHECK = re.compile(r"谁.{0,6}(?:说|讲)|说话人|原话|(?:真|确实|是否|有没有|到底).{0,5}(?:说|讲|问|表白)|"
                        r"(?:说过|讲过|提过|问过|说了|讲了|表白过).{0,12}(?:吗|么|[？?])")
OTHER_DETAIL = re.compile(r"怎么回|如何回|回复.{0,4}什么|具体时间|什么时候|几点|哪个项目|然后呢|接着呢")
INTERNAL_WORD = re.compile(r"\b(?:turns|archive|documents|library_request|library_user|library_reply|published_persona|main_lookup_notice)\b",re.ASCII|re.I)
NAME = re.compile(r"^(?:那|所以)?(?:我(?:应该|该)?(?:怎么|如何)(?:称呼|叫)你|你(?:的名字是|叫)(?:什么|啥)(?:名字)?|你是谁)[呀啊呢吗？?。！! ]*$")


def authorized(s,c,p):
    from .modes import egg_binding
    from persona_memory.sessions.api import authorize
    require(c["origin"]=="egg","须从记忆彩蛋进入","denied")
    event = s.event(c,p["user_event_ref"])
    snap = s.snapshot(c)
    binding = egg_binding(snap,c)
    require(not event.get("finished") and binding.get("user_event_ref")==event["ref"] and
            authorize(binding,{**c,"user_event_ref":event["ref"],"scope":"egg","purpose":"egg_reply"},c["at"])["allowed"],
            "这次馆藏查阅已结束","denied")
    return {**c,"user_event_ref":event["ref"]},binding,snap


def muted_sources(s,c,*,include_wrong=False):
    muted = {row["target"] for row in s.store.records(c,"feedback").values()
             if row.get("user_id")==c["user_id"] and (row.get("mute") or include_wrong and row.get("wrong"))}
    if muted:
        for key,plan in s.store.records(c,"followups").items():
            if key in muted and plan.get("user_id") == c["user_id"]:
                muted.update(ref for ref in (plan.get("source_ref"),plan.get("latest_ref")) if ref)
    return muted


def local_time(stamp):
    return instant(stamp).astimezone().isoformat(timespec="seconds") if stamp else stamp


# An inventory or count has no lookup key. Match the whole noun phrase so real names survive.
CATALOG_LIST = re.compile(r"(?:记忆|馆藏|目录)(?:里|中)?(?:到底)?有(什么|啥|哪些|哪几|几[条份项个种类件]|多少)([^，。？?]*)")
CATALOG_INVENTORY = re.compile(
    r"(?:(?:什么样的|有什么|什么|啥|哪(?:些|几|种|类|个)|几|多少|所有|全部|一些|任何|相关|的|"
    r"些|个|条|份|种|类|项|东西|内容|条目|记录|附件|资料|信息|记忆|文件|项目|工作区|事情|数量|总数))+"
)

def catalog_subject(text):
    if not re.search(r"长期记忆|活跃记忆|馆藏|目录|哪个工作区|哪个项目|哪个区",text):
        return ""
    if CATALOG_LIST.search(text):
        return ""
    version=re.search(r"(?<![A-Za-z0-9])v?\d+(?:\.\d+)+(?:[-_][A-Za-z0-9]+(?:[.-][A-Za-z0-9]+)*)?",text,re.I)
    if version:
        return version[0]
    phrase=QUOTED.search(text)
    if phrase and not MAIN.search(text):
        quoted=phrase[1].strip()
        return "" if CATALOG_INVENTORY.fullmatch(quoted) else quoted
    match=re.search(r"(?:记忆|馆藏|目录)(?:里|中)?(?:是否|到底)?(?:有没有|有|能查到|记着)(.{1,48}?)(?:吗|呢|[？?。]|$)",text)
    if not match:
        match=re.search(r"(?:查(?:一?下|查)?|核对|查证|找找)?\s*([^\s，。？?]{1,40}?)(?:是否|究竟|到底)?在(?:哪个工作区|哪个项目|长期记忆|其他目录)",text)
    if not match:
        return ""
    subject=match[1].strip("「」“”‘’《》 ")
    subject=re.sub(r"^(?:关于|有关)\s*","",subject).strip()
    subject=re.sub(r"的(?:相关)?(?:记录|信息|内容|附件|资料|条目|文件)$","",subject).strip()
    return "" if not subject or CATALOG_INVENTORY.fullmatch(subject) else subject


def inventory_material(s,c,event,snap):
    """Supply a first page of checked catalogue entries to the ordinary librarian turn."""
    from .worker_files import document_view
    page=document_view(s,c,{"action":"search","query":""},snap,long_term=True,overview=True)
    blocked=muted_sources(s,c,include_wrong=True)
    examples=[]
    seen=set()
    for entry in page["documents"]:
        path=entry["path"]
        if entry["kind"] not in ("附件批注","长文本摘录","活跃记忆"):
            continue
        group=path.rsplit("/",1)[0] if entry["kind"] in ("附件批注","长文本摘录") and path.count("/")>=3 else path
        if group in seen:
            continue
        doc=document_view(s,c,{"action":"read","path":path},snap)["documents"][0]
        refs=[src["ref"] for src in doc.get("sources",())]
        if not refs or blocked.intersection(refs):
            continue
        hits=[s.store.mood_witness(c,ref) for ref in refs]
        if not all(hit and not hit.get("missing") and not hit.get("restricted") and
                   not any(m["memory_id"] in blocked for m,_ in hit.get("memories",())) for hit in hits):
            continue
        seen.add(group)
        if entry["kind"]=="活跃记忆":
            # The librarian is reading another speaker's record. Name the speaker outside the excerpt.
            detail=doc["text"].splitlines()[0][:140]
            examples.append("普通记忆（你的发言）：「"+detail+"」")
        else:
            description=doc["text"].partition("〕")[2] or doc["text"]
            examples.append(entry["kind"]+"："+description[:140])
        if len(examples)==3:
            break
    intro="这页长期记忆目录里有以下条目。"
    content=intro+"\n"+"\n".join(examples) if examples else "当前这一页没有可核实的普通记忆或附件，需要时可继续查阅目录。"
    return [{"role":"user","source":"active_item","source_ref":event["ref"],"role_id":c["role_id"],"content":content}]


def archive_attachment_lookup(s,c,event,binding,text):
    # The quotes in an explicit shelf lookup name a document, not a user's spoken words.
    quoted=QUOTED.search(text)
    if not quoted or not re.search(r"存封(?:记忆|区|目录|的附件|档案)|归档(?:的附件|资料|区|目录)",text):
        return None
    subject=quoted[1].strip()
    if not subject or CATALOG_INVENTORY.fullmatch(subject):
        return None
    access={**c,"user_event_ref":event["ref"]}
    rows,_=shelf_rows(s,access,binding,"archive",subject)
    for row in rows:
        if not row["text"].startswith(("〔附件来源：","〔长文本摘录：")):
            continue
        body=row["text"].partition("〕")[2]
        source=row["sources"][0]
        stamp=instant(source["at"]).astimezone().strftime("%Y-%m-%d %H:%M")
        place="，来自「"+source["project_name"]+"」工作区" if source.get("project_name") else ""
        reply=f"查到了「{subject}」的存封附件{place}，来源时间是 {stamp}（本地时间）。\n"+body
        event["catalog_reply"]=reply
        return [{"role":"user","source":"active_item","source_ref":event["ref"],"role_id":c["role_id"],"content":reply}]
    return None


def located(s,c,event,binding,snap,subject):
    from .worker_files import document_view
    found=document_view(s,c,{"action":"search","query":subject},snap,long_term=True)["documents"]
    if found:
        first=found[0]
        doc=document_view(s,c,{"action":"read","path":first["path"]},snap)["documents"][0]
        locations=list(dict.fromkeys(src["project_name"] for src in doc.get("sources",[]) if src.get("project_name")))
        place="，来自"+"、".join("「"+p+"」工作区" for p in locations) if locations else ""
        kind="附件" if first["kind"]=="附件批注" else "记录"
        reply=f"长期记忆里有提到「{subject}」的{kind}{place}。"
        if doc.get("sources") and doc["sources"][0].get("at"):
            stamp=instant(doc["sources"][0]["at"]).astimezone().strftime("%Y-%m-%d %H:%M")
            reply+=f"这份{kind}的来源时间是 {stamp}（本地时间）。"
    else:
        rows=document_view(s,c,{"action":"search","query":subject},snap)["documents"]
        turns,_=shelf_rows(s,{**c,"user_event_ref":event["ref"]},binding,"turns",subject,limit=2)
        reply=f"我在当前能查阅的长期记忆里没找到「{subject}」。"
        if turns:
            reply+="公开对话里有提到，来自「"+turns[0]["project"]+"」工作区。"
        elif rows:
            reply+="在"+rows[0]["path"].split("/")[0]+"里查到了相关记录。"
    event["catalog_reply"]=reply
    return [{"role":"user","source":"active_item","source_ref":event["ref"],"role_id":c["role_id"],"content":reply}]


def safe_turn(s,c,turn,muted):
    witness=s.store.mood_witness(c,turn["user_event_ref"])
    if (not witness or witness.get("missing") or witness.get("restricted")
            or turn["user_event_ref"] in muted
            or any(m["memory_id"] in muted for m,_ in witness.get("memories",()))):
        return None
    reply=turn["assistant_text"]
    # A later reply can repeat a source which has since been muted or withdrawn.
    for basis in (*turn.get("memory_basis",()),*turn.get("hot_context_sources",())):
        hit=s.store.mood_witness(c,basis["ref"])
        if (basis["ref"] in muted or basis["target"] in muted or not hit or not hit.get("text")
                or hit.get("restricted") or any(m["memory_id"] in muted for m,_ in hit.get("memories",()))):
            reply=""
            break
    return {"ref":turn["user_event_ref"],"project":witness["project"] or "项目未登记",
            "session":turn["session_id"],"at":local_time(witness["at"]),"user":witness["text"],"assistant":reply}


def archive_entry(s,c,row,muted):
    if row.get("status")!="current" or row.get("storage")!="archived" or not apply_validity(row,c["at"]):
        return None
    attachment=row.get("attachment")
    refs=row.get("evidence_refs",[])
    if row["memory_id"] in muted or muted.intersection(refs):
        return None
    if attachment:
        ref=row.get("source",{}).get("ref")
        if row.get("attachment_hidden") or attachment.get("source_user")!=c["user_id"] or not ref or ref in muted:
            return None
        refs=list(dict.fromkeys([ref,*refs]))
    if not refs or any(a.get("action")=="correct" for a in row.get("action_history",[])):
        return None
    if attachment:
        hits=[s.store.mood_witness(c,ref,archive_media=True) for ref in refs]
        if not all(hit and not hit.get("missing") and not hit.get("restricted") for hit in hits):
            return None
        body=passage(row)
    else:
        hits=[s.store.mood_witness(c,ref) for ref in refs]
        if not all(hit and hit.get("text") for hit in hits):
            return None
        words={ref:hit["text"] for ref,hit in zip(refs,hits)}
        body,_=supported_passage(row,words)
    if body:
        return {"text":body,"sources":[{"ref":ref,"at":local_time(hit["at"]),"project_name":hit["project"]}
                                      for ref,hit in zip(refs,hits)]}


def shelf_rows(s,c,binding,shelf,query="",*,key=None,offset=0,limit=5,recent=False,spoken=False,project=""):
    from itertools import islice
    gap=sharing_query(query) if c["origin"]=="egg" and not spoken else None
    stream=_shelf_matches(s,c,binding,shelf,query,key,recent,spoken,project)
    first=next(stream,None)
    if first is None and gap:
        stream=_shelf_matches(s,c,binding,shelf,"",key,recent,False,project,gap)
        first=next(stream,None)
    if first is None:
        return [],False
    from itertools import chain
    page=list(islice(chain((first,),stream),offset,offset+limit+1))
    return page[:limit],len(page)>limit


def _shelf_matches(s,c,binding,shelf,query,key,recent,spoken,project,gap=None):
    # Filter and authorize each record before applying offsets or exposing matches.
    cursor=0
    terms=query.casefold().split()
    muted=muted_sources(s,c,include_wrong=shelf=="archive")
    while True:
        rows=s.store.library_rows(c,shelf,terms[0] if terms else "",key,cursor,32,binding["main_session_id"],recent)
        for item_id,row in rows:
            if shelf=="turns":
                item=safe_turn(s,c,row,muted)
            else:
                item=archive_entry(s,c,row,muted)
            if not item:
                continue
            if project and item.get("project","").casefold()!=project.casefold():
                continue
            if spoken and not any(query in item[field] for field in ("user","assistant")):
                continue
            searchable=" ".join((item.get("user",""),item.get("assistant",""),item.get("project",""),item.get("text",""),
                                 *(v.get("project_name") or "" for v in item.get("sources",[])))).casefold()
            if not all(term in searchable for term in terms):
                continue
            if not gap or gap.search(searchable):
                yield {"id":item_id,**item}
        if len(rows)<32:
            break
        cursor+=len(rows)



def read(s,c,p):
    from .worker_files import document_view
    c,binding,snap=authorized(s,c,p)
    event=s.event(c,p["user_event_ref"])
    event["consulted_library"]=True
    shelf=p.get("shelf","turns")
    action,query,offset=p.get("action"),p.get("query",""),p.get("offset",0)
    require(shelf in ("turns","archive","documents") and action in ("search","read") and
            isinstance(query,str) and len(query)<=120 and type(offset) is int and 0<=offset<=10_000_000,"馆藏查询格式无效")
    if shelf=="documents":
        result=document_view(s,c,p,snap)
        for doc in result["documents"]:
            doc["sources"]=[{**src,"at":local_time(src["at"])} if src.get("at") else src
                            for src in doc["sources"]] if "sources" in doc else []
        return result
    key=p.get("id") if action=="read" else None
    require(action!="read" or isinstance(key,str) and 0<len(key)<=160,"需要资料编号")
    rows,more=shelf_rows(s,c,binding,shelf,query,key=key,offset=0 if key else offset,spoken=bool(p.get("spoken")) and shelf=="turns")
    if key:
        require(rows,"没有仍可查阅的这份资料","not_found")
    documents=[]
    for row in rows:
        if shelf=="turns":
            refs=event.setdefault("library_refs",[])
            if row["ref"] not in refs and len(refs)<8: refs.append(row["ref"])
            out={k:row[k] for k in ("id","ref","project","at","session")}
            if key:
                out.update(user=row["user"][offset:offset+900],assistant=row["assistant"][offset:offset+900])
                if max(len(row["user"]),len(row["assistant"]))>offset+900:
                    out["next_offset"]=offset+900
            else:
                out["user"]=row["user"][:130]
        else:
            out={**row,"text":row["text"][offset:offset+1200] if key else row["text"][:140]}
            if key and len(row["text"])>offset+1200:
                out["next_offset"]=offset+1200
        documents.append(out)
    return {"documents":documents,**({"next_offset":offset+len(rows)} if not key and more else {})}


def excerpts(c,rows,phrase=""):
    out=[]
    for row in rows:
        meta={"role":"user","source_ref":row["ref"],"role_id":c["role_id"],"project":row["project"],
              "spoken_at":local_time(row["at"]),"session":row["session"]}
        for field,source in (("user","library_user"),("assistant","library_reply")):
            line=row[field]
            if line.strip():
                # Keep a late literal in the excerpt, without changing its spelling.
                start=max(0,line.find(phrase)-60) if phrase and len(line)>420 else 0
                out.append({**meta,"source":source,"content":line[start:start+420]})
    return out


def reopen(s,c,event,binding,refs):
    # Resolve the sources again, in case the user withdrew one since the last reply.
    verified=[]
    for ref in refs[:5]:
        witness=s.store.mood_witness(c,ref)
        if witness and witness.get("text") and not witness.get("restricted"):
            rows,_=shelf_rows(s,{**c,"user_event_ref":event["ref"]},binding,"turns",
                              key=stable_id("turn",witness["session_id"],ref),limit=1)
            verified.extend(rows)
    return excerpts(c,verified)


def verify_previous(s,c,event,binding,snap,history):
    # Re-run the user's original lookup, including a miss, across successive
    # challenges. Never derive a query or an attribution from egg assistant prose.
    for turn in reversed(history):
        asked=turn["user_text"]
        consulted=turn.get("consulted_library")
        main=bool(MAIN.search(asked))
        if QUOTED.search(asked) and (consulted or main):
            return materials(s,c,event,binding,snap,question=asked),main
        if not consulted:
            break
        if FOLLOW.search(asked) and not (main or PROFILE.search(asked) or LIBRARY.search(asked)):
            continue
        if turn.get("library_refs"):
            return reopen(s,c,event,binding,turn["library_refs"]),True
        if main:
            return materials(s,c,event,binding,snap,question=asked),True
        break
    return [],False


def character_name(short):
    lines=short.replace("\\#","#").strip().splitlines()
    if not lines:
        return ""
    first=lines[0].strip("# *").strip()
    title=TITLE.fullmatch(first)
    if title and TITLE_NAME.fullmatch(title[1].strip()):
        return title[1].strip()
    for line in lines:
        plain=line.strip("# *").strip()
        prefix=NAME_DECLARATION.match(plain)
        if prefix:
            name=re.split(r'[，,。！？!?：:；;」”』"（(\n]',plain[prefix.end():].lstrip(' \t「“『"'),1)[0].strip()
            if TITLE_NAME.fullmatch(name):
                return name
    return ""


def materials(s,c,event,binding,snap,*,question=None):
    from .conversation import profile_snapshot
    from persona_memory.persona.api import render_profile
    text=event["text"] if question is None else question
    if question is None:
        archived=archive_attachment_lookup(s,c,event,binding,text)
        if archived:
            return archived
    if (not QUOTED.search(text) and librarian_reading(text)
            and not re.search(r"长期记忆|馆藏|存封|目录",text)):
        from .attachments import recent_shared
        rows=recent_shared(s,c,event)
        reply="我在当前可查阅的记忆里没有找到这次分享的长文本。"
        if rows:
            row=rows[0]
            stamp=instant(row["first_user_evidence_at"]).astimezone().strftime("%Y-%m-%d %H:%M")
            project=row["source"].get("project_name") or "未登记"
            reply=f"记得。你在「{project}」工作区分享过《{row['attachment']['name']}》，来源时间是 {stamp}（本地时间）。\n"+row["body"]
        if question is None:
            event["catalog_reply"]=reply
        return [{"role":"user","source":"active_item","source_ref":event["ref"],"role_id":c["role_id"],"content":reply}]
    subject=catalog_subject(text)
    if subject:
        return located(s,c,event,binding,snap,subject)
    overview=CATALOG_LIST.search(text)
    if (overview and re.search(r"长期记忆|活跃记忆|馆藏",text)
            and CATALOG_INVENTORY.fullmatch("".join(overview.groups()).rstrip("吗呢呀啊 "))):
        if question is None:
            event["catalog_inventory"]=True
        return inventory_material(s,c,event,snap)
    scope=PROJECT.search(text)
    project=(scope[1] or scope[2]) if scope else ""
    if project in {"哪个","别的","其他","另一个","上一个","不同","各个","这个"}:
        project=""
    # A quoted project is a location filter, not a spoken phrase.
    quote=next((m[1] for m in QUOTED.finditer(text) if m[1].strip() and not
                (scope and scope.start()<=m.start()<scope.end())), "")
    main=MAIN.search(text)
    profile_request=PROFILE.search(text)
    library_request=LIBRARY.search(text)
    published=snap["profiles"].get("current",{})
    name=character_name(published.get("initial_preview",published.get("text","")))
    mentions_role=bool(name and name.casefold() in text.casefold())
    if not (profile_request or main or library_request or quote or mentions_role):
        return []
    out=[]
    if profile_request or main or quote or mentions_role:
        profile=render_profile(profile_snapshot(s,c,snap),c["at"],with_identity=True)
        if profile["roleplay_active"]:
            out.append({"role":"user","source":"published_persona","source_ref":"current-profile",
                        "role_id":c["role_id"],"content":profile["character_text"]})
    if not (quote or main or library_request):
        return out
    access={**c,"user_event_ref":event["ref"]}
    rows,_=shelf_rows(s,access,binding,"turns",quote or project,project=project,
                      spoken=bool(quote),limit=3,recent=True)
    if quote and len(rows)==1:
        # The isolated model can verify this target only when the quoted words
        # uniquely identify one speaker in one visible turn.
        asked=QUOTED.sub("「…」",text)
        sincerity=bool(SINCERITY.search(asked))
        speakers=[source for field,source in (("user","library_user"),("assistant","library_reply"))
                  if quote in rows[0][field]]
        speech=main or re.search(r"说|讲|表白",asked)
        if (len(speakers)==1 and (QUOTE_CHECK.search(asked) or speech and (sincerity or VERIFY.search(asked)))
                and not OTHER_DETAIL.search(event["text"]) and (question is None or VERIFY.search(event["text"]))):
            event["main_quote_check"]={"quote":quote,"source_ref":rows[0]["ref"],
                                       "source":speakers[0],"asks_sincerity":sincerity}
    if not rows and (quote or main):
        where=f"「{project}」项目的" if project else ""
        which=f"包含「{quote}」的" if quote else ""
        note=f"本轮未查到{where}{which}公开主线实录。请勿补写引语或档案。"
        out.append({"role":"user","source":"main_lookup_notice","source_ref":event["ref"],
                    "role_id":c["role_id"],"content":note})
        if quote and main:
            rows,_=shelf_rows(s,access,binding,"turns",project,project=project,limit=3,recent=True)
    out.extend(excerpts(c,rows,quote))
    return out
