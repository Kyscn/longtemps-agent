"""Readable projections of governed role files; historical entries obey present-day withdrawals."""
import json
import re

from persona_memory.persona.render import entry_key, entry_live, render_profile
from persona_memory.workspaces import layout
from persona_memory.workspaces.api import read_initial
from . import inner_life
from .common import DEFAULT_POLICY


def governed_documents(s,c,snap,requested):
    current = snap["profiles"].get("current",{})
    revision = current.get("revision",0)
    blocked = set(current.get("revoked_refs",()))
    def wanted(path):
        return not requested or requested == path
    if wanted(layout.INITIAL):
        manuscript = read_initial(s.workspace,c["role_id"])
        ref = "initial-"+manuscript["source_hash"]
        text = "" if ref in blocked else manuscript["text"]
        hidden = current.get("suppressed_initial_clauses",{}).get(ref,())
        # A suppressed published sentence may have been shortened from the source;
        # use only the safe, currently published excerpt for this manuscript.
        if hidden:
            text = _published_initial(current,snap,c)
        yield layout.INITIAL, revision, "初始手稿", text, ([{"ref":ref}] if text else [])
    if wanted(layout.SHORT):
        yield layout.SHORT,revision,"已发布角色设定",render_profile(snap,c["at"])["text"],[]
    entries = [e for e in current.get("entries",()) if entry_live(e,snap,c["at"])]
    for path,kind,scope in ((layout.AGREEMENTS,"交流约定",{"topic","every_turn"}),
                            (layout.HABITS,"相处习惯",{"habit"}),("人设/动态印象/变更依据.md","人设变更依据",{"habit"})):
        if not wanted(path):
            continue
        selected = [e for e in entries if e["scope"] in scope and (kind!="人设变更依据" or e.get("growth_review"))]
        body = []
        refs = []
        for e in selected:
            body.append(e["text"])
            refs.extend({"ref":ref} for ref in e["source_refs"])
            if kind=="人设变更依据":
                review = e["growth_review"]
                body.append(f"来源覆盖 {review['days']} 天，共 {review['turns']} 次独立反馈。")
        if kind!="人设变更依据" or body:
            yield path,revision,kind,"\n".join(body),refs
    for version,head in snap["profiles"].items():
        if not re.fullmatch(r"p\d+",version):
            continue
        path = f"人设/版本记录/{version}.md"
        if wanted(path):
            # Immutable local history may contain withdrawn text. Re-render only
            # the intersection with today's public entries and current manuscript.
            live = {entry_key(e) for e in entries}
            allowed = [e for e in head.get("entries",()) if entry_key(e) in live]
            visible = {**current,"entries":allowed}
            if head.get("initial_ref") != current.get("initial_ref"):
                visible.update(initial_text="",initial_ref="",identity_quote="")
            elif head.get("initial_text") != current.get("initial_text"):
                visible.update(initial_text="",initial_ref="",identity_quote="")
            body = render_profile({**snap,"profiles":{"current":visible}},c["at"])["text"]
            yield path,head["revision"],"人设历史版本",version+"\n"+body,[]
    will = snap["subconscious"].get("will",{})
    if wanted(inner_life.WILL_FILE):
        yield inner_life.WILL_FILE,will.get("revision",0),"最高意志",inner_life.authority(snap),[]
    if wanted(inner_life.MOOD_FILE):
        mood = snap["subconscious"].get("mood",{})
        items,voice,causes = inner_life.current_emotion(s,c)
        sources = [{"ref":ref} for ref in dict.fromkeys(item["ref"] for item in items)]
        quotes = list(dict.fromkeys(cause["quote"] for cause in causes if cause.get("quote")))
        text = "\n".join([voice, *("用户原话摘录："+q for q in quotes)])
        yield inner_life.MOOD_FILE,mood.get("revision",0),"当前情绪",text,sources
    if will.get("history") and wanted("最高意志/版本记录/工作方法变更.md"):
        # Methods are role-owned governance, source transcripts can belong to another user.
        lines = [f"{h['at']} · {inner_life.METHODS[h['method']]}" for h in will["history"] if h["method"] in inner_life.METHODS]
        yield "最高意志/版本记录/工作方法变更.md",will["revision"],"工作方法历史","\n".join(lines),[]
    policy = snap["policy"]
    live_sources = {}
    for key,source in policy.get("direction_sources",{}).items():
        ref = source.get("ref")
        if (ref and ref==current.get("initial_ref") and ref not in blocked and source.get("quote")
                and not current.get("suppressed_initial_clauses",{}).get(ref)):
            live_sources[key] = source
    if wanted(layout.TOPICS):
        yield layout.TOPICS,policy.get("revision",0),"主题词表",json.dumps(snap["topic_table"],ensure_ascii=False),[]
    if wanted(layout.PRINCIPLES):
        summary = "依据真实用户原话整理。" + "、".join(live_sources)
        yield layout.PRINCIPLES,policy.get("revision",0),"原则摘要",summary,[{"ref":x["ref"]} for x in live_sources.values()]
    policies = [(layout.GROWTH,policy)]
    for key,row in snap["policies"].items():
        version = row.get("policy_version","")
        if key=="pending" and row.get("status")=="pending" and re.fullmatch(r"v\d+",version):
            policies.append((f"最高意志/待发布/{version}.yaml",row))
        elif re.fullmatch(r"v\d+",key):
            policies.append((f"最高意志/版本记录/{key}.yaml",row))
    for path,row in policies:
        if not wanted(path):
            continue
        data = {k:row[k] for k in DEFAULT_POLICY if k in row and k!="directions"}
        data["directions"] = {k:v for k,v in row.get("directions",{}).items() if
                              k in live_sources and row.get("direction_sources",{}).get(k)==live_sources[k]}
        refs = [{"ref":live_sources[k]["ref"]} for k in data["directions"]]
        yield path,row.get("revision",0),"记忆成长规则",json.dumps(data,ensure_ascii=False),refs


def _published_initial(current,snap,c):
    isolated = {**snap, "profiles":{"current":{**current,"entries":[]}}}
    return render_profile(isolated,c["at"])["text"]
