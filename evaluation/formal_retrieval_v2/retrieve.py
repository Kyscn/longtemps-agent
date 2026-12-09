"""Read only questions and synthetic snapshots. Runs inside one frozen release at a time."""
import argparse
from contextlib import ExitStack, contextmanager
from datetime import datetime
import json
from pathlib import Path
import re
import sys
from tempfile import TemporaryDirectory
from unittest.mock import patch


K = 4
BUDGET = 600
POLICY_DIRECTIONS = {"细节": .82, "场景": .66}


def rpc(service, method, context, **payload):
    answer = service.handle({"type": "request", "contract": "1.0", "request_id": method,
                             "method": method, "context": context, "payload": payload})
    if not answer["ok"]:
        raise ValueError(f"{method}: {answer['error']}")
    return answer["result"]


def source_ref(row):
    return row["session"] + "/" + row["id"]


def context(case, *, origin="main", source=None):
    if source is None:
        session, project, project_name = case["session"], case["project"], "排程室"
        turn = case["id"]+"-query"
    else:
        session, project, project_name = source["session"], source["project"], source["project_name"]
        turn = source["id"]
    return {"role_id": case["id"], "user_id": "synthetic-user", "origin": origin,
            "session_id": session, "project_id": project, "project_name": project_name, "turn_id": turn}


def seed(service, case, clock):
    from persona_memory.app.common import DEFAULT_POLICY, change, stable_id

    changes, evidence = [], []
    for row in case["memories"]:
        now = row["at"]
        clock[0] = datetime.fromisoformat(now)
        user_ref = source_ref(row)
        assistant_ref = user_ref+"-reply"
        speaker = row["speaker"]
        if speaker not in ("user", "assistant"):
            raise ValueError("来源角色必须是原始回合的 user 或 assistant")
        user_text = row["source_text"] if speaker == "user" else "请接着说。"
        assistant_text = row["source_text"] if speaker == "assistant" else "收到这段记录。"
        source_context = context(case, source=row)
        turn = rpc(service, "turn.append", source_context, op_id="fixture-"+row["id"],
                   user_event_ref=user_ref, user_text=user_text, assistant_event_ref=assistant_ref,
                   assistant_text=assistant_text, completed_at=now)
        # The released evidence table accepts only user assertions. An assistant
        # source instead references the registered turn and its assistant event.
        ref = user_ref if speaker == "user" else turn["turn_ref"]
        event_ref = user_ref if speaker == "user" else assistant_ref
        source = {"session_id": row["session"], "project_id": row["project"], "project_name": row["project_name"],
                  f"{speaker}_event_ref": event_ref, "ref": event_ref, "turn_ref": turn["turn_ref"],
                  "speaker": speaker, "origin": "main", "user_id": "synthetic-user"}
        # The legacy policy requires this date to age any memory. Both sides
        # of the actual turn occurred at 'now'; the source above owns authorship.
        value = {"memory_id": row["id"], "role_id": case["id"], "status": row["state"], "storage": "active",
                 "body": row["body"], "source": source, "evidence_refs": [ref], "kind": row["kind"],
                 "event_date": now[:10] if row["kind"] == "event" else None,
                 "first_user_evidence_at": now, "importance": row["importance"], "trait_matches": row["trait_matches"],
                 "attributes": [{**a, "evidence": ref, "polarity": a["polarity"]} for a in row["fields"]],
                 "entities": row["entities"], "topics": row["topics"],
                 **{k: row[k] for k in ("valid_from", "valid_to") if k in row}}
        changes.append(change("memories", row["id"], value))
        evidence.append(ref)
        if row["muted"]:
            user = source_context["user_id"]
            changes.append(change("feedback", stable_id("feedback", user, row["id"]),
                                  {"user_id": user, "target": row["id"], "mute": True}))
    changes.append(change("policies", "current", {
        **DEFAULT_POLICY, "status": "current", "directions": POLICY_DIRECTIONS}))
    clock[0] = datetime.fromisoformat(case["at"])
    worker = service.context(context(case, origin="worker"), "job.status")
    worker["request_hash"] = stable_id("fixture", case["id"])
    snapshot = service.snapshot(worker)
    service.commit(worker, "snapshot-"+case["id"], snapshot, changes, refs=evidence, refresh_mood=False)
    return check_sources(service, worker, case)


def check_sources(service, ctx, case):
    turns = service.store.records(ctx, "turns")
    user_evidence = service.store.records(ctx, "evidence")
    with service.store._transaction() as db:
        rows = db.execute("""SELECT h.key, v.value FROM heads AS h JOIN versions AS v
                             USING (role, collection, key, revision)
                             WHERE h.role=? AND h.collection='memories'""", (ctx["role_id"],))
        memories = {mid: json.loads(raw) for mid, raw in rows}
    trace = []
    for row in case["memories"]:
        memory = memories[row["id"]]
        source = memory["source"]
        speaker = source["speaker"]
        turn = turns[source["turn_ref"]]
        event_ref = turn[f"{speaker}_event_ref"]
        text = turn[f"{speaker}_text"]
        if (speaker != row["speaker"] or text != row["source_text"] or event_ref != source["ref"] or
                event_ref != source[f"{speaker}_event_ref"] or memory["status"] != row["state"]):
            raise ValueError("SQLite 回合、来源事件与预置记忆不一致")
        if speaker == "assistant":
            if (event_ref in user_evidence or turn["user_text"] == text or
                    memory["evidence_refs"] != [turn["turn_ref"]] or "user_event_ref" in source):
                raise ValueError("助手材料进入用户证据或未绑定其原始回合")
        elif user_evidence[event_ref]["text"] != text or memory["evidence_refs"] != [event_ref]:
            raise ValueError("用户材料未链接到用户原话")
        trace.append({"id": row["id"], "speaker": speaker, "turn_ref": turn["turn_ref"],
                      "event_ref": event_ref, "text": text, "at": turn["at"]})
    return trace


def serialize(item):
    from persona_memory.retrieval.material import serialize_public_item
    return serialize_public_item(item)


def material_size(item):
    return len(serialize(item).encode("utf-8"))


@contextmanager
def observe_candidates(store, phase, calls):
    """Record the release's actual store results before the caller removes any rows."""
    seen = set()
    def observed(method, name):
        def invoke(*args, **kwargs):
            result = method(*args, **kwargs)
            rows = result[0] if name == "named_fact_candidates" else result
            ids = list(dict.fromkeys(row["memory"]["memory_id"] for row in rows))
            calls.append({"phase": phase, "route": name, "available": True, "called": True, "ids": ids})
            seen.add(name)
            return result
        return invoke
    with ExitStack() as stack:
        for name in ("active_candidates", "named_fact_candidates"):
            method = getattr(store, name, None)
            if method is not None:
                stack.enter_context(patch.object(store, name, observed(method, name)))
        yield
    for name in ("active_candidates", "named_fact_candidates"):
        if name not in seen:
            calls.append({"phase": phase, "route": name, "available": hasattr(store, name),
                          "called": False, "ids": []})


def release_material(service, case):
    """Use the normal service routes and preserve the actual delivery order."""
    req = context(case)
    ref = f"{req['session_id']}/{req['turn_id']}"
    delivered, candidates, aux_refs, store_calls = [], [], set(), []
    scope = None

    def receive(response, phase):
        nonlocal scope
        trace = service.last_trace
        rows = trace.get("candidates", []) if isinstance(trace, dict) else []
        candidates.extend({"id": row["memory_id"], "phase": phase, "phase_rank": ix, "grade": row["grade"],
                           "score_65I_35A_decay": row["raw"], "decision": row["decision"]}
                          for ix, row in enumerate(rows, 1))
        selected = sorted((row for row in rows if row["selected"]), key=lambda row: row["selection_order"])
        if len(selected) != len(response["public_items"]):
            raise ValueError("无法把公开材料对应到真实检索轨迹")
        delivered.extend({"id": row["memory_id"], "item": item}
                         for row, item in zip(selected, response["public_items"], strict=True))
        receipt = response.get("verified_answer")
        if receipt:
            if receipt["kind"] != "field_scope":
                raise ValueError("本语料出现了公开短材料评测范围外的特殊回答通道")
            scope = receipt["status"]
        event = service.events[req["role_id"], req["session_id"], req["turn_id"]]
        aux_refs.update(event.get("association_refs", {}))
        return response["budget"]

    service.last_trace = {}
    with observe_candidates(service.store, "prefetch", store_calls):
        prepared = rpc(service, "turn.prepare", req, user_event_ref=ref, user_text=case["question"],
                       recent_public=[], allow_direct_answer=False)
    budget = receive(prepared, "prefetch")
    if case["mode"] == "lookup":
        service.last_trace = {}
        with observe_candidates(service.store, "tool", store_calls):
            queried = rpc(service, "memory.query", req, user_event_ref=ref, query={})
        budget = receive(queried, "tool")
    from persona_memory.retrieval import material as wire_format
    if not hasattr(wire_format, "prepared_wire"):
        size = sum(material_size(row["item"]) for row in delivered)
    else:
        from persona_memory.retrieval.material import prepared_wire, shared_project, group_heading, delivery_packet
        from persona_memory.retrieval.answer_value import warning_line
        block=prepared_wire(prepared,case["question"],req["session_id"])
        size=len(block.encode()) if prepared["public_items"] else 0
        if case["mode"]=="lookup" and queried["public_items"]:
            project=shared_project(queried["public_items"])
            note=warning_line(case["question"],queried.get("unmatched_anchors",[]))
            note=note if note and note not in block.splitlines() else ""
            header=group_heading(project) if note or project!=shared_project(prepared["public_items"]) else ""
            extra=delivery_packet(queried["public_items"],header,note,limit=BUDGET-1-len(block.encode()))
            size=len((block+"\n"+extra).encode())
    if size!=budget["used_tokens"] or not 0 <= size <= BUDGET or len(delivered) != budget["used_items"]:
        raise ValueError("校验短材料字节数与实际服务预算不一致")
    return {"items": delivered, "bytes": size, "scope": scope,
            "aux_associations": sorted(aux_refs), "rank_trace": candidates, "store_candidates": store_calls}


def trigrams(text):
    parts = re.findall(r"[^\W_]+", text.casefold())
    return sorted({part[i:i+3] for part in parts for i in range(len(part)-2)})


def fts_material(service, case):
    """Index eligible documents only, so excluded text cannot affect MATCH or BM25's IDF."""
    from persona_memory.app.reply_basis import hidden
    from persona_memory.store.index import apply_validity

    query = " OR ".join(f'"{token}"' for token in trigrams(case["question"]))
    result = {"items": [], "bytes": 0, "scope": None, "aux_associations": [], "rank_trace": [],
              "store_candidates": [{"phase": "fts5", "route": "pool_fts.match", "available": True,
                                    "called": False, "ids": []}]}
    if not query:
        return result
    req = context(case)
    muted = hidden(service, req)
    maximum = 2 if case["mode"] == "prefetch" else K
    with service.store._transaction() as db:
        docs = db.execute("SELECT key, value FROM active_docs WHERE role=? AND status='current'",
                          (req["role_id"],))
        eligible = {}
        for mid, raw in docs:
            m = json.loads(raw)
            if (mid in muted or muted.intersection(m.get("evidence_refs", ())) or
                    m["source"]["ref"] in muted or not apply_validity(m, case["at"])):
                continue
            eligible[mid] = m
        db.execute("CREATE VIRTUAL TABLE temp.pool_fts USING fts5(key UNINDEXED, body, tokenize='trigram')")
        db.executemany("INSERT INTO temp.pool_fts VALUES (?,?)", ((k, m["body"]) for k, m in eligible.items()))
        hits = db.execute("""SELECT key, bm25(pool_fts) AS rank FROM temp.pool_fts
                             WHERE pool_fts MATCH ? ORDER BY rank, key""", (query,))
        for ix, (mid, rank) in enumerate(hits, 1):
            memory = eligible[mid]
            source = memory["source"]
            item = {"text": memory["body"], "speaker": source["speaker"], "source_project": source["project_name"]}
            cost = material_size(item)
            decision = "selected"
            if len(result["items"]) == maximum:
                decision = "item_limit"
            elif result["bytes"]+cost > BUDGET:
                decision = "token_limit"
            else:
                result["items"].append({"id": mid, "item": item})
                result["bytes"] += cost
            result["rank_trace"].append({"id": mid, "phase": "fts5", "phase_rank": ix,
                                         "bm25": rank, "decision": decision})
        db.execute("DROP TABLE temp.pool_fts")
    result["store_candidates"][0].update(called=True, ids=[row["id"] for row in result["rank_trace"]])
    return result


def retrieve(cases, runner):
    from persona_memory.app.service import Service

    outputs = []
    with TemporaryDirectory(prefix="dsh-formal-retrieval-") as scratch:
        # One actual SQLite index per episode. FTS5 corpus statistics and queries
        # must never depend on a later episode, including within the same split.
        for case in cases:
            try:
                clock = [datetime.fromisoformat(case["at"])]
                with Service(":memory:", Path(scratch)/case["id"], clock=lambda: clock[0]) as service:
                    sources = seed(service, case, clock)
                    result = runner(service, case)
                result["id"] = case["id"]
                result["seed_trace"] = sources
                result["top20"] = {phase: [r["id"] for r in result["rank_trace"] if r["phase"] == phase][:20]
                                   for phase in (("fts5",) if runner is fts_material else ("prefetch", "tool"))}
                outputs.append(result)
            except (ValueError, KeyError, RuntimeError) as error:
                raise RuntimeError(f"检索夹具 {case['id']} 运行失败: {error}") from error
    return outputs


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("package", type=Path)
    parser.add_argument("mode", choices=("release", "fts5"))
    args = parser.parse_args()
    sys.path.insert(0, str(args.package.resolve(strict=True)))
    import persona_memory
    if not Path(persona_memory.__file__).is_relative_to(args.package.resolve()):
        raise RuntimeError("加载的服务不属于所选安装包")
    cases = json.load(sys.stdin)
    rows = retrieve(cases, fts_material if args.mode == "fts5" else release_material)
    json.dump(rows, sys.stdout, ensure_ascii=False, allow_nan=False)


if __name__ == "__main__":
    main()
