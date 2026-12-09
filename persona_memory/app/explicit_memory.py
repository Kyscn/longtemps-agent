"""Evidence-bound acknowledgements and consolidation of simple explicit naming statements."""
import json
import re

from persona_memory.consolidation.grounding import direct_statement
from .common import Problem, digest, instant, stable_id


_REQUEST = re.compile(r"^\s*(?:好(?:的)?[，,]\s*)?(?:请|麻烦)?(?:你)?(?:帮我|替我)?"
                      r"(?:牢牢|一定要)?(?:记住|记下|记好)(?:来)?[：:，,\s]*")
_CHECK = re.compile(r"\s*(?:那|所以)?(?:你)?(?:都|真的|已经)?(?:记住|记下|存好|保存)"
                    r"(?:了没有|没有|了吗|了么|了吗呀|了没|没)[呢啊呀？?。\s]*")
_NAME = r"[\w·-]{1,24}"
_VALUE = rf'(?:“({_NAME})”|「({_NAME})」|『({_NAME})』|"({_NAME})")'
_VERB = r"(?:名字(?:是|叫)|名称是|名叫|叫做|叫作|叫)"
_NAMING = re.compile(rf"([\w·-]{{1,32}}?)[，,\s]*({_VERB})\s*(?:{_VALUE}|({_NAME}))")
_SUBJECT_PREFIX = re.compile(r"^(?:还有|另有|另外有|有)?(?:一[只个本条台座辆艘件盆栋把]|这[只个本条台座辆艘件盆栋把]|那[只个本条台座辆艘件盆栋把])")
_UNBOUND = re.compile(r"不|没|如果|是否|应该|好像|也许|可能|也叫|想叫|曾叫|原来|以前|暂时|"
                      r"听|说|据传|相传|传闻|据称|转告|转述|提议|建议|考虑|希望|打算|准备|"
                      r"台词|台本|剧本|小说|电影|故事|虚构|假装|想象|举例|命令|告诉|猜|以为|"
                      r"要叫|帮|让|把|必须|或者|还是|[？?]")


def requested(text):
    match = _REQUEST.match(text)
    if not match or _CHECK.fullmatch(text):
        return ""
    return text[match.end():].strip(" 。！!")


def names(text):
    """Accept only whole, positive naming sentences. Leave other statements to the model."""
    content = requested(text)
    if not content or len(content) > 800 or _UNBOUND.search(content):
        return []
    clauses = re.split(rf"[。；;！!\n]+|[，,](?!\s*{_VERB})", content)
    result = []
    for clause in clauses:
        clause = clause.strip()
        match = _NAMING.fullmatch(clause)
        if not match or not direct_statement(text, clause):
            return []
        owner, verb, *values = match.groups()
        subject = _SUBJECT_PREFIX.sub("", owner)
        # Keep identifying qualifiers such as colours and owners. These evaluative
        # adjectives do not identify a distinct owner in an existential introduction.
        if subject != owner:
            subject = re.sub(r"^(?:很|特别|非常)?(?:可爱|漂亮)的", "", subject)
        subject = re.sub(r"^(?:还有|另有|另外有)", "", subject)
        value = next(v for v in values if v is not None)
        # Bare 叫 may describe a sound or issue a command. Without a naming
        # predicate, require the explicit quoted name before using the shortcut.
        if values[-1] is not None and (verb == "叫" or re.search(r"时|要|会|才|请|然后|而且|但是|叫|名字|名称|以及|[的了吗呢]",value)):
            return []
        if not subject or subject in {"我", "你", "他", "她", "它", "这个", "那个"} or "叫" in subject:
            return []
        if value in {"什么", "啥", "谁", "名字", "名称"} or any(s == subject and v != value for s,v,_ in result):
            return []
        result.append((subject, value, clause))
    return result


def receipt(s, c, e, snap):
    text = e["text"]
    content = requested(text)
    if _CHECK.fullmatch(text):
        previous = next((t for t in reversed(e.get("recent_public", [])) if requested(t["user_text"])), None)
        message = "你想核对哪一件事？告诉我一个线索，我查一下。"
        if previous:
            from .reply_basis import hidden
            from persona_memory.retrieval.selection import _effective
            ref = previous["user_event_ref"]
            expected = names(previous["user_text"])
            excluded = hidden(s,c) | set(snap["profiles"].get("current", {}).get("revoked_refs", ()))
            live = [m for m in snap["memories"].values() if _effective(m,instant(c["at"]))
                    and ref in m.get("evidence_refs", ())
                    and m["memory_id"] not in excluded and not excluded.intersection(m["evidence_refs"])]
            actual = {(a["subject"], a["value"]) for m in live for a in m.get("attributes", [])
                      if a.get("key") in {"name", "名字", "名称"} and a.get("evidence") in m["evidence_refs"]
                      and a.get("polarity") == "affirmed"}
            if expected and all((subject, value) in actual for subject, value, _ in expected):
                message = "我查到了，这次让我记的名称都已经存进长期记忆。"
                if len(expected) <= 4:
                    message = "我查到了，" + "，".join(f"{sub}叫{v}" for sub,v,_ in expected) + "。"
            elif live:
                message = "我查到了这次发言对应的长期记忆。你想核对其中哪一项？"
            else:
                message = "我查过了，这次发言还没有可确认的长期记忆。"
    elif names(text):
        message = "我听到了。这轮聊完会整理，现在还没确认存进长期记忆。"
    elif content and not re.search(r"[？?]|(?:吗|么|没有)$", content):
        # Leave the foreground free to address any other request in the same turn.
        return {"memory_write_status":"本轮的新记忆尚无长期写入回执，回合结束后会整理。"}
    else:
        return {}
    return {"verified_answer": {"kind":"field_scope", "status":"receipt", "content":message},
            "conversation_recall":message}


def settle(s, c, turn, atoms):
    """Commit a single completed turn through the same frozen job, validator and transaction as the model."""
    from persona_memory.consolidation.api import ProposalError, interpret
    from .conversation import profile_snapshot
    from . import jobs
    ref = turn["user_event_ref"]
    worker = {**c, "origin":"worker", "session_id":"explicit-memory", "turn_id":stable_id("save", ref),
              "request_hash":digest(["explicit-memory", c["role_id"], c["user_id"], ref])}
    try:
        snap = profile_snapshot(s,worker,s.snapshot(worker))
        built = jobs.build_extract(s,worker,snap,{},only_ref=ref)
        if not built:
            return
        job, meta = built
        inputs = json.loads(job["messages"][1]["content"])
        if inputs["candidate_overflow"]:
            return
        rows = []
        for subject, value, quote in atoms:
            matches = [(m,a) for m in inputs["candidates"] for a in m.get("attributes", [])
                       if a.get("subject") == subject and a.get("key") in {"name","名字","名称"}]
            targets = {m["memory_id"]:m for m,_ in matches}
            if len(targets) > 1 or any(a["value"] != value or a["polarity"] != "affirmed" for _,a in matches):
                return
            target = next(iter(targets.values()), {})
            if target and (target.get("storage") != "active" or target.get("kind") != "fact"):
                return
            key = matches[0][1]["key"] if matches else "name"
            attr = {"subject":subject, "key":key, "value":value, "evidence":ref, "polarity":"affirmed"}
            rows.append({"action":"merge" if target else "create", "target_id":target.get("memory_id"),
                         "expected_revision":target.get("revision"), "quotes":[{"ref":ref, "quote":quote}],
                         "evidence_refs":[ref], "reason":"用户明确要求保存自己陈述的名称。",
                         "fields":{"kind":"fact","body":quote,"event_date":None,"topics":["未归类"],
                                   "entities":[subject],"attributes":[attr],"importance":0.4,"trait_matches":{}}})
        output = {"proposals":rows}
        from persona_memory.consolidation.lexicon import load_override
        interpret(job,output,lexicon=load_override(s.workspace))
        jobs.register(s,worker,snap,job,meta)
        jobs.complete(s,worker,{"job_id":job["job_id"],"op_id":"explicit-"+job["job_id"],"output":output})
    except (ProposalError, Problem) as error:
        # Contended or ambiguous changes stay on the normal worker queue. A
        # failed extraction must never turn an already saved chat turn into an error.
        if isinstance(error, Problem) and error.code not in {"invalid_input","conflict"}:
            raise
