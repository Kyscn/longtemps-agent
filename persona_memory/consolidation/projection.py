"""Evidence projections and scoped target proofs shared by the extractor's write paths."""
from datetime import datetime
import re


class SchemaError(ValueError):
    """A representation error for which a new formatted response can help."""


class TargetAmbiguity(ValueError):
    """The proposed mutation has no uniquely attested destination."""


class ActionEvidenceError(ValueError):
    """The authorized action planner rejected this component's evidence."""


class TemporalProjection(ValueError):
    """The proposed normalized time is not a verified reading of the quotation."""


def literal_witnesses(body, quotes, sources, lexicon):
    """Each retained clause is a cited literal, including any operator governing it."""
    from .grounding import _clause_spans, literal_clauses
    parts = [v.strip() for v in literal_clauses(body) if v.strip()]
    def grounded(part):
        for ref, snippets in quotes.items():
            source=sources[ref]["text"]
            for snippet in snippets:
                if part not in snippet:
                    continue
                for location in re.finditer(re.escape(snippet),source):
                    for match in re.finditer(re.escape(part),snippet):
                        a,b=location.start()+match.start(),location.start()+match.end()
                        left,right=next(((x,y) for x,y in _clause_spans(source) if x<=a<y),(a,b))
                        prefix=source[left:a]
                        suffix=source[b:right]
                        if (not lexicon.negation.search(lexicon.normal(prefix))
                                and not re.match(r"(?:也|都)?(?:不|没|未)(?!过|错)",suffix)):
                            return ref
        return None
    witnesses={}
    for part in parts:
        ref=grounded(part)
        if ref is None:return {}
        witnesses.setdefault(ref,[]).append(part)
    return witnesses


def literal_body(body, quotes, sources, lexicon):
    return bool(literal_witnesses(body,quotes,sources,lexicon))


def reschedule_target(old, candidates, quotes, sources, overflow=False):
    """Resolve a time-only move against the OLD date, before the destination phrase."""
    from .atomic import DESTINATION, CLOCK
    from .grounding import _dated_clues
    from .sources import _RELATIVE, _ABSOLUTE
    if old.get("entry_role")!="plan" or old.get("plan_state")!="active":
        return None
    active=[m for m in candidates if m.get("entry_role")=="plan" and m.get("plan_state")=="active"
            and m.get("status","current")=="current" and m.get("storage","active")=="active"]
    old_dates=set()
    zone=datetime.fromisoformat(old["event_time"]).tzinfo if old.get("event_time") else None
    for ref, snippets in quotes.items():
        for text in snippets:
            marker=DESTINATION.search(text)
            if not marker:continue
            before,after=text[:marker.start()],text[marker.end():]
            # Do not infer identity from uniqueness when the user names a different activity.
            rest=_ABSOLUTE.sub("",_RELATIVE.sub("", CLOCK.sub("", before+" "+after)))
            rest=re.sub(r"原来|原定|原本|临时|上午|下午|晚上|早上|中午|安排|活动|日程|计划|那个|这个|改期|"
                        r"[我把将这本那的在啦了到于去一下，,。！!？?\s]", "", rest)
            if rest:continue
            old_dates.update(_dated_clues({ref:[before]},sources,zone=zone))
            matches=[m for m in active if not old_dates or m.get("event_date") in old_dates]
            return not overflow and len(matches)==1 and matches[0]["memory_id"]==old["memory_id"]
    return None


def preference_replacement(old, fields, words, candidates, lexicon):
    if old.get("kind")!="preference" or fields.get("kind")!="preference":
        return False
    attrs=fields.get("attributes",[])
    if not isinstance(attrs,list) or not all(isinstance(a,dict) for a in attrs):
        return False
    for a in old.get("attributes",()):
        if a.get("polarity")!="affirmed":continue
        scoped=[v for v in attrs if (v.get("subject"),v.get("key"))==(a["subject"],a["key"])
                and isinstance(v.get("value"),str) and v["value"] in words]
        new=[v["value"] for v in scoped if v.get("polarity")=="affirmed" and v["value"]!=a["value"]]
        if not new:continue
        # A generic preference key is not by itself authority to retire another preference.
        old_named=a["value"] in words
        same=[m for m in candidates if m.get("kind")=="preference" and any(
              (v["subject"],v["key"])==(a["subject"],a["key"]) for v in m.get("attributes",()))]
        replace=re.search(r"改(?:吃|喝|用|选|穿|戴|为|成)|换(?:成|作)|转(?:投|用|向)|取代|代替|告别",words)
        repudiated=any(v.get("polarity")=="denied" and (a["value"] in v["value"] or v["value"] in a["value"]) for v in scoped)
        if replace and (old_named or len(same)==1 and any(v.get("polarity")=="denied" for v in scoped)):
            return True
        if old_named and repudiated and lexicon.negation.search(lexicon.normal(words)):
            return True
    return False
