"""Read only questions and synthetic snapshots. Runs inside one frozen release at a time."""
import argparse
from datetime import datetime
import json
from pathlib import Path
import re
import sys
from tempfile import TemporaryDirectory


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
        ref = source_ref(row)
        source_context = context(case, source=row)
        rpc(service, "turn.append", source_context, op_id="fixture-"+row["id"],
            user_event_ref=ref, user_text=row["source_text"], assistant_event_ref=ref+"-reply",
            assistant_text="收到这段记录。", completed_at=now)
        source = {"session_id": row["session"], "project_id": row["project"], "project_name": row["project_name"],
                  "user_event_ref": ref, "speaker": row["speaker"], "origin": "main", "user_id": "synthetic-user"}
        value = {"memory_id": row["id"], "role_id": case["id"], "status": row["state"], "storage": "active",
                 "body": row["body"], "source": source, "evidence_refs": [ref], "kind": row["kind"],
                 "event_date": now[:10] if row["kind"] == "event" else None,
                 "first_user_evidence_at": now, "importance": row["importance"], "trait_matches": row["trait_matches"],
                 "attributes": [{**a, "evidence": ref, "polarity": "affirmed"} for a in row["fields"]],
                 "entities": row["entities"], "topics": row["topics"]}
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


def serialize(item):
    from persona_memory.retrieval.material import serialize_public_item
    return serialize_public_item(item)


def material_size(item):
    return len(serialize(item).encode("utf-8"))


def release_material(service, case):
    """Use the normal service routes and preserve the actual delivery order."""
    req = context(case)
    ref = f"{req['session_id']}/{req['turn_id']}"
    delivered, candidates, aux_refs = [], [], set()
    scope = None

    def receive(response):
        nonlocal scope
        trace = service.last_trace
        rows = trace.get("candidates", []) if isinstance(trace, dict) else []
        candidates.extend({"id": row["memory_id"], "grade": row["grade"], "score_65I_35A_decay": row["raw"],
                           "decision": row["decision"]} for row in rows)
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
    prepared = rpc(service, "turn.prepare", req, user_event_ref=ref, user_text=case["question"],
                   recent_public=[], allow_direct_answer=False)
    budget = receive(prepared)
    if case["mode"] == "lookup":
        service.last_trace = {}
        queried = rpc(service, "memory.query", req, user_event_ref=ref, query={})
        budget = receive(queried)
    size = sum(material_size(row["item"]) for row in delivered)
    if size != budget["used_tokens"] or len(delivered) != budget["used_items"]:
        raise ValueError("校验短材料字节数与实际服务预算不一致")
    return {"items": delivered, "bytes": size, "scope": scope,
            "aux_associations": sorted(aux_refs), "rank_trace": candidates}


def trigrams(text):
    parts = re.findall(r"[^\W_]+", text.casefold())
    return sorted({part[i:i+3] for part in parts for i in range(len(part)-2)})


def fts_material(service, case):
    """FTS5 over the identical body index. Visibility filters do not change BM25 scores."""
    from persona_memory.app.reply_basis import hidden
    from persona_memory.store.index import apply_validity

    query = " OR ".join(f'"{token}"' for token in trigrams(case["question"]))
    result = {"items": [], "bytes": 0, "scope": None, "aux_associations": [], "rank_trace": []}
    if not query:
        return result
    req = context(case)
    muted = hidden(service, req)
    maximum = 2 if case["mode"] == "prefetch" else K
    with service.store._transaction() as db:
        hits = db.execute("""SELECT d.value, bm25(active_fts) AS rank
                             FROM active_fts JOIN active_docs d
                               ON active_fts.role = d.role AND active_fts.key = d.key
                             WHERE active_fts MATCH ? AND active_fts.role = ?
                             ORDER BY rank, d.key""", (query, req["role_id"]))
        for raw, rank in hits:
            memory = json.loads(raw)
            mid = memory["memory_id"]
            if mid in muted or muted.intersection(memory.get("evidence_refs", ())) or not apply_validity(memory, case["at"]):
                continue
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
            result["rank_trace"].append({"id": mid, "bm25": rank, "decision": decision})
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
                    seed(service, case, clock)
                    result = runner(service, case)
                result["id"] = case["id"]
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
