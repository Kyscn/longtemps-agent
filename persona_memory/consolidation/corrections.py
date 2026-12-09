"""Keep an amendment and the statement it updates in separate write transactions."""
import re


_UPDATE = re.compile(r"(?:改[成为到]|更改[成为]|变更为|调整[成为到])")
_PREVIOUS_FIELD = re.compile(
    r"^(?:刚才|刚刚|方才|前面|上一条|上条)(?:说的|提到的|的)?\s*"
    r"(?:把|将)?(?:那个|这个)?(?P<field>[\w·-]{2,32}?)(?:请|要)?\s*" + _UPDATE.pattern)


def before_update(turns):
    # An earlier value must commit (or reach a final failure) before the update
    # gets a fresh frozen view of targets and their revisions.
    from .atomic import CHANGE, time_fragment
    for position, turn in enumerate(turns):
        if _UPDATE.search(turn["user_text"]) or CHANGE.search(turn["user_text"]):
            # Pure clock fragments cannot be finalized as a prior event in their own right.
            if position and all(time_fragment(t["user_text"]) and t.get("project_id") == turn.get("project_id")
                                for t in turns[:position]):
                return turns[:position + 1]
            return turns[:position] if position else turns[:1]
    return turns


def previous_field(text):
    match = _PREVIOUS_FIELD.match(text.strip())
    return match["field"] if match else None


def previous_targets(store, ctx, turns, previous):
    """Reopen the immediately preceding write receipt for an explicit 'that field' update."""
    if len(turns) != 1 or not previous:
        return {}
    turn, prior = turns[0], previous[-1]
    field = previous_field(turn["user_text"])
    if (not field or field not in prior["user_text"] or turn["session_id"] != prior["session_id"]
            or turn.get("project_id") != prior.get("project_id") or turn["turn"] != prior["turn"] + 1):
        return {}
    ref = prior["user_event_ref"]
    witness = store.mood_witness(ctx, ref) or {}
    targets = {}
    for memory, _ in witness.get("memories", ()):
        mid = memory["memory_id"]
        if field not in memory.get("body", ""):
            continue
        # Uses the same current, mute, validity and author checks as opening a quote in the panel.
        hit = store.quote_witness(ctx, mid, ref, field)
        if hit and hit["speaker"] == hit["author"] == "user" and hit["session_id"] == turn["session_id"]:
            targets[mid] = {"memory":memory, "update_field":field}
    return targets
