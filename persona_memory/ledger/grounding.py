"""Hard referents are constraints, unlike paraphrasable concepts."""
import re
from .recall_request import _AMOUNT
from .span_recall import _NUMBER, _required_fields, _field_hits

_LOCATION = re.compile(r"(?:[我你他她](?:当时|上次)?在|^在)([^，,。？！哪什么]{2,12}?)(?=[\u3400-\u9fff](?:了|过|的)(?:什么|啥|哪|谁|几|多少))")
_FRONTED = re.compile(r"^([\u3400-\u9fff]{2,10})[我你](?=.{1,6}(?:过|了|的)(?:是)?(?:什么|啥|哪))")
_OBJECT = re.compile(r"(?:把|将)([^，,。？！哪什么]{2,14}?)(?=(?:放|搁|收|寄|借|交|递|带|藏|存|挂|塞|送|还|移|搬|退|装|锁|摆|挪|运|搬)[\u3400-\u9fff]{0,3}(?:哪|什么|啥|谁|几|多少))")
_ID = re.compile(r"(?<![a-z0-9])[a-z]+[-_]?\d+[a-z0-9_-]*", re.I)
_SPECIFIED = re.compile(r"(?:名叫|名为|编号为|指定的)[「“『]([^」”』]+)[」”』]")


def assess_support(request, unit, signals):
    q = request.core_clause
    text = signals["text"]
    speaker = unit.attribution if unit and unit.kind != "accepted" else signals["speaker"]
    target = signals["target"]
    if (target == "ASSISTANT") != (speaker == "assistant"):
        return "CONTRADICTED"
    if target == "USER" and speaker == "external" and not request.adoption:
        return "CONTRADICTED"
    for pattern in (_LOCATION, _FRONTED, _SPECIFIED, _OBJECT):
        match = pattern.search(q)
        if match and match[1] not in text and not re.search(r"之前|以前|当时|上次|还记得|请问", match[1]):
            return "CONTRADICTED"
    from .relations import conflicts
    if conflicts(q,text):
        return "CONTRADICTED"
    if _ID.search(q) and not set(_ID.findall(q.casefold())) & set(_ID.findall(text.casefold())):
        return "UNSUPPORTED"
    if not signals.get("nominated"):
        return "UNSUPPORTED"
    if unit and unit.kind == "qa_pair":
        text = unit.required[-1].text
    fields, _ = _required_fields(request)
    return "SUPPORTED" if fields <= _field_hits(fields, text) else "PARTIAL"


def discriminating_support(ranked, request, semantic):
    """A ubiquitous anchor is insufficient when the question identifies one object.

    Only prune a strictly weaker subset for a single target. Preserve paraphrases
    with an independent semantic vote, multi-field answers and grouped witnesses.
    """
    from .hybrid_recall import _query_dates
    if len(ranked)<2 or not ranked[0].unit or len(request.requested_fields)>1:
        return ranked
    if re.search(r"改过什么|怎么改|如何变|变动过程|前后变化|各|都|以及|还有|分别|和|与|哪些|所有|历次|之前|以前|上次|对比|谁|为何",request.core_clause):
        return ranked
    strongest = ranked[0].unit.anchor_keys
    if not strongest:
        return ranked
    dated = _query_dates(request.core_clause)
    def independent(g):
        if not g.unit or g.mode not in ("raw","fact") or g.sources() in semantic:
            return True
        hits = g.unit.anchor_keys
        if not hits < strongest:
            return True
        # A shared name/date in every row cannot distinguish the requested
        # object. Don't discard a witness that supplies a separate field.
        if g.unit.supported_fields - ranked[0].unit.supported_fields:
            return True
        if not hits and dated:
            return False
        return not (len(strongest-hits)>=2 and all(
            other.unit and hits<=other.unit.anchor_keys for other in ranked))
    return [g for g in ranked if independent(g)]


def amount_matches(request, text):
    from .inventory import reliable_quantity
    from .hybrid_recall import _query_dates
    from .recall_request import _SINGLE_DATE
    q = request.core_clause
    date = _SINGLE_DATE.search(q)
    slot = _AMOUNT.search(q)
    if not date or not slot or not reliable_quantity(text):
        return False
    if date[0] not in text and not _query_dates(q) & _query_dates(text):
        return False
    # Bind the same recipient/object and predicate to a literal numeral and its suffix.
    left = re.split(r"(?:给|向|把|为|从|到|在|对|替)", q[date.end():slot.start()])[-1]
    right = re.split(r"[，。？?呢吗呀啊]", q[slot.start(1):])[0]
    return len(left) >= 2 and bool(re.search(re.escape(left) + rf"\s*{_NUMBER}\s*" + re.escape(right), text))
