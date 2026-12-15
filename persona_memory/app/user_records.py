"""Literal retrieval fallback for completed, public user turns."""
import re

from .assistant_records import _PRIVATE
from .common import change, require, stable_id
from .persona_bridge import rescore
from .reply_basis import correction_signal
from ..provenance import source_location
from ..store import utterance_privacy as privacy


_SENTENCE = re.compile(r".+?(?:[。！？!?；;]+|[.]+(?=\s|$)|\n+|$)\s*", re.S)
_SOCIAL = re.compile(r"(?:你好|您好|谢谢|多谢|好的?|收到|了解|明白了|知道了|没问题|辛苦了|早安|晚安|嗯+|哦+|哈+|"
                     r"o+k+(?:ay)?|thanks(?:alot|somuch)?|thankyou(?:verymuch)?|gotit|allright|hello|hi|good(?:morning|night))+", re.I)
_MANAGE = re.compile(r"(?:忘掉|忘记这|撤回|撤销|作废|别再提|不要再?(?:记住|提)|别记住|取消.{0,6}(?:约定|置顶)|置顶|"
                     r"(?:请|帮我|务必)(?:记住|记牢|记下)|^记住[我这，,：:]|\bplease remember\b|更正|纠正|(?:请|帮我)(?:改成|改为)|(?:其实|应该)是.{1,40}(?:不是|而非)|不是.{1,40}[，,]是|"
                     r"\b(?:forget|retract|revoke|unpin|pin|correct|erase|delete)\s+(?:it\b|that\b|this\b|my\b|what\b|the (?:fact|memory))|"
                     r"\b(?:don['’]t|do not|stop)\s+(?:remember|mention|bring up)|\byou (?:remembered (?:it|that) wrong|got (?:it|that) wrong))", re.I)
_SECRET = re.compile(r"\bPRIVATE KEY\b|\b(?:api[_-]?key|secret[_-]?key|access[_-]?token|password)\b", re.I | re.ASCII)
_COMPOUND = re.compile(r"[,，:：]\s*(?:can|could|would|should|do|does|how|why|what|where|when|你|能|请|该|怎么|如何)", re.I)


_ASK_PREFACE = re.compile(r"(?:请问|请教|(?:我想|想|顺便|冒昧)?问(?:你)?(?:一下|个问题)?|打扰(?:一下)?|"
                          r"请|你好|您好|please|hello|hi|hey|excuseme|quickquestion|justwondering|bytheway)+", re.I)
_CLAUSE = re.compile(r"[^，,。.!！?？；;\n]*$")
_DIRECTED = re.compile(r"你|请|务必|要求|帮我|让|希望|\byou\b", re.I)
_REPORTED_CN = re.compile(r"(?:(?:今天|昨天|前天|上周|昨晚|今晚|当时|后来)\s*)?我(?:们)?"
                          r"(?P<aspect>(?:(?:通常|总是|经常|习惯|一向|偶尔|曾经|已经|刚刚|刚才|又))*?)"
                          r"(?:(?:把|将)[^，,。！？!?；;]{1,36})?")
_REPORTED_EN = re.compile(r"(?:I|we)\s+(?:usually|always|often|used to)", re.I)
_ADD_REQUEST = re.compile(r"(?:(?:请|帮我|务必)(?:记住|记牢|记下)|please remember)", re.I)


def _management_prefix(body):
    """Keep declarative text. A destructive request anywhere withholds the whole utterance."""
    end = len(body)
    for request in _MANAGE.finditer(body):
        clause = _CLAUSE.search(body[:request.start()])
        lead = clause.group().strip()
        report = _REPORTED_CN.fullmatch(lead)
        reported = not _DIRECTED.search(lead) and (
            _REPORTED_EN.fullmatch(lead) or report and (report["aspect"] or body[request.end():].startswith(("了", "过"))))
        if reported:
            continue
        if _ADD_REQUEST.fullmatch(request.group()):
            end = min(end, clause.start())
            continue
        return ""
    return body[:end].rstrip("，,；; \t") if end < len(body) else body


def _substance(text):
    return re.sub(r"[\W_]+", "", text)


def eligible_turn(turn):
    return (turn.get("origin") == "main" and turn.get("completed") is True
            and turn.get("status", "current") == "current" and turn.get("public", True) is True
            and turn.get("user_record_public", True) is True
            and not any(turn.get(k) for k in ("local_only", "sensitive", "care_source", "attachment_refs", "pasted_text_captured")))


def chunks(body):
    """Accumulate contiguous sentences and choose diverse spans without rewriting bytes."""
    if (not body or _PRIVATE.search(body) or _SECRET.search(body) or correction_signal(body)
            or body.lstrip().startswith("/egg")):
        return []
    body = _management_prefix(body)
    spans = []
    pending = ""
    def flush():
        nonlocal pending
        quote = pending.strip()
        pending = ""
        content = _substance(quote)
        if len(content.encode()) >= 12 and not _SOCIAL.fullmatch(content):
            spans.append((len(spans), quote, len(set(content.casefold())), len(content.encode())))
    for match in _SENTENCE.finditer(body):
        sentence = match.group()
        stripped = sentence.strip()
        compound = _COMPOUND.search(stripped)
        short_question = (stripped.endswith(("?", "？")) and len(stripped.encode()) <= 60
                          and (not compound or _ASK_PREFACE.fullmatch(_substance(stripped[:compound.start()]))))
        if short_question or _SOCIAL.fullmatch(_substance(stripped)):
            flush()
            continue
        if len((pending + sentence).encode()) > 336:
            flush()
        start, size = 0, len(pending.encode())
        for pos, ch in enumerate(sentence):
            width = len(ch.encode())
            if size + width > 336:
                pending += sentence[start:pos]
                flush()
                start, size = pos, 0
            size += width
        pending += sentence[start:]
    flush()
    chosen = sorted(spans, key=lambda row: (-row[2], -row[3], row[0]))[:4]
    return [quote for _, quote, _, _ in sorted(chosen)]


def stage(turn, payload, event, snap, changes, exports):
    if (not eligible_turn(turn) or payload.get("public") is not True or payload.get("sensitive")
            or event.get("attachment_refs") or _PRIVATE.search(turn.get("assistant_text", ""))):
        return
    ref = turn["user_event_ref"]
    source = {**source_location(turn), **{k: turn[k] for k in ("role_id", "user_id", "turn_id", "turn_ref")},
              "origin": "main", "user_event_ref": ref, "ref": ref, "speaker": "user", "at": turn["at"]}
    edits = []
    for index, quote in enumerate(chunks(turn["user_text"])):
        mid = stable_id("utter", turn["role_id"], turn["turn_ref"], ref, index)
        row = dict(memory_id=mid, role_id=turn["role_id"], status="current", storage="active",
                   kind="fact", kind_status="resolved", user_record=True, owner_role="user", speaker="user",
                   source=source, evidence_refs=[ref], first_user_evidence_at=turn["at"], body=quote,
                   importance=.2, trait_matches={}, attributes=[], topics=[], entities=[], pinned=False,
                   confirmations_after_creation=0, event_date=None, utter_part=index)
        if source.get("project_id"):
            row["scope"] = "project"
        edits.append(change("memories", mid, row))
        exports.append({"object_kind": "memory", "object_id": mid})
    rescore(edits, snap["policy"], turn["at"])
    changes.extend(edits)


def backfill_user_records(service, ctx, *, legacy_public_refs=()):
    """Backfill one owner's history. Trusted importers may attest public legacy events.

    Old turns did not persist the public bit. An existing assistant transcript is
    also proof that the same append passed the public gate. A private modern turn
    always wins over any historical attestation.
    """
    require(ctx.get("origin") == "worker", "历史索引仅限后台", "denied")
    role, user = ctx["role_id"], ctx["user_id"]
    store = service.store
    snap = service.snapshot(ctx)
    proven = set(legacy_public_refs)
    changes, exports = [], []
    with store._transaction() as db:
        require(store._epoch(db, role) == snap["epoch"], "历史索引版本已变化", "conflict")
        hidden = store._hidden_targets(db, role, user)
        for turn in store._visible_records(db, role, "turns").values():
            if not eligible_turn(turn) or turn.get("user_id") != user:
                continue
            ref = turn.get("user_event_ref")
            if not ref or ref in hidden:
                continue
            siblings = privacy.source_rows(db, role, ref)
            if any(row["memory_id"] in hidden or privacy.retirement(row) for row in siblings):
                continue
            public = turn.get("user_record_public", turn.get("public"))
            if public is None:
                public = ref in proven or any(
                    row.get("assistant_record") and row.get("source", {}).get("turn_ref") == turn.get("turn_ref")
                    for row in privacy.source_rows(db, role, turn.get("assistant_event_ref")))
            if public is not True:
                continue
            edits, jobs = [], []
            stage(turn, {"public": True}, {}, snap, edits, jobs)
            existing = {row["memory_id"] for row in siblings}
            for edit, job in zip(edits, jobs, strict=True):
                if edit["key"] not in existing:
                    changes.append(edit)
                    exports.append(job)
    if changes:
        store.commit(ctx, {"op_id": stable_id("utter-backfill", role, user, snap["epoch"]),
                           "expected_epoch": snap["epoch"], "changes": changes, "export_keys": exports})
    return {"added": len(changes), "check_vectors": bool(changes)}
