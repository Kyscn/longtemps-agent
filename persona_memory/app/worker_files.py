"""Job-bound document reads and versioned, evidence-backed notes. No model-supplied OS path is opened."""
from pathlib import PurePosixPath
import re
import unicodedata

from .common import change, digest, instant, require, stable_id
from persona_memory.retrieval.material import supported_passage
from persona_memory.store.index import apply_validity
from persona_memory.workspaces.disk import RoleDisk, safe_component
from persona_memory.workspaces.layout import relative_path


_FILING_WORDS = re.compile(r"工作|资料|回访|复访|关联|观察|笔记|记录|记忆|整理|备忘|待办|索引|清单|待复核|复核|偏好|经历|"
                           r"学习|餐饮|美食|旅行|档案|文档|手记|项目|摘要|交接|草稿|notes?|references?|[\s_\-.]", re.I)


def _grounded_name(path, lines):
    # The filename is also visible output. A named subject in it must stay grounded
    # when a source is withdrawn, just as a factual line in the document must.
    words = [*PurePosixPath(path).parts[1:-1],PurePosixPath(path).stem]
    source = "\n".join(line["text"] for line in lines).casefold()
    return all(not (label := _FILING_WORDS.sub("",word).casefold()) or label in source for word in words)


def working_path(path):
    require(isinstance(path,str) and 0 < len(path) <= 128 and "\\" not in path, "工作资料路径无效")
    parts = path.split("/")
    require(".." not in parts and not path.startswith("/") and not re.match(r"^[A-Za-z]:/",path),"工作资料路径无效")
    require(2 <= len(parts) <= 4 and parts[0]=="工作资料" and all(p and not p.startswith(".") for p in parts)
            and PurePosixPath(path).suffix.lower() in {".md",".txt"}, "只能在角色工作资料中保存文本文档", "denied")
    require(not re.fullmatch(r"user-[0-9a-f]{24}", parts[1],re.I),"该目录属于用户隔离区","denied")
    for part in parts:
        safe_component(part)
    return path


def note_key(role,user,path):
    return stable_id("note",role,user,unicodedata.normalize("NFC",path).casefold())


def projected_entries(note, memories, evidence, at, blocked):
    visible = []
    for line in note.get("entries",[]):
        ref = line["ref"]
        memory = memories.get(line["memory_id"],{})
        ev = evidence.get(ref,{})
        if (not memory or memory.get("storage")!="active" or memory.get("status")!="current"
                or memory.get("role_id")!=note["role_id"] or not apply_validity(memory,at)
                or ref in blocked or ref not in memory.get("evidence_refs",())
                or not ev.get("text") or ev.get("origin")!="main" or ev.get("speaker")!="user"
                or ev.get("status","current")!="current" or ev.get("completed") is False
                or ev.get("user_id")!=note["user_id"] or ev.get("role_id")!=note["role_id"]):
            continue
        detail,original = supported_passage(memory,{ref:ev["text"]},line["match"])
        if line["text"] in (detail,original):
            visible.append(line)
    return visible if _grounded_name(note["path"],visible) else []


def _memory_lines(memory, evidence, role, user, at, blocked, focus=""):
    result = []
    for ref in memory.get("evidence_refs",()):
        ev = evidence.get(ref,{})
        if (ref in blocked or ev.get("user_id")!=user or ev.get("role_id")!=role or ev.get("origin")!="main"
                or ev.get("speaker")!="user" or ev.get("status","current")!="current" or ev.get("completed") is False
                or not ev.get("text") or memory.get("status")!="current" or memory.get("storage")!="active"
                or not apply_validity(memory,at)):
            continue
        detail, original = supported_passage(memory,{ref:ev["text"]},focus)
        if detail:
            result.append({"ref":ref,"text":detail,"memory_id":memory["memory_id"]})
            if original and original!=detail:
                result.append({"ref":ref,"text":original,"memory_id":memory["memory_id"]})
    return result


def _registered(s,c,job_id):
    snap = s.snapshot(c)
    reg = snap["batches"].get(job_id,{})
    job = reg.get("job",{})
    require(c["origin"]=="worker" and reg.get("status")=="prepared" and reg.get("worker_session")==c["session_id"]
            and reg.get("worker_user","local-user")==c["user_id"]
            and job.get("role_id")==c["role_id"] and may_use_files(job), "只有当前角色已领取的工作任务可以访问资料", "denied")
    require(job["expected_epoch"]==snap["epoch"], "资料版本已更新","conflict")
    return snap


def may_use_files(job):
    return job.get("purpose")=="extract" or (job.get("purpose")=="profile" and job.get("profile_kind") in {"initial","habit","standing"})


def browse(s,c,p):
    snap = _registered(s,c,p["job_id"])
    return document_view(s,c,p,snap)


def document_view(s,c,p,snap,*,long_term=False,overview=False):
    """Shared, read-only view. Each caller validates its worker job or live library turn first."""
    from ..retrieval.media import passage
    from .librarian import muted_sources
    from .worker_views import governed_documents
    action, query = p["action"],p.get("query","")
    require(action in {"search","read"} and isinstance(query,str) and len(query)<=120,"无效的文档查询")
    requested = p.get("path","") if action=="read" else ""
    require(action!="read" or isinstance(requested,str) and 0 < len(requested) <= 200,"无效的文档路径")
    offset = p.get("offset",0)
    require(type(offset) is int and 0<=offset<=10_000_000,"页起点无效")
    from ..retrieval.inline_text import sharing_query
    matches,alternates=[],[]
    gap=sharing_query(query) if c["origin"]=="egg" and not p.get("spoken") else None
    terms=query.casefold().split() if c["origin"]=="egg" else [query.casefold()]
    disk = RoleDisk(s.workspace,c["role_id"])
    if requested:
        disk.business(requested)  # check reparse links, absolute paths, traversal, device names

    def emit(path, revision, kind, content, sources=()):
        if any(source.get("ref") in blocked for source in sources):
            return
        if long_term and not path.startswith("长期记忆/"):
            return
        if requested and path!=requested:
            return
        target=matches
        if not requested and query:
            normalized=(path+" "+kind+" "+content).casefold()
            if p.get("spoken") and query not in content:
                return
            if not all(term in normalized for term in terms):
                if not gap or not gap.search(normalized):
                    return
                target=alternates
        item = {"path":path, "revision":revision,"kind":kind}
        if requested:
            item.update(text=content[offset:offset+2400],sources=list(sources)[:8],offset=offset)
            if offset+2400<len(content):
                item["next_offset"] = offset+2400
        elif query:
            found = max((content.casefold().find(t) for t in terms),default=-1)
            if c["origin"]=="egg" and found>=0:
                item["excerpt"]=content[max(0,found-40):found+125]
            if found>=2400:
                item["match_offset"] = max(0,found-120)
        target.append(item)

    def finish():
        require(s.store.current_epoch(c)==snap["epoch"],"检索期间角色资料已更新","conflict")
        start = offset if action=="search" else 0
        entries=matches or alternates
        if overview:
            entries=[doc for doc in entries if doc["kind"] in ("活跃记忆","附件批注","长文本摘录")]
            first={}
            for doc in entries:
                first.setdefault(doc["kind"],doc)
            entries=[*first.values(),*(doc for doc in entries if doc not in first.values())]
        result = {"documents":entries[start:start+8]}
        if start+8<len(entries):
            result["next_offset"] = start+8
        return result

    current = snap["profiles"].get("current",{})
    cards = s.store.records(c,"memories",curated=True)
    muted = muted_sources(s,c)
    # Document excerpts can quote the whole source turn, including a muted sibling.
    muted_refs = set(muted)
    for mid in muted.intersection(cards):
        muted_refs.update(cards[mid].get("evidence_refs",()))
    blocked = set(current.get("revoked_refs",())) | muted_refs
    evidence = {ref:ev for ref,ev in s.store.records(c,"evidence").items()
                if ref not in blocked and ev.get("user_id")==c["user_id"] and ev.get("role_id")==c["role_id"]
                and ev.get("origin")=="main" and ev.get("speaker")=="user" and ev.get("completed") is not False
                and ev.get("status","current")=="current" and ev.get("at") and instant(ev["at"])<=instant(c["at"])}
    if c["origin"]=="worker":
        from ..retrieval.inline_text import personal_evidence
        evidence=personal_evidence(evidence,s.store.records(c,"turns").values())
    memories = {mid:m for mid,m in cards.items() if mid not in muted
                and not muted_refs.intersection(m.get("evidence_refs",()))
                and evidence.keys() & set(m.get("evidence_refs",()))}
    profiles = snap["profiles"]
    if muted:
        profiles = {**profiles,"current":{**current,"revoked_refs":sorted(blocked)}}
    view = {**snap,"profiles":profiles,"topic_table":c["topic_catalog"],"evidence":evidence,"memories":memories}
    for document in governed_documents(s,c,view,requested):
        emit(*document)
    if matches and requested:
        return finish()
    from persona_memory.associations import linked
    association_path = "长期记忆/关联记忆/" + ("关联记忆" if c["user_id"]=="local-user" else s.store._user_graph_key(c["user_id"])) + ".md"
    if not requested or requested==association_path:
        groups = s.store.association_groups(c)
        if blocked:
            groups = {name:{**group,"members":[n for n in group["members"] if n["ref"] not in blocked
                                              and n.get("anchor_ref") not in blocked and n.get("memory_id") not in muted]}
                      for name,group in groups.items()}
        clusters = linked(groups)
        if clusters:
            body = "\n".join(name+"："+ "；".join(n["detail"] for n in g["members"]) for name,g in clusters.items())
            refs = [{"ref":n["ref"],"at":n["at"],"project_name":n["project"],"session_id":n["session"]}
                    for g in clusters.values() for n in g["members"]]
            emit(association_path, snap["epoch"],"关联记忆",body,refs)
    by_ref = {}
    for m in memories.values():
        if m.get("storage")!="active" or m.get("status")!="current" or m.get("attachment_hidden"):
            continue
        path = relative_path("memory",m["memory_id"],m)
        if requested and path!=requested and not requested.startswith(("临时记忆/","潜意识/整理记录/")):
            continue
        attachment = m.get("attachment")
        if overview and m.get("parent_id"):
            continue
        inline=attachment and attachment.get("host_type")=="inline_text"
        if inline and c["origin"]!="egg":
            continue
        if attachment:
            ref = (m.get("source") or {}).get("ref")
            if attachment.get("source_user")!=c["user_id"] or ref not in evidence or not apply_validity(m,c["at"]):
                continue
            # Only the published text annotation is returned. The CAS id, paths,
            # raw media and user-supplied filesystem locations never cross this API.
            lines = [{"ref":ref,"text":passage(m),"memory_id":m["memory_id"]}]
        else:
            lines = _memory_lines(m,evidence,c["role_id"],c["user_id"],c["at"],blocked)
        if lines:
            for line in lines:
                by_ref.setdefault(line["ref"],[]).append(line)
            sources = [{"ref":ref, **{k:evidence[ref][k] for k in ("project_name","project_id","session_id","at") if k in evidence[ref]}}
                       for ref in dict.fromkeys(l["ref"] for l in lines)]
            emit(path,m["revision"],"长文本摘录" if inline else "附件批注" if attachment else "活跃记忆","\n".join(dict.fromkeys(l["text"] for l in lines)),sources)
    def past_document(kind,key,row,label,refs):
        lines = [line for ref in refs for line in by_ref.get(ref,())]
        if lines:
            path = relative_path(kind,key,row)
            if path:
                emit(path,row["revision"],label,"\n".join(dict.fromkeys(l["text"] for l in lines)),
                     [{"ref":r,"at":evidence[r]["at"],"project_name":evidence[r].get("project_name")}
                      for r in dict.fromkeys(l["ref"] for l in lines)])
    if not requested or requested.startswith("临时记忆/回合记录/"):
        keys = [stable_id("turn",evidence[ref]["session_id"],ref) for ref in by_ref]
        for location in s.store.source_file_locations(c,keys):
            ref = location["ref"]
            lines = by_ref[ref]
            row = evidence[ref]
            path = relative_path("turn",location["key"],location)
            emit(path,location["revision"],"用户发言来源","\n".join(dict.fromkeys(l["text"] for l in lines)),
                 [{"ref":ref,"at":row["at"],"project_name":row.get("project_name"),"session_id":row["session_id"]}])
    if not requested or requested.startswith("临时记忆/整理批次/"):
        for key,row in snap["batches"].items():
            if row.get("status")=="complete" and row.get("purpose")=="extract" and row.get("worker_user","local-user")==c["user_id"]:
                past_document("batch",key,row,"整理批次来源",row.get("source_refs",()))
    if not requested or requested.startswith("潜意识/整理记录/"):
        for key,row in snap["subconscious"].items():
            if row.get("kind")=="reflection" and row.get("confirmed") and row.get("origin")=="worker":
                refs = set()
                for link in row.get("observations",()):
                    memory = memories.get(link["memory_id"],{})
                    if (not memory or link.get("assertion_revision",0)!=memory.get("assertion_revision",0)
                            or link.get("content_digest")!=digest([memory["kind"],memory["body"]])):
                        continue
                    refs.update(ref for ref in link["refs"] if any(l["memory_id"]==link["memory_id"] for l in by_ref.get(ref,())))
                past_document("subconscious",key,row,"公开整理依据",sorted(refs))
    for note in s.store.records(c,"worknotes").values():
        if note["user_id"]!=c["user_id"] or (requested and note["path"]!=requested):
            continue
        lines = projected_entries(note,memories,evidence,c["at"],blocked)
        if lines or (requested==note["path"] and _grounded_name(note["path"],[])):
            emit(note["path"],note["revision"],"工作笔记","\n".join(l["text"] for l in lines),lines)
    if requested:
        require(matches,"没有可读的当前角色资料","not_found")
    return finish()


def apply_notes(s,c,snap,reg,output,edits):
    """Plan note changes in the extraction transaction using only still-current grounded facts."""
    require(isinstance(output,list) and len(output)<=3,"单个任务最多可变更三份工作资料")
    if not output:
        return [],[],[],[]
    memories = dict(s.store.records(c,"memories",curated=True))
    for edit in edits:
        if edit["collection"]=="memories":
            memories[edit["key"]] = edit["value"]
    existing = s.store.records(c,"worknotes")
    blocked = snap["profiles"].get("current",{}).get("revoked_refs",())
    changes,exports,checks,rejected_notes = [],[],[],[]
    seen = set()
    for index,request in enumerate(output):
        require(isinstance(request,dict) and set(request)=={"path","expected_revision","action","entries"},"工作文档变更格式无效")
        path = working_path(request["path"])
        key = note_key(c["role_id"],c["user_id"],path)
        old = existing.get(key)
        require(key not in seen and (not old or old["path"]==path),"文档操作重复或路径不符")
        seen.add(key)
        revision = (old or {}).get("revision")
        require((revision is None and request["expected_revision"] is None) or
                type(request["expected_revision"]) is int and request["expected_revision"]==revision,"文档版本已改变","conflict")
        action, entries = request["action"],request["entries"]
        require(action in ("replace","retire"),"工作笔记操作无效")
        disk = RoleDisk(s.workspace,c["role_id"])
        relative = export_path({"user_id":c["user_id"],"path":path})
        location = disk.business(relative)
        require(old or not location.exists(),"同路径已有一份未经登记的文件，不能覆盖","conflict")
        if (not isinstance(entries,list) or (action=="retire" and (not old or entries)) or
                (action=="replace" and not 1<=len(entries)<=12)):
            rejected_notes.append({"index":index,"path":path,"reason":"invalid_note_entries"})
            continue
        approved = []
        reason = None
        for item in entries:
            if not (isinstance(item,dict) and set(item)=={"ref","text"} and isinstance(item["text"],str) and
                    0 < len(item["text"]) <= 180 and isinstance(item["ref"],str)):
                reason = "invalid_note_entries"
                break
            ref, text = item["ref"], item["text"]
            # Reproduce precisely what an eligible document read could return.
            match = text.rstrip("。！？!?")
            line = None
            for m in memories.values():
                if ref not in m.get("evidence_refs",()):
                    continue
                for focus in (match,""):
                    line = next((x for x in _memory_lines(m,snap["evidence"],c["role_id"],c["user_id"],c["at"],blocked,focus)
                                 if x["ref"]==ref and x["text"]==text),None)
                    if line:
                        line = {**line,"match":focus}
                        break
                if line: break
            if not line:
                reason = "ungrounded_entry"
                break
            approved.append(line)
        if not reason and action!="retire" and not _grounded_name(path,approved):
            reason = "ungrounded_path"
        if reason:
            rejected_notes.append({"index":index,"path":path,"reason":reason})
            continue
        if old and old.get("entries")==approved and old.get("status")!= "revoked" and action=="replace":
            continue
        note = {"user_id":c["user_id"],"role_id":c["role_id"],"path":path,"status":"revoked" if action=="retire" else "current",
                "entries":approved,"visible":approved,"job_id":reg["job"]["job_id"],"updated_at":c["at"]}
        changes.append(change("worknotes",key,note))
        exports.append({"object_kind":"worknote","object_id":key})
        checks.append({"collection":"worknotes","key":key,"revision":revision})
    return changes,exports,checks,rejected_notes


def export_path(note):
    if note["user_id"]=="local-user":
        return note["path"]
    return "工作资料/"+stable_id("user",note["user_id"])+"/"+note["path"].removeprefix("工作资料/")
