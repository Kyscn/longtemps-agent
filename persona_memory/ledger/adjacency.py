"""One-hop joins over the original session order, never a compacted visible list."""
import re
from .evidence_unit import literal_sentence
from .governance import rule
from .hybrid_recall import Group, _tokens
from .span_recall import _FIELD_PROOFS, _field_hits, sentence_spans
from .stage_manager import check_compliance

_SLOT = re.compile(r"几点|何时|什么时候|多久|哪|谁|多少|几|什么|啥|怎么|\b(?:when|what|where|who|which)\b", re.I)
_NONANSWER = re.compile(r"[？?]|^(?:不(?:知道|想|清楚|确定|记得|说)|算了|换|别问|没想|先不|不知道|如果|假设|"
                        r"可能|也许|应该|大概|对了|说起来|另外|至于|嗯|啊|好吧|是的|对的|没错|随便)|"
                        r"^(?:对|好|行|可以|是|哦|yes|no|ok)[。！.! ]*$", re.I)
_RESUME = re.compile(r"^(?:后来|接着|然后|随后|结果|再)?(?:他|她|它|其|这(?:件|个|只|台)|该|"
                     r"又|还把|并把|尺寸|颜色|长宽|重量|价格|编号|(?:it|he|she|its)\b)",re.I)
_MULTIPLE = re.compile(r"和|与|以及|、|还有|另一个|[两三四五六七八九十多几]\S|[2-9]\d*|\band\b",re.I)


def render_pair(group):
    a,b = group.spans
    left,right = ("助手提问","用户回答") if group.mode == "qa_pair" else ("用户原文","用户续述")
    return f"[{left}]{a.text}\n[{right}]{b.text}"


def anchors(query, text):
    # Interrogatives and the generic predicate alone cannot select a question.
    def terms(s):
        return _tokens(_SLOT.sub(" ",s)) - _tokens("我说 我问 还是 是在 记得 时候 了吗 你说")
    return terms(query) & terms(text)


def question_seeds(frame, request):
    q = request.focused_query
    pool = []
    for s in frame.authorized_assistant_spans():
        if (s.turn_id in frame._raw_intervals or frame.hidden.get(s.turn_id)
                or frame.contested.get(s.turn_id)):
            continue
        if not s.text.endswith(("?","？")) or not _SLOT.search(s.text):
            continue
        shared = anchors(q,s.text)
        # A common question suffix is not a subject match. If both subjects
        # are explicit, require an overlap before the interrogative.
        left = _SLOT.split(s.text,1)[0]
        target = _SLOT.split(q,1)[0]
        if len(_tokens(left)) and len(_tokens(target)) and not anchors(q,left):
            continue
        if shared and literal_sentence(s.text):
            pool.append((len(shared),s))
    pool.sort(key=lambda x:(-x[0], x[1].turn_id))
    if pool:
        winners = [s for score,s in pool[:24] if score == pool[0][0]]
        # Equal predicate-only hits for different referents are ambiguous.
        if len({s.text for s in winners}) > 1:
            return {}
        return {s.turn_id:s for s in winners}
    return {}


def fills(question, answer):
    if (_NONANSWER.search(answer) or not literal_sentence(answer) or
            re.search(r"不(?:知道|清楚|记得|想说|确定)|说不准|猜的|假如|换个话题",answer)):
        return False
    from .recall_request import FIELD_REQUESTS
    fields = {k for k in _FIELD_PROOFS if re.search(FIELD_REQUESTS[k],question,re.I)}
    if fields & {"weight","price","size"}:
        fields.discard("quantity")
    if "place" in fields and re.match(r"^(?:在|到|位于)?[\u3400-\u9fff]{2,10}[。！]?$",answer):
        fields.discard("place")
    return fields <= _field_hits(fields,answer) and len(answer.strip("。！. ")) >= 2


def continues(q, a, b):
    if (_MULTIPLE.search(a) or _RESUME.match(a) or not _RESUME.match(b)
            or _NONANSWER.search(b) or not literal_sentence(b) or not literal_sentence(a)):
        return False
    if not anchors(q,a) or not _SLOT.search(q) or len(a.strip("。！. ")) < 4:
        return False
    # A new predicate must supply a requested property or act on the same referent.
    return bool(anchors(q,b) or re.search(r"(?:把|将|给|对)[他她它]|(?:他|她|它).{0,8}(?:了|在|为|是)",b))


def augment(frame, groups, request, rules):
    groups += [Group((),"raw",spans=(s,)) for s in frame.mixed_statements()
               if check_compliance(s.text,rules)]
    if not hasattr(frame,"question_frame"):
        return groups
    erased = []
    for d in frame.governance:
        if d["action_type"] == "TOMBSTONE_DELETE":
            marker = rule(d["scope_rule"]).get("erased_paragraph")
            if not marker:
                return groups
            erased.append(marker)
    users = {}
    for s in frame.authorized_spans():
        if (s.parent or s.turn_id in frame._raw_intervals or frame.hidden.get(s.turn_id)
                or frame.contested.get(s.turn_id) or frame._context_exclusions.get(s.turn_id)):
            continue
        parts = tuple(sentence_spans(s))
        if len(parts)==1 and check_compliance(s.text,rules):
            users[s.turn_id] = parts[0]
    seeds = question_seeds(frame.question_frame, request)
    previous = {}
    pairs = []
    paired = set()
    for session,turn,at in frame.db.execute(
            """SELECT session_id,turn_id,created_at FROM v2_raw_spans WHERE role=?
               ORDER BY session_id,created_at,rowid""",(frame.role,)):
        prior = previous.get(session)
        previous[session] = turn
        if not prior or turn not in users or prior in paired:
            continue
        a, b = seeds.get(prior) or users.get(prior), users[turn]
        if not a or any(m["session"] == session and a.at <= m["at"] <= at for m in erased):
            continue
        if prior in seeds:
            if not fills(a.text,b.text) or not check_compliance(a.text,rules):
                continue
            mode = "qa_pair"
        elif continues(request.focused_query,a.text,b.text):
            mode = "anaphora_pair"
        else:
            continue
        pairs.append(Group((),mode,spans=(a,b)))
        paired.update((prior,turn))
    return pairs + [g for g in groups if not (g.mode == "raw" and paired.intersection(g.turns()))]
