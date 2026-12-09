"""Resolve a quoted passage to a permitted memory and its completed original utterance."""
import re

from persona_memory.consolidation.grounding import direct_statement
from persona_memory.app.common import stable_id
from .common import timestamp
from .index import collect_matches


_QUALIFIER = r"(?:当时|当场|之前|刚才|刚刚|以前|已经|曾经|曾|先前|后来|最初|最早|最先|先|也|还|会|是|亲口|亲自|明确|直接|这样|这么)*"
_WORDS = (r"(?:(?:给(?:出|过)?的|提出的|当时的|的)?(?:原话|建议|回答|提议|意见|回复)(?:就是|是|为)|"
          r"(?:说|讲|写|提议|建议|表示|回应|提醒|交代|叮嘱|答复|回答|提到)"
          r"(?:下|起|过|了|道|的|是|为|着|这么|这样)*)")
_SPEAKING = re.compile(_QUALIFIER + _WORDS + r"$")
_UNKNOWN_ORIGIN = re.compile(r"(?:不知(?:道)?|不清楚|没(?:法|能)确定|记不清|不知道|尚未查清).{0,12}"
                             r"(?:谁|作者|出处|来源|说话人)|(?:作者|出处|来源|说话人).{0,4}(?:不详|不明|未知|待查)|"
                             r"没有署名|并非.{0,6}(?:原创|原话)|(?:只是|仅仅)转述")


def _actor_role(actor, speaker):
    if re.fullmatch(r"[我你您](?:作为[\w·]{1,16})?", actor):
        return speaker if actor.startswith("我") else ("assistant" if speaker == "user" else "user")
    if actor in ("助手", "角色", "助理"):
        return "assistant"
    if actor in ("用户", "提问的用户"):
        return "user"
    if actor.startswith(("我", "你", "您")) and not re.fullmatch(r"[我你您]的[\w·]{1,8}", actor):
        return None
    # A human subject attached to a speech verb is a third person. Do not turn
    # a location, a sign, a script, an unnamed source or a group including "I"
    # into an identifiable person.
    if (re.fullmatch(r"[\w·]{1,16}", actor) and actor not in {"有人", "某人", "我俩", "你俩", "我们", "你们"}
            and not re.search(r"说|写|据|听|原话|来源|之中|这句话|转述|复述|引用|转达|纸|记录|广播|"
                              r"牌|墙上|书中|故事|剧本|报告|文中|上面|不知|或|还是|^(?:我和|我跟|我在|你在|在)", actor)):
        return "third_party"
    return None


def _quote_author(source_text, passage, literal, speaker):
    """Identify the attributed voice, relative to the authenticated message sender."""
    before, _, after = passage.partition(literal)
    if _UNKNOWN_ORIGIN.search(source_text.replace(literal, "")):
        return None
    head = before.rstrip('「『“‘"\'：:，,、 \t')
    tail = after.lstrip('」』”’"\'：:，,、 \t').rstrip("。！？!? ")
    if not head and not tail and not before.strip() and not after.strip("。！？!? "):
        return speaker  # The literal itself was the unquoted original utterance.
    # A Chinese speech tag can occur before or after the quote. Keep its nearest
    # subject, including the embedded speaker in "I heard X say ...".
    clauses = re.split(r"[，,]", head)
    clause = clauses[-1].strip()
    if clause in {"原话是", "原话就是", "原话为", "原句是"} and len(clauses) > 1:
        clause = clauses[-2].strip()
    if tail:
        post = re.fullmatch(r"(?:这句(?:话)?是|这是|是)?([\w·]{1,24}?)(?:这样|这么)?(?:说|讲|写)(?:道|的|过)?", tail)
        if post and not clause:
            return _actor_role(post[1], speaker)
    tag = _SPEAKING.search(clause)
    if not tag:
        # An unquoted excerpt of an ordinary direct statement belongs to its
        # sender. Reported, hypothetical and quoted text require a speech tag.
        if not re.search(r'[「『“‘"\']|转述|照抄|引用|原话|说|写|转达|复述', passage) and direct_statement(passage, literal):
            return speaker
        return None
    subject = clause[:tag.start()].strip()
    heard = re.fullmatch(r".{0,24}?(?:听到|听见|亲耳听|亲耳听到|亲耳听见)([\w·]{1,20})", subject)
    if heard:
        subject = heard[1]
    # Addressing another person ("I told/said to you") keeps the first subject.
    addressed = re.fullmatch(r"(.{1,12}?)(?:向|对|跟)(?:我|你|您|他|她|助手|用户)", subject)
    return _actor_role(addressed[1] if addressed else subject, speaker)


def _passage(text, literal):
    # Keep the surrounding attribution, particularly when a user quotes a third
    # party. A transcript verifies who uttered the whole sentence, not who
    # originally authored every quoted string in it.
    for hit in re.finditer(re.escape(literal), text):
        before, after = text[:hit.start()], text[hit.end():]
        left = re.split(r"[。！？!?；;\n]", before)[-1]
        right = re.match(r"[^。！？!?；;\n]*[。！？!?；;]?", after)[0]
        sentence = (left + literal + right).strip()
        if re.search(r"如果|假如|假设|可能|[没未不](?:有|曾)?说|不是.{0,5}说的|"
                     r"(?:纸上|上面|上头|牌上|墙上|纸条上)(?:只)?写(?:着|有)|[？?]", left + right):
            continue
        if left.endswith(("「","『","“","‘",'"')):
            # A lone quotation, title or an example cannot identify its author.
            if not re.search(r"说|讲|写|提到|提议|建议|交代|叮嘱|表示|回应|答复|发言|原话|转述", left + right):
                continue
        elif not direct_statement(text, literal):
            continue
        return sentence
    return ""


def _sources(store, db, ctx, memory, literal, blocked):
    source = memory.get("source") or {}
    if not isinstance(source, dict):
        source = {}  # Legacy records can still point to an authenticated user event.
    speaker = source.get("speaker", memory.get("speaker", "user"))
    if (speaker not in ("user", "assistant") or memory.get("speaker", speaker) != speaker
            or source.get("user_id", ctx["user_id"]) != ctx["user_id"] or source.get("origin", "main") != "main"
            or memory.get("evidence_mode") in {"hypothetical", "inferred"} or memory.get("attachment")):
        return
    for ref in memory.get("evidence_refs", ()):
        if ref in blocked:
            continue
        if speaker == "assistant":
            if memory.get("assistant_record") and ref == source.get("assistant_event_ref"):
                ref = source.get("turn_ref")
            if ref != source.get("turn_ref"):
                continue
            turn = store._current(db, ctx["role_id"], "turns", ref) or {}
            event_ref = turn.get("assistant_event_ref")
            if (not event_ref or event_ref != source.get("assistant_event_ref") or source.get("ref", event_ref) != event_ref
                    or event_ref in blocked or turn.get("user_event_ref") in blocked
                    or turn.get("session_id") != source.get("session_id") or turn.get("user_id") != ctx["user_id"]
                    or turn.get("origin") != "main" or turn.get("completed") is not True
                    or turn.get("status", "current") != "current"):
                continue
            # The user half of this exact turn has a finished host event with a
            # checked hash. The paired assistant event is in the same SQLite turn.
            witness = store._mood_witness(db, ctx, turn["user_event_ref"]) or {}
            if not witness.get("text") or witness.get("restricted"):
                continue
            text, at, turn_ref = turn["assistant_text"], turn["completed_at"], ref
        else:
            witness = store._mood_witness(db, ctx, ref) or {}
            if (not witness.get("text") or witness.get("restricted")
                    or not any(m["memory_id"] == memory["memory_id"] for m, _ in witness.get("memories", ()))):
                continue
            text, at, event_ref = witness["text"], witness["at"], ref
            turn_ref = stable_id("turn", witness["session_id"], ref)
        if not at or timestamp(at) > timestamp(ctx["at"]):
            continue
        passage = _passage(text, literal)
        if passage:
            yield {"ref": event_ref, "turn_ref": turn_ref, "speaker": speaker, "text": passage, "at": at,
                   "author": _quote_author(text, passage, literal, speaker),
                   "session_id": witness["session_id"], "project": witness.get("project", "")}


def _blocked(store, db, ctx, pool):
    head = store._current(db, ctx["role_id"], "profiles", "current") or {}
    return pool.muted.union(head.get("revoked_refs", ()))


def quote_candidates(store, db, ctx, spec, pool):
    literal = spec["quoted_utterance"]
    if not isinstance(literal, str) or not 2 <= len(literal) <= 160:
        return {}
    # Resolve context against the visible entity index; no catalogue of place
    # names or field names is required. Do not count an invisible record as a scope clue.
    entities = {term for key, term in db.execute(
        "SELECT key,term FROM active_terms WHERE role=? AND field='entity' AND length(term)>=2 AND instr(?,term)>0",
        (ctx["role_id"], spec["quote_context"])) if pool.get(key)}
    clues = {"keywords": [literal], "entities": [*spec.get("entities", []), *entities], "must": [{"value": literal}]}
    keys = set(collect_matches(db, "active", ctx["role_id"], clues, pool=pool))
    if len(literal) < 3:
        # Trigram FTS cannot represent a two-character phrase.
        keys.update(k for k, in db.execute("SELECT key FROM active_docs WHERE role=? AND status='current' "
                    "AND instr(json_extract(value,'$.body'),?)>0", (ctx["role_id"], literal)) if pool.get(k))
    blocked = _blocked(store, db, ctx, pool)
    events = {}
    for key in sorted(keys):
        memory = pool.get(key)
        # The source can support multiple independent memories. The selected
        # memory itself must carry this passage or an evidenced attribute for it.
        if literal not in memory["body"] and not any(literal in str(a.get("value", ""))
                for a in memory.get("attributes", ())):
            continue
        for hit in _sources(store, db, ctx, memory, literal, blocked):
            scope = spec.get("quote_scope", "")
            names = [name for name in memory.get("entities", ()) if isinstance(name, str) and name]
            if entities and not any(name in hit["text"] for name in entities):
                continue
            if scope and scope not in hit["text"] and not any(n in scope and n in hit["text"] for n in names):
                continue
            events.setdefault((hit["session_id"], hit["ref"]), (key, hit))
    choices = list(events.values())
    if choices and spec.get("quoted_first"):
        earliest = min(timestamp(hit["at"]) for _, hit in choices)
        choices = [(key, hit) for key, hit in choices if timestamp(hit["at"]) == earliest]
        if len(choices) == 2 and len({hit["turn_ref"] for _, hit in choices}) == 1:
            # When timestamps are identical, only a single completed turn gives
            # an intrinsic order between two events: its user message precedes its reply.
            choices = [(key, hit) for key, hit in choices if hit["speaker"] == "user"]
    return dict(choices) if len(choices) == 1 and choices[0][1]["author"] else {}


def quote_basis(store, db, ctx, memory, literal, event_ref, pool):
    if memory:
        return next((hit for hit in _sources(store, db, ctx, memory, literal, _blocked(store, db, ctx, pool))
                     if hit["ref"] == event_ref), None)
