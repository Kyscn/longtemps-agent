"""Ground associations in distinct, attributable public statements about the same subject."""
import re
from collections import defaultdict

from .consolidation.grounding import direct_statement
from .retrieval.material import supported_detail
from .store.index import apply_validity
from .store.common import timestamp


_VENUE_KEYS = {"venue_name", "restaurant_name", "shop_name", "店名", "餐厅名"}
_NAMED_KEYS = _VENUE_KEYS | {"project_name", "person_name", "organization", "location", "place_name"}
_GENERIC = {"我", "你", "用户", "主人", "这里", "那里", "今天", "昨天", "前天", "聚餐", "吃饭", "餐厅", "食堂",
            "饭店", "面馆", "项目", "工作", "验收编号", "编号", "项目验收", "同事", "朋友", "上次", "这次", "店名", "地点"}
_VENUE = re.compile(r"餐厅|餐馆|饭店|饭馆|食堂|食府|面馆|面店|食坊|烧烤|寿司|小馆|料理|酒楼|茶楼|咖啡|小吃|店$")
_REFERENCE = re.compile(r"(?:那|这|上次那|之前那|同一)(?:一)?家(?:[\u4e00-\u9fff]{0,3}?(?:餐厅|店|餐馆|饭店|面馆))?|那间(?:店|餐厅)")
_OTHER = re.compile(r"(?:另一|别的|第二|新的)家|换.{0,2}一家")


def _name(value):
    return isinstance(value, str) and 2 <= len(value) <= 45 and value not in _GENERIC and not (
        value.isdigit() or _REFERENCE.fullmatch(value) or re.search(r"[\r\n。！？!?]", value))


def _anchors(memory, ref, text):
    candidates = {}
    for attribute in memory.get("attributes", []):
        value, key = attribute.get("value"), attribute.get("key")
        if attribute.get("evidence") == ref and attribute.get("polarity") == "affirmed" and key in _NAMED_KEYS and _name(value):
            candidates[value] = "venue" if key in _VENUE_KEYS or _VENUE.search(value) else "entity"
    for value in memory.get("entities", []):
        if _name(value):
            candidates.setdefault(value, "venue" if _VENUE.search(value) else "entity")
    return {name: kind for name, kind in candidates.items() if direct_statement(text, name)}


def association_passage(memory, ref, entity, text, quotes=()):
    """A link must belong to the attested sentence behind this individual proposal."""
    for sentence in re.findall(r"[^。！？!?\n]+[。！？!?]*", text):
        statement = sentence.rstrip("。！？!?").strip()
        if not statement or sentence.endswith(("？","?")):
            continue
        if entity not in statement and (not _REFERENCE.search(statement) or _OTHER.search(statement)):
            continue
        if quotes and not any(span["ref"]==ref and (
                span["quote"].rstrip("。！？!?") in statement or statement in span["quote"]) for span in quotes):
            continue
        detail = supported_detail(memory,{ref:sentence})
        if detail:
            return detail
    return ""


def catalogue(role, memories, evidence, revoked=()):
    """Build only from active documents. A resolved pronoun needs a still-live independent anchor."""
    groups = defaultdict(dict)
    deferred = []
    for m in memories:
        if m.get("storage") != "active" or m.get("status") != "current" or m.get("role_id") != role:
            continue
        if m.get("kind") not in {"event","fact","preference","agreement"}:
            continue
        refs = set(m.get("evidence_refs", [])) | {a.get("evidence") for a in m.get("attributes", [])}
        for ref in sorted(r for r in refs if r and r not in revoked):
            ev = evidence.get(ref, {})
            if (ev.get("origin") != "main" or ev.get("speaker") != "user" or ev.get("role_id") != role or
                    not ev.get("user_id") or not ev.get("session_id") or not ev.get("at") or not ev.get("text") or
                    ev.get("status", "current") != "current" or ev.get("completed") is False):
                continue
            witnesses = {ref: ev["text"]}
            detail = supported_detail(m, witnesses)
            if not detail:
                continue
            # A note about a named venue can carry an independently grounded evaluation.
            for attr in m.get("attributes", []):
                value = attr.get("value")
                if (attr.get("evidence")==ref and attr.get("key") in {"user_reported_taste","评价","感受"}
                        and isinstance(value,str) and value not in detail):
                    taste = supported_detail(m,witnesses,value)
                    if taste and taste != detail:
                        detail = (detail + taste)[:180]
            node = {"memory_id":m["memory_id"], "ref":ref, "session":ev["session_id"], "at":ev["at"],
                    "project_id":ev.get("project_id"), "project":ev.get("project_name"), "detail":detail,
                    "event_date":m.get("event_date"), "first_user_evidence_at":m.get("first_user_evidence_at"),
                    "valid_from":m.get("valid_from"), "valid_to":m.get("valid_to")}
            anchors = _anchors(m,ref,ev["text"])
            user = groups[ev["user_id"]]
            for name, kind in anchors.items():
                # Independent sentences in one turn may describe unrelated objects.
                # Keep an entity only when its own supported projection names it.
                named_detail = detail if name in detail else supported_detail(m,witnesses,name)
                if not named_detail:
                    continue
                item = user.setdefault(name, {"kind":kind,"members":[]})
                if kind == "venue":
                    item["kind"] = kind
                item["members"].append({**node,"detail":named_detail})
            for link in m.get("association_links", []):
                if link["ref"]==ref and link["entity"] not in anchors and _REFERENCE.search(ev["text"]):
                    passage = association_passage(m,ref,link["entity"],ev["text"])
                    if passage:
                        deferred.append((ev["user_id"],link,{**node,"detail":passage}))
    # Only allow one hop. A chain of model inferences is not independent corroboration.
    anchors = {(uid,name,n["ref"]):n for uid,user in groups.items() for name,g in user.items() for n in g["members"]}
    for uid,link,node in deferred:
        anchor = anchors.get((uid,link["entity"],link["previous_ref"]))
        if anchor and timestamp(anchor["at"]) < timestamp(node["at"]):
            groups[uid][link["entity"]]["members"].append({**node, "anchor_ref":anchor["ref"]})
    for user in groups.values():
        for g in user.values():
            g["members"].sort(key=lambda n:(timestamp(n["at"]),n["ref"],n["memory_id"]))
    return dict(groups)


def _priority(node, ctx):
    if node["session"] == ctx["session_id"]:
        return 2
    return int(bool(node["project_id"] and node["project_id"]==ctx.get("project_id")))


def linked(groups):
    return {name:g for name,g in groups.items() if len({n["ref"] for n in g["members"]}) >= 2}


def published_groups(index):
    groups = index["groups"]
    if index.get("as_of"):
        groups = live_groups(groups,{"at":index["as_of"]})
    return linked(groups)


def live_groups(groups, ctx, *, visible=None):
    result = {}
    at = timestamp(ctx["at"])
    for name,group in groups.items():
        members = [n for n in group["members"] if timestamp(n["at"]) <= at and apply_validity(n, at.isoformat())
                   and (visible is None or visible(n["memory_id"]))]
        anchors = {n["ref"] for n in members if not n.get("anchor_ref")}
        members = [n for n in members if not n.get("anchor_ref") or n["anchor_ref"] in anchors]
        if members:
            result[name] = {**group,"members":members}
    return result


def choose(groups, ctx, text, recent):
    """Use only the user's own recent topic to resolve a demonstrative."""
    names = [n for n in groups if n in text]
    if names:
        return names, []
    if not _REFERENCE.search(text) or _OTHER.search(text):
        return [], []
    venues = [n for n,g in groups.items() if g["kind"]=="venue"]
    for turn in reversed(recent):
        if turn.get("user_id") != ctx["user_id"] or turn.get("origin")!="main":
            continue
        mentioned = [n for n in venues if n in turn["user_text"]]
        if mentioned:
            return (mentioned, []) if len(mentioned)==1 else ([], sorted(mentioned))
    if not venues:
        return [], []
    scores = {n:max(_priority(m,ctx) for m in groups[n]["members"]) for n in venues}
    best = sorted(n for n in venues if scores[n] == max(scores.values()))
    return (best, []) if len(best)==1 else ([], best)


def recent_members(group,ctx):
    members = sorted(group["members"],key=lambda n:(_priority(n,ctx),timestamp(n["at"])),reverse=True)
    seen = set()
    selected = []
    for n in members:
        if n["ref"] not in seen:
            selected.append(n)
            seen.add(n["ref"])
        if len(selected)==3:
            break
    return selected


_VISIT = re.compile(r"(?:我|我们|今天|昨天|前天|昨晚|今晚|昨儿|今早|刚刚|刚才|刚|中午|晚上|上午|下午|又|还|再|也|才|特地|专程|"
                    r"去|去了|去过|到了|到|回到|在)*@(?:吃了?饭|吃了?面|吃了?顿饭|吃过饭|用餐|吃东西)?[了啦啊呀呢哦]*[。！!～~]*")
_REVIEW = re.compile(r"以前|之前|先前|前几次|前两次|上几次|那几次|这几次|历次|几回|回顾|复盘|先后")
_FEEDBACK = re.compile(r"怎么[样说]|如何|吃得|感觉|感受|评价|反馈|印象|提过什么|说过什么|记得什么|有何不同|有什么变化")
_OBSERVATION = re.compile(r"太[咸淡辣甜酸硬软]|[好难]吃|煮得|味道|分量|份量|排队|等了|口感|菜量|服务|觉得|喜欢|满意")


def _visit_intent(text,names):
    here = text.strip()
    for name in sorted(names,key=len,reverse=True):
        here = here.replace(name,"@")
    here = _REFERENCE.sub("@",here)
    if here.count("@")!=1:
        return ""
    if _VISIT.fullmatch(here) and re.search(r"去|到|吃|用餐",here):
        return "visit"
    if len(here)<=48 and _REVIEW.search(here) and (_FEEDBACK.search(here) or re.search(r"回顾|复盘",here)) and not re.search(
            r"编[个写]|假如|假设|帮我订|多少钱|几点|哪天|哪一天|是否开门|你(?:自己|本人|上次|之前|以前)?(?:去过|吃过|尝过|喜欢|觉得)|"
            r"[，,；;。].*(?:帮|订|安排|另外|顺便)",here):
        return "review"
    return ""


def _spoken_feedback(node,name,snap,venues):
    ref = node["ref"]
    memory = snap["memories"].get(node["memory_id"],{})
    original = snap["evidence"].get(ref,{}).get("text","")
    values = [a.get("value") for a in memory.get("attributes",()) if a.get("evidence")==ref and
              a.get("key") in {"user_reported_taste","评价","感受","口味","反馈"} and isinstance(a.get("value"),str)]
    for sentence in re.findall(r"[^。！？!?\n]+[。！？!?]*",original):
        if not (name in sentence or node.get("anchor_ref") and _REFERENCE.search(sentence)):
            continue
        if any(v!=name and v in sentence for v in venues) or sentence.endswith(("?","？")):
            continue
        if not supported_detail(memory,{ref:sentence}):
            continue
        clauses = [t.strip() for t in re.split(r"[，,；;。！!]",sentence) if t.strip()]
        for clause in clauses:
            if not (any(v and v in clause for v in values) or _OBSERVATION.search(clause)):
                continue
            if len(clause)>85 or not direct_statement(sentence,clause):
                continue
            # Keep a literal excerpt with its negation and speaker. Quoted secondhand claims
            # remain attributed to the original speaker even when the reporting verb precedes a comma.
            if re.search(r"(?:说|告诉我|听说|听见)[，,：:“「『]",sentence) and clause!=sentence.rstrip("。！!"):
                clause = sentence.rstrip("。！!")
            return clause if len(clause)<=110 else ""
    return ""


def _venue_answer(groups,names,ambiguous,ctx,event,snap):
    venues = [n for n,g in groups.items() if g["kind"]=="venue"]
    intent = _visit_intent(event["text"],venues)
    if not intent:
        return None
    if ambiguous:
        return {"kind":"venue","status":"ambiguous","candidates":ambiguous[:4],"more":len(ambiguous)>4}
    if not names and _REFERENCE.search(event["text"]):
        return {"kind":"venue","status":"unknown"}
    if len(names)!=1 or names[0] not in venues:
        return None
    name = names[0]
    nodes = sorted(groups[name]["members"],key=lambda n:(timestamp(n["at"]),_priority(n,ctx)),reverse=True)
    records = []
    seen_times,seen_refs,seen_words = set(),set(),set()
    for node in nodes:
        ref,at = node["ref"],timestamp(node["at"])
        if ref==event["ref"] or ref in seen_refs or at in seen_times:
            continue
        words = _spoken_feedback(node,name,snap,venues)
        if not words or words in seen_words:
            continue
        records.append({"speaker":"user","excerpt":words,"spoken_at":node["at"],"ref":ref})
        seen_times.add(at);seen_refs.add(ref);seen_words.add(words)
        if len(records)==2:
            break
    if len(records)==2:
        return {"kind":"venue","status":"found","venue":name,"intent":intent,"records":records[::-1],
                "explicit_name":name in event["text"]}
    return None


def projection(service,ctx,event,snap=None,*,verified_only=False):
    if event.get("user_statement_lookup") and snap is None:
        return {}
    groups = service.store.association_groups(ctx)
    muted=event.get("mute_for_round",())
    if muted:
        groups={name:{**g,"members":[n for n in g["members"] if n["memory_id"] not in muted and n["ref"] not in muted]}
                for name,g in groups.items()}
        groups={name:g for name,g in groups.items() if g["members"]}
    names, ambiguous = choose(groups,ctx,event["text"],event.get("recent_public",[]))
    result = {}
    if snap is not None:
        answer = _venue_answer(groups,names,ambiguous,ctx,event,snap)
        if answer:
            result["verified_answer"] = answer
    # The requested user statement already shares the round's public material
    # budget. Unmetered summaries from other conversations cannot establish it.
    if verified_only or event.get("user_statement_lookup"):
        return result
    if ambiguous:
        result["related_memory"] = "有几个可能的店名，先问用户指哪家：" + "、".join(ambiguous[:4]) + "。"
        return result
    sections = []
    for name in names[:2]:
        nodes = recent_members(groups[name],ctx)
        if len(nodes) < 2 and not _REFERENCE.search(event["text"]):
            continue
        lines = [f"同一对象「{name}」的相关记录。以下是不同来源的回顾，只在与当前话题有关时使用。"]
        for n in nodes:
            event.setdefault("association_refs",{})[n["memory_id"]]=n["ref"]
            when = timestamp(n["at"]).astimezone().strftime("%Y-%m-%d")
            date = f"，事情日期 {n['event_date']}" if n.get("event_date") else ""
            lines.append(f"- {when} 发言（{n.get('project') or '项目未登记'}{date}），用户当时提到：{n['detail']}")
        sections.append("\n".join(lines))
    if sections:
        result["related_memory"] = "\n".join(sections)
    return result


def read(service,ctx,event):
    return projection(service,ctx,event).get("related_memory","")


def worker_candidates(service,ctx,writable,history):
    candidates = []
    for turn in writable:
        c = {**ctx,"session_id":turn["session_id"],"user_id":turn["user_id"],
             "project_id":turn.get("project_id"),"at":turn["at"]}
        groups = service.store.association_groups(c)
        recent = [t for t in history if t["session_id"]==turn["session_id"] and t["turn"]<turn["turn"]][-2:]
        names,_ = choose(groups,c,turn["user_text"],recent)
        for name in names[:2]:
            # Only directly named sources are valid anchors for another inferred link.
            direct = [n for n in groups[name]["members"] if not n.get("anchor_ref") and n["ref"]!=turn["user_event_ref"]]
            for n in recent_members({"members":direct},c):
                candidates.append({"ref":turn["user_event_ref"], "entity":name, "previous_ref":n["ref"],
                                   "prior":n["detail"], "at":n["at"], "project":n["project"]})
                if len(candidates)==24:
                    return candidates
    return candidates
