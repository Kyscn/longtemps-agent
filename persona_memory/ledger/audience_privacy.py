"""Infer a read-time audience restriction from the user's own utterance."""

import re
from dataclasses import dataclass

from .governance import decisions, encoded, rule


_QUOTES = re.compile(r'“[^”]*”|「[^」]*」|『[^』]*』|"[^"\n]*"|‘[^’]*’')
_CLAUSES = re.compile(r"[^。！？!?；;\n]+")
_REPORT = re.compile(
    r"(?:书[里中]|小说[里中]|剧[里中]|电影[里中]|故事[里中]|台词|角色.{0,5}(?:说|讲)|主角.{0,5}(?:说|讲)|转述|转引|听说|假如|假设|要是)"
    r"|^\s*(?:我听|我的?)?(?:同事|朋友|同伴|伙伴|别人|有人|[他她]|家人|作者|老师|[一-鿿]{1,6}[姐哥叔姨]).{0,6}(?:说|讲|写|转告|提到|叮嘱|透露)"
    r"|(?:规定|制度|守则|规范|惯例|科普|条例)"
    r"|\b(?:fiction|hypothetically|policy|guidelines|(?:he|she|they|someone|my colleague) said)\b",
    re.I,
)
_REQUEST = re.compile(
    r"(?:帮我|替我|给我|请你|请先|请|先|暂且|暂时|务必|记得|需要|必须)[\s，,]*(?:保密|瞒着)"
    r"|^\s*(?:(?:这事|此事|这件事)请?)?保密(?:一下|为盼)?\s*$"
    r"|(?:对|向)[^，,]{1,18}保密"
    r"|(?:别|不要|不能|请勿)(?:先|再)?(?:告诉|告知)(?![我你])"
    r"(?:别人|旁人|他人|其他人|任何人|外人|[他她]们?|家里人|家人|同事|朋友|团队|导师|父母|伴侣|大家|[^，,]{1,12}(?:这件事|那件事))"
    r"|(?:别|不要|不能|请勿)(?:先|再)?让[^，,]{1,18}(?:知道|看到|看见|听见)"
    r"|(?:暂且|暂时|先)瞒着[^，,]*"
    r"|\b(?:keep (?:this|it) (?:private|secret|confidential|between us)|(?:please )?don['’]t (?:tell|let) (?:anyone|others|them|him|her))\b",
    re.I,
)
_STAKEHOLDER = (r"家里人|家人|父母|伴侣|对象|亲友|公司|同事|领导|老板|团队|部门|导师|老师|"
                r"同学|朋友|同伴|伙伴|匠友|邻居|熟人|别人|旁人|他人|其他人|任何人|外人|大家")
_NOT_TOLD = r"(?:还没|尚未|未曾|没有|没|暂不|不想)(?:有)?"
_UNDISCLOSED = re.compile(
    rf"{_NOT_TOLD}(?:(?:跟|向|对|让)(?:{_STAKEHOLDER})(?:(?:和|或|及)(?:{_STAKEHOLDER}))*"
    r"(?:那边|这边|那儿|这儿)?(?:说|公开|提过|提起|知道|讲)"
    rf"|(?:告诉|告知)(?:{_STAKEHOLDER})|公开|对外(?:说|提))"
    r"|\b(?:i (?:haven['’]t|have not|didn['’]t) (?:told|tell)|i don['’]t want .{1,32} to know)\b", re.I)
_OTHER_SUBJECT = re.compile(r"^\s*(?:[他她你]|别人|有人|(?:我的?)?(?:家人|同事|朋友|同伴|伙伴)|my (?:friend|colleague)\b)", re.I)
_PRIVATE_REFERENCE = re.compile(r"(?:这|那|刚才的|先前的)(?:件)?私事|我的私事|\b(?:this|that) private matter\b", re.I)
_EVASION = re.compile(
    r"(?:有人在旁边|旁边有人|有旁人在).{0,10}(?:别提|别说|先不聊)|(?:晚点|稍后)(?:再)?单独(?:谈|说|聊)|(?:这个|那个|这件|那件|此|这|那|刚才那件)事.{0,12}(?:先别提|先不提|别再提|不便谈|不方便说|私下再说|单独再聊)"
    r"|私事.{0,8}(?:不便|不方便|暂不|先不)(?:说|谈|提)"
    r"|(?:还没|尚未|没)想好.{0,8}(?:怎么|如何|怎样)(?:开口|启齿)"
    r"|先收起来.{0,10}(?:别|不要)让.{0,10}(?:看见|看到)"
    r"|(?:私下|单独)(?:再说|再谈|再聊)"
    r"|\b(?:let['’]s talk (?:in private|about it privately)|not ready to talk about it)\b",
    re.I,
)

def normalize_audience(*values):
    return "private" if values and all(type(v) is str and v == "private" for v in values) else "bystander_present"


def normalize_local_judgment(*values):
    if not values or any(type(v) is not str or v not in ("ok","offline","uncertain","error") for v in values):
        return "error"
    return next(v for v in ("error","offline","uncertain","ok") if v in values)


def check_boundary(value):
    if type(value) is not bool:
        raise ValueError("invalid paragraph boundary")
    return value


def permissions(context, payload):
    def merge(key, default, normalize):
        base=context.get(key, default)
        return normalize(base,payload[key]) if key in payload else normalize(base)
    return dict(audience_context=merge("audience_context",None,normalize_audience),
                local_judgment=merge("local_judgment",None,normalize_local_judgment),
                paragraph_boundary=check_boundary(context.get("paragraph_boundary",False)))


def without_audience_requests(text):
    """Leave unrelated negative directives intact for the legacy term rules."""
    return _CLAUSES.sub(lambda clause: " " if _EVASION.fullmatch(clause[0].strip())
                        else _REQUEST.sub(" ", clause[0]), text)


def _quoted_clause(match):
    return " " * len(match[0])


def restricts_utterance(text, *, speaker="user"):
    """Recognize a personal request or disclosure, without classifying quoted speech."""
    if speaker != "user":
        return False
    stripped = text.strip()
    # A standalone quoted utterance has no user's framing to establish ownership.
    if _QUOTES.fullmatch(stripped.rstrip("。！？!?")):
        return False
    for clause in _CLAUSES.findall(_QUOTES.sub(_quoted_clause, stripped)):
        # A reported, fictional or institutional frame suppresses its remaining
        # subclauses. An explicit new first-person sentence may stand independently.
        own_topic = True
        # Protect only commas consumed by the existing request grammar.
        clause = _REQUEST.sub(lambda m: re.sub("[，,]", " ", m[0]), clause)
        for part in re.split(r"[，,]", clause):
            if _REPORT.search(part):
                break
            other = bool(_OTHER_SUBJECT.match(part))
            if other:
                if part.lstrip().startswith("你") and _REQUEST.search(part):
                    return True
                own_topic = False
                continue
            if _REQUEST.search(part) or _PRIVATE_REFERENCE.search(part) or _EVASION.search(part):
                return True
            if own_topic and _UNDISCLOSED.search(part):
                return True
    return False


@dataclass
class AudiencePrivacy:
    turns: set
    restricted_sessions: set

    @staticmethod
    def causes(session, text, speaker, boundary=False):
        check_boundary(boundary)
        return {"opening"} if restricts_utterance(text, speaker=speaker) else set()

    def restricts_current(self, session, text, *, speaker="user", paragraph_boundary=False):
        return bool(self.causes(session, text, speaker, paragraph_boundary))


def audience_privacy(db, role, recorded_at, session_id=None):
    # Both generations of marker protect only the marked source. Never replay
    # paragraph transitions, even after a restore or a historical read.
    view = AudiencePrivacy(set(), set())
    for d in decisions(db, role, recorded_at):
        if d["action_type"] == "SILENT_SCOPE" and rule(d["scope_rule"]).get("op") == "turn_privacy":
            view.turns.add(d["target_turn_id"])
    for scope, in db.execute("""SELECT scope_rule FROM v2_sovereignty_log
            WHERE role=? AND action_type='TOMBSTONE_DELETE'""", (role,)):
        marker = rule(scope).get("erased_paragraph")
        if marker and marker["restricted"] and marker["at"] <= recorded_at:
            view.restricted_sessions.add(marker["session"])
    # Pre-marker databases may also contain unmarked direct disclosures.
    for turn, session, speaker, text, digest in db.execute("""SELECT turn_id,session_id,speaker,full_text,content_hash
            FROM v2_raw_spans WHERE role=? AND created_at<=? AND auth_status='allowed'""",
            (role, recorded_at)):
        if turn in view.turns or _direct(speaker, text, digest):
            view.turns.add(turn)
            view.restricted_sessions.add(session)
    return view


# Cache only a content digest and the direct decision, never user text or a session lock.
_direct_results = {}


def _direct(speaker, text, digest):
    if speaker != "user":
        return False
    cached = _direct_results.get(digest)
    if cached is not None:
        return cached
    result = restricts_utterance(text)
    if digest:
        if len(_direct_results) >= 8192:
            _direct_results.clear()
        _direct_results[digest] = result
    return result


def erasure_scope(db, role, turn, scope, previous):
    """Preserve the original position and disclosure transition before cascading deletion."""
    cfg = rule(scope)
    if previous:
        saved = rule(previous["scope_rule"]).get("erased_paragraph")
        return encoded({**cfg, "erased_paragraph": saved}) if saved else scope
    if "erased_paragraph" in cfg:  # Cold restore already carries the original cut.
        return scope
    row = db.execute("""SELECT rowid,session_id,created_at,speaker,full_text FROM v2_raw_spans
                        WHERE role=? AND turn_id=? AND source_domain='personal' AND auth_status='allowed'""",
                     (role, turn)).fetchone()
    if not row:
        return scope
    seq, session, at, speaker, text = row
    restricted = turn in audience_privacy(db, role, at).turns
    boundary = any(d["target_turn_id"] == turn and rule(d["scope_rule"]).get("op") == "paragraph_boundary"
                   for d in decisions(db, role))
    if not restricted and not boundary:
        return scope
    marker = dict(seq=seq, session=session, at=at, restricted=restricted,
                  boundary=boundary)
    return encoded({**cfg, "erased_paragraph": marker})

def unsealed_turns(db, role, recorded_at, valid_at, audience):
    def grants(rows):
        for d in rows:
            cfg = rule(d["scope_rule"])
            if (d["action_type"] == "SILENT_SCOPE" and d["target_event_id"] is None and
                    cfg.get("v") == 2 and cfg.get("op") == "audience_unseal" and
                    cfg.get("audience_context") == audience and
                    (cfg.get("expires_at") is None or valid_at < cfg["expires_at"])):
                yield d["decision_id"], d["target_turn_id"]
    # A future grant cannot retroactively open a cut, and a revoked grant cannot authorize a live read.
    return {turn for _, turn in set(grants(decisions(db,role,recorded_at))) & set(grants(decisions(db,role)))}
