"""Score serialized public material from the normal T00 service using the frozen T09 rubric."""
import argparse
from concurrent.futures import ThreadPoolExecutor
from hashlib import sha256
import json
from pathlib import Path

from .scoring import answer_score, quantify
from .service import PROJECT, front_messages, observe
from .service_model import ConfiguredModel, ModelUnavailable
from .replay import age_group


def review(report, corpus, model=None, recorded=None):
    questions = {q["id"]:q for q in corpus["questions"]}
    requests, rows = {}, []
    for state in report["rows"]:
        q = questions[state["id"]]
        judgment = observe(q, state, report["source_maps"].get(state["case_id"]))
        public = front_messages(q["text"], state["profile_text"], state["public_items"])
        signature = sha256(json.dumps(public, ensure_ascii=False).encode()).hexdigest()
        rows.append({"id":q["id"], "day":state["day"], "category":q["category"],
                     "age_group":age_group(q, corpus["records"], state["day"]) if state["day"] is not None else None,
                     "request_sha256":signature, "first_occurrence":signature not in requests, **judgment})
        requests[signature] = public
    replies = recorded["distinct_calls"] if recorded else {}
    if recorded and set(replies) != set(requests):
        raise ValueError("recorded public requests do not match this replay")
    if model:
        def submit(entry):
            key, public = entry
            try:
                return key, model.generate(public, purpose="foreground", max_tokens=360)
            except ModelUnavailable as exc:
                return key, {"error":str(exc)}
        with ThreadPoolExecutor(max_workers=3) as pool:
            replies.update(pool.map(submit, requests.items()))
    for r in rows:
        reply = replies.get(r["request_sha256"], {})
        r["sent_hit"] = r["public_selection_has_expected"] if "text" in reply else None
        r["model_received_evidence_ids"] = r["selected_evidence_ids"] if "text" in reply else None
        r["answer_correct"] = r["answer_used"] = None
        if "text" in reply:
            judgment = answer_score(questions[r["id"]], reply["text"])
            r.update(answer_correct=judgment["correct"], missing=judgment["missing"], forbidden=judgment["forbidden"])
            r["answer_used"] = judgment["correct"] and r["sent_hit"] is not False
    def summarize(items):
        return {key:quantify([r[key] for r in items if r[key] is not None]) for key in
                ("candidate_has_expected","top4_has_expected","public_selection_has_expected","sent_hit",
                 "answer_correct","answer_used")}
    return {"backend":report["backend"], "extract":report["extract"],
            "model":model.name if model else (recorded or {}).get("model"),
            "days":report["days"], "expected_questions":report["expected_questions"],
            "observations":len(rows), "unique_public_requests":len(requests), "summary":summarize(rows),
            "direct_only":summarize([r for r in rows if r["first_occurrence"]]),
            "by_age_group":{g:summarize([r for r in rows if r["age_group"] == g])
                            for g in ("recent", "cross_season", "other")},
            "by_category":{c:summarize([r for r in rows if r["category"] == c]) for c in sorted(
                {r["category"] for r in rows})}, "distinct_calls":replies, "rows":rows}


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--input", type=Path, required=True)
    p.add_argument("--output", type=Path, required=True)
    group = p.add_mutually_exclusive_group()
    group.add_argument("--configured-model", action="store_true")
    group.add_argument("--responses", type=Path, help="rescore preserved provider replies without a network call")
    p.add_argument("--suite", choices=("smoke", "holdout"), default="smoke")
    a = p.parse_args()
    data = json.loads((PROJECT/"evaluation/data"/(a.suite+".json")).read_text(encoding="utf-8"))
    report = json.loads(a.input.read_text(encoding="utf-8"))
    result = review(report, data, ConfiguredModel.from_environment() if a.configured_model else None,
                    json.loads(a.responses.read_text(encoding="utf-8")) if a.responses else None)
    a.output.write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8")
    print(result["summary"], "errors:", sum("error" in v for v in result["distinct_calls"].values()))
    raise SystemExit(1 if any("error" in v for v in result["distinct_calls"].values()) else 0)
