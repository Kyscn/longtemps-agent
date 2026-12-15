"""Index literal public replies in the same transaction as their completed turn."""
import re

from .common import change, stable_id
from .persona_bridge import rescore
from ..provenance import source_location

_REFUSAL = re.compile(r"无法核实|没有核实到|没(?:有)?(?:更多)?可用(?:信息|材料)|不能确认|记不清|无法确认|cannot verify|no (?:verified|available) information", re.I)
_SMALL_TALK = re.compile(r"(?:你好|好的?|收到|知道了|嗯+|哦+|谢谢|不客气|没问题|明白了|晚安|早安|[，,。.!！\s])+", re.I)
_PRIVATE = re.compile(r"sk-[\w-]{8,}|AIza[\w-]{16,}|ghp_\w{16,}|AKIA\w{12,}|\bBearer\s+\S+|BEGIN [A-Z ]*PRIVATE KEY|\.env\b|\.credentials\.ya?ml|credentials\.json|id_rsa|(?:api_key|secret_key|access_token|password)[\"']?\s*[:=]", re.I)


def chunks(body):
    """Choose at most four informative, literal spans in original order."""
    blocks = []
    pending = ""
    def flush(span):
        text = span.strip()
        substantive = re.sub(r"[\W_]+", "", text, flags=re.UNICODE)
        if len(substantive.encode("utf-8")) >= 24:
            blocks.append((len(blocks), text, len(set(substantive.casefold())), len(substantive)))
    for match in re.finditer(r".+?(?:[。！？!?；;]+|[.](?=\s|$)|\n+|$)\s*", body, re.S):
        sentence = match.group()
        if len((pending + sentence).encode("utf-8")) <= 336:
            pending += sentence
            continue
        flush(pending)
        pending = ""
        used = 0
        for char in sentence:
            width = len(char.encode("utf-8"))
            if used + width > 336:
                flush(pending)
                pending = ""
                used = 0
            pending += char
            used += width
    flush(pending)
    # Lexical diversity and the amount of substantive text favour explanation over headings.
    best = sorted(blocks, key=lambda b: (-b[2], -b[3], b[0]))[:4]
    for _, text, _, _ in sorted(best):
        yield text


def stage(turn, payload, event, snap, changes, exports):
    body = turn["assistant_text"].strip()
    if (turn["origin"] != "main" or not turn.get("completed") or payload.get("public") is not True
            or payload.get("sensitive") or turn.get("care_source") or event.get("attachment_refs")
            or turn.get("pasted_text_captured") or _PRIVATE.search(turn["user_text"] + "\n" + body)
            or len(re.sub(r"\s", "", body)) < 12 or _REFUSAL.search(body) or _SMALL_TALK.fullmatch(body)):
        return
    ref = turn["assistant_event_ref"]
    if ref == turn["user_event_ref"]:
        return
    stamp = turn["completed_at"]
    source = {**source_location(turn), **{k:turn[k] for k in (
        "role_id", "user_id", "turn_id", "origin", "turn_ref", "assistant_event_ref", "user_event_ref")},
        "ref":ref, "speaker":"assistant", "at":stamp}
    # The turn and its assistant_speech_drawer row are the authoritative event.
    # Keep the user-only evidence collection closed to assistant replies.
    edits = []
    advised = bool(re.search(r"建议|推荐|怎么选|怎么做|如何|recommend|suggest|advice|how (?:do|can|should)", turn["user_text"], re.I)
                   or re.search(r"建议|推荐|recommend|suggest", body, re.I))
    inputs = [v.get("memory_id") for v in event.get("seen", ()) if isinstance(v,dict)]
    inputs.extend(payload.get("injected_hot_ids") or ())
    inputs = list(dict.fromkeys(v for v in inputs if isinstance(v,str)))
    for index, quote in enumerate(chunks(body)):
        mid = stable_id("reply", turn["role_id"], turn["turn_ref"], ref, index)
        row = {"memory_id":mid, "role_id":turn["role_id"], "status":"current", "storage":"active",
               "kind":"fact", "kind_status":"resolved", "assistant_record":True, "owner_role":"assistant", "speaker":"assistant",
               "source":source, "evidence_refs":[ref], "first_user_evidence_at":stamp,
               "body":quote, "importance":.2, "trait_matches":{}, "attributes":[], "topics":[],
               "entities":[], "pinned":False, "confirmations_after_creation":0, "event_date":None}
        if source.get("project_id"):
            row["scope"] = "project"
        row.update(source_refs=inputs, reply_part=index, advice_reply=advised)
        edits.append(change("memories", mid, row))
        exports.append({"object_kind":"memory", "object_id":mid})
    rescore(edits, snap["policy"], stamp)
    changes.extend(edits)
