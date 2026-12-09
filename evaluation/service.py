"""Replay fictional turns through T00's API. Public calls perform every write."""
from collections import defaultdict
from contextlib import contextmanager
from datetime import datetime, timedelta
import json
from pathlib import Path
from queue import Queue, Empty
import subprocess
import sys
from tempfile import TemporaryDirectory
from threading import Thread
from time import perf_counter

from .service_model import ConfiguredModel, ModelUnavailable
from .responders import ANSWER_PROMPT, messages

BASE = datetime.fromisoformat("2026-12-01T10:00:00+08:00")
DAYS = (0, 45, 90, 180, 365)
PROJECT = Path(__file__).resolve().parents[1]


class RPCError(RuntimeError):
    pass


@contextmanager
def transport_at(folder, clock, mode):
    db, ws = folder/"fiction.db", folder/"workspaces"
    if mode == "service":
        from persona_memory.app import Service
        with Service(db, ws, clock=clock, small_library=True) as service:
            yield service.handle, service
        return
    if mode != "cli":
        raise ValueError("transport must be service or cli")
    args = [sys.executable, "-X", "utf8", "-m", "persona_memory", "serve",
            "--db", str(db), "--workspace", str(ws)]
    with subprocess.Popen(args, cwd=PROJECT, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                          stderr=subprocess.DEVNULL, text=True, encoding="utf-8") as child:
        replies = Queue()
        def read():
            for line in child.stdout:
                replies.put(line)
            replies.put(None)
        thread = Thread(target=read, daemon=True)
        thread.start()

        def send(envelope):
            child.stdin.write(json.dumps(envelope, ensure_ascii=False) + "\n")
            child.stdin.flush()
            try:
                line = replies.get(timeout=20)
            except Empty:
                raise RPCError("cli response timeout") from None
            if line is None:
                raise RPCError("cli ended before response")
            return json.loads(line)
        try:
            yield send, None
        finally:
            child.stdin.close()
            try:
                child.wait(timeout=5)
            except subprocess.TimeoutExpired:
                child.kill()
                child.wait()
            thread.join(timeout=2)


class Client:
    def __init__(self, send):
        self.send = send
        self.calls = 0

    def call(self, method, context, payload):
        self.calls += 1
        rid = "t09-" + str(self.calls)
        response = self.send({"type":"request", "contract":"1.0", "request_id":rid,
                              "method":method, "context":context, "payload":payload})
        if not isinstance(response, dict) or (response.get("contract"), response.get("type"),
              response.get("request_id")) != ("1.0", "response", rid):
            raise RPCError(f"{method}: invalid response envelope")
        if response.get("ok") is not True:
            raise RPCError(f"{method}: {response.get('error', {}).get('code', 'unknown')}")
        return response["result"]


def fixed_proposal(record, ref, known_topics):
    text = record["text"]
    stated = record.get("event_date")
    at = BASE - timedelta(days=record["age_days"])
    date = stated if stated and stated in text else None
    if "昨天" in text:
        date = (at - timedelta(days=1)).date().isoformat()
    elif "今天" in text:
        date = at.date().isoformat()
    fields = {"kind":record["kind"], "body":text, "event_date":date,
              "topics":[t for t in record["topics"] if t in known_topics] or ["未归类"],
              "entities":record["entities"], "importance":record["importance"], "trait_matches":{},
              "attributes":[{"subject":(record["entities"] or ["user"])[0], "key":k, "value":v,
                             "polarity":record.get("polarity", {}).get(k, "affirmed"), "evidence":ref}
                            for k, v in record["attributes"].items() if v in text]}
    if fields["kind"] == "agreement":
        fields["agreement_mode"] = record.get("agreement_mode", "ordinary")
        if fields["agreement_mode"] == "standing":
            fields.update(applicable_topics=fields["topics"], rule_action=record["attributes"]["action"])
    return {"action":"create", "target_id":None, "expected_revision":None, "fields":fields,
            "evidence_refs":[ref], "quotes":[{"ref":ref, "quote":text}], "reason":"虚构回合的固定提案"}


def context(case_id, session_id, turn, origin="main"):
    return {"role_id":case_id, "session_id":session_id, "turn_id":str(turn), "origin":origin}


def append(cli, c, ref, text, at):
    bound = {"user_event_ref":ref, "user_text":text}
    cli.call("turn.prepare", c, {**bound, "recent_public":[]})
    payload = {**bound, "op_id":"append-"+ref, "assistant_event_ref":ref+"-a",
               "assistant_text":"知道了。", "completed_at":at.isoformat()}
    cli.call("turn.append", c, payload)


def pressure_fixtures(case_id):
    for i in range(12):
        entity = f"校准纸样{i+1}"
        yield {"id":f"{case_id}-fill-{i}", "case_id":case_id, "kind":"event", "text":f"今天画了{entity}。",
               "age_days":0, "topics":["未归类"], "entities":[entity], "attributes":{"sample":entity},
               "importance":0.4, "status":"current", "storage":"active", "scope":"main"}


def populate(client, case, records, now, known_topics, model, costs):
    timeline = list(records)
    if any(r["storage"] == "archived" for r in records):
        timeline.extend(pressure_fixtures(case))
    role = context(case, "fiction-history", 1)
    worker = dict(role, origin="worker")
    refs = {}
    for i, r in enumerate(sorted(timeline, key=lambda r: -r["age_days"]), start=1):
        ref = f"fiction-history/{i}"
        now[0] = BASE - timedelta(days=r["age_days"])
        append(client, dict(role, turn_id=str(i)), ref, r["text"], now[0])
        refs[ref] = r
    now[0] = BASE
    completed = set()
    while len(completed) < len(refs):
        job = client.call("job.prepare", worker, {"purpose":"extract", "source_session_id":"fiction-history"})["job"]
        if not job or not set(job["source_refs"]) - completed:
            raise RPCError("job.prepare: missing writable sources")
        if model:
            result = model.generate(job["messages"], purpose="extract", max_tokens=4096)
            costs.append({**result, "case_id":case, "purpose":"extract", "messages":job["messages"]})
            proposals = result["text"]
        else:
            proposals = {"proposals":[fixed_proposal(refs[ref], ref, known_topics) for ref in job["source_refs"]]}
        client.call("job.complete", worker, {"op_id":"commit-"+job["job_id"],
                                            "job_id":job["job_id"], "output":proposals})
        completed.update(job["source_refs"])
    for r in records:
        if r["status"] == "revoked":
            c = context(case, "fiction-revoke", r["id"])
            ref = "fiction-revoke/" + r["id"]
            client.call("turn.prepare", c, {"user_event_ref":ref, "user_text":"请撤回这件事："+r["text"],
                                            "recent_public":[]})
            out = client.call("memory.action", c, {"op_id":"revoke-"+r["id"], "action":"revoke",
                              "user_event_ref":ref, "target_hint":(r["entities"] or [r["text"]])[0]})
            if out["state"] != "ready":
                raise RPCError("memory.action: revoke state " + str(out["state"]))
    return {ref:r["id"] for ref,r in refs.items()}


def run_service(records, questions, *, seed=17, transport="service", model_command=None,
                model=None, days=DAYS):
    """Run the deployed strategy; A/B/D interventions use the separate benchmark harness."""
    if model_command and model is None:
        if model_command != "configured":
            raise ValueError("use model_command='configured' or supply a model with generate()")
        model = ConfiguredModel.from_environment()
    grouped = defaultdict(list)
    for r in records:
        grouped[r["case_id"]].append(r)
    cases = defaultdict(list)
    for q in questions:
        cases[q["case_id"]].append(q)
    table = json.loads((PROJECT/"persona_memory/retrieval/topics.json").read_text(encoding="utf-8"))
    known = {entry["key"] for entry in table["topics"]}
    result = {"backend":transport, "model":model.name if model else None, "seed":seed,
              "clock":"injected UTC+08:00" if transport == "service" else "service system clock",
              "extract":(model.name if model else "fixed synthetic proposal"),
              "query_slots":"frozen semantic slots", "days":list(days) if transport=="service" else [None],
              "topic_version":table["version"], "rows":[], "failures":[], "backend_model_calls":[],
              "rpc_calls":0, "maintenance":[], "source_maps":{}, "expected_questions":len(questions)}
    with TemporaryDirectory(prefix="t09-service-") as tmp:
        for case, prompts in cases.items():
            now = [BASE]
            client = None
            try:
                folder = Path(tmp)/case
                folder.mkdir()
                with transport_at(folder, lambda:now[0], transport) as (send, svc):
                    client = Client(send)
                    health = client.call("health", {}, {})
                    if health != {"service":"persona_memory", "ready":True}:
                        raise RPCError("health: unexpected result")
                    refs = populate(client, case, grouped[case], now, known, model, result["backend_model_calls"])
                    for day in result["days"]:
                        now[0] = BASE + timedelta(days=day or 0)
                        worker = context(case, "fiction-maint", day, "worker")
                        maintained = client.call("maintenance.run", worker, {"reason":"scheduled"})
                        result["maintenance"].append({"case_id":case, "day":day, **maintained})
                        if svc:
                            result["source_maps"].setdefault(case, {}).update({
                                m["memory_id"]: [refs[ref] for ref in m.get("evidence_refs",[]) if ref in refs]
                                for m in svc.store.records(worker, "memories").values()})
                        archived = [r for r in grouped[case] if r["storage"] == "archived"]
                        if archived and day in (None, 0):
                            archive_dir = folder/"workspaces"/"角色资料"/case/"存封记忆"/"条目"
                            bodies = [p.read_text(encoding="utf-8") for p in archive_dir.rglob("*.md")]
                            if any(not any(r["text"] in body for body in bodies) for r in archived):
                                raise RPCError("archive fixture did not reach published archive")
                        for q in prompts:
                            state = probe(client, svc, case, q, day, model)
                            state.update(observe(q, state, result["source_maps"].get(case)))
                            result["rows"].append(state)
            except (RPCError, OSError, ImportError, ModelUnavailable, ValueError, KeyError) as exc:
                result["failures"].append({"case_id":case, "question_ids":[q["id"] for q in prompts],
                          "error":str(exc), "time":now[0].isoformat(), "owner":"T00/T09"})
                if isinstance(exc, (ImportError, ModelUnavailable)):
                    break
            finally:
                if client:
                    result["rpc_calls"] += client.calls
    result["status"] = "complete" if not result["failures"] and len(result["rows"]) == len(questions)*len(result["days"]) else "incomplete"
    return result


def observe(question, state, source_map):
    expected = set(question["expected_ids"])
    evidence = selected = top4 = None
    if source_map is not None:
        all_ids = set()
        returned = set()
        ranked = []
        for trace in (state["prefetch_trace"], state["tool_trace"]):
            for row in trace.get("candidates", []):
                ids = source_map.get(row["memory_id"], [])
                all_ids.update(ids)
                if row.get("selected"):
                    returned.update(ids)
        # The explicit tool trace is sorted by T04 before quotas and projection.
        # Prefetch is separately counted as part of actually returned material.
        for row in state["tool_trace"].get("candidates", [])[:4]:
            ranked.extend(source_map.get(row["memory_id"], []))
        top4 = ranked
        evidence, selected = sorted(all_ids), sorted(returned)
    return {"expected_evidence_ids":sorted(expected), "candidate_evidence_ids":evidence,
            "selected_evidence_ids":selected, "candidate_has_expected":
            expected.issubset(evidence) if expected and evidence is not None else None,
            "top4_has_expected":expected.issubset(top4) if expected and top4 is not None else None,
            "top4_evidence_ids":top4,
            "public_selection_has_expected":expected.issubset(selected) if expected and selected is not None else None,
            "model_received_evidence_ids":selected if state["model_metrics"] is not None else None}


def probe(client, svc, case, q, day, model):
    c = context(case, "fiction-probe-"+str(day), q["id"])
    ref = "fiction-probe/"+str(day)+"-"+q["id"]
    start = perf_counter()
    prepared = client.call("turn.prepare", c, {"user_event_ref":ref, "user_text":q["text"], "recent_public":[]})
    pretrace = svc.last_trace if svc else None
    fields = ("topics", "entities", "asked_key", "intent", "must", "must_not", "scene_cues",
              "time_window", "reference_unresolved")
    query = {k:q[k] for k in fields if k in q}
    selected = client.call("memory.query", c, {"user_event_ref":ref, "query":query})
    materials = prepared["public_items"] + selected["public_items"]
    elapsed = round((perf_counter()-start)*1000, 3)
    answer = None
    if model:
        answer = model.generate(front_messages(q["text"], prepared["profile_text"], materials),
                                purpose="foreground", max_tokens=360)
    return {"id":q["id"], "case_id":case, "day":day, "profile_text":prepared["profile_text"],
            "public_items":materials, "budget":selected["budget"], "retrieval_ms":elapsed,
            "prefetch_trace":pretrace, "tool_trace":svc.last_trace if svc else None,
            "answer":answer["text"] if answer else None,
            "model_metrics":{k:v for k,v in answer.items() if k != "text"} if answer else None}


def front_messages(question, profile, materials):
    return messages(ANSWER_PROMPT, {"question":question, "history":[], "profile":profile, "materials":materials})


if __name__ == "__main__":
    import argparse
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--suite", choices=("smoke", "holdout"), default="smoke")
    parser.add_argument("--case", action="append")
    parser.add_argument("--days", nargs="+", type=int, default=DAYS)
    parser.add_argument("--transport", choices=("service", "cli"), default="service")
    parser.add_argument("--configured-model", action="store_true")
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    corpus = json.loads((PROJECT/"evaluation/data"/(args.suite+".json")).read_text(encoding="utf-8"))
    chosen = [q for q in corpus["questions"] if not args.case or q["case_id"] in args.case]
    if not chosen or (args.case and set(args.case) - {q["case_id"] for q in chosen}):
        parser.error("unknown case")
    report = run_service(corpus["records"], chosen, transport=args.transport, days=args.days,
                         model=ConfiguredModel.from_environment() if args.configured_model else None)
    report["corpus_version"] = corpus["version"]
    args.output.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    print(report["status"], len(report["rows"]), "observations;", len(report["failures"]), "failures")
    raise SystemExit(0 if report["status"]=="complete" else 1)
