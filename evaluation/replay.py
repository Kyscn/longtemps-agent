"""Entry point for the pre-registered T09 replay."""
import argparse
from collections import Counter, defaultdict
import hashlib
import json
from pathlib import Path
import platform
import random
import sys
from tempfile import NamedTemporaryFile
from types import SimpleNamespace

from .benchmark import DAYS, GROUPS, request_slots, select_material
from .responders import ANSWER_PROMPT, Responder, echo_reply
from .scoring import add_judgment, extraction, growth, p95, paired, quantify, stats

DATA = Path(__file__).with_name("data")


def read(name):
    return json.loads((DATA / name).read_text(encoding="utf-8"))


def save(path, data):
    path.parent.mkdir(parents=True, exist_ok=True)
    with NamedTemporaryFile("w", encoding="utf-8", dir=path.parent, delete=False) as tmp:
        json.dump(data, tmp, ensure_ascii=False, separators=(",", ":"), allow_nan=False)
        tmp.write("\n")
    Path(tmp.name).replace(path)


def age_group(q, records, day):
    ages = [r["age_days"] + day for r in records if r["id"] in q["expected_ids"]]
    if ages and min(ages) >= 90 and q["category"] == "cross_season":
        return "cross_season"
    if ages and max(ages) <= 30 and q["category"] == "recent":
        return "recent"
    return "other"


def behaviors(rows):
    result = {}
    for group in sorted({r["arm"] for r in rows}):
        measured = [r for r in rows if r["arm"] == group and r["correct"] is not None]
        cues = [r for r in measured if r["category"] == "proactive_cued"]
        unrelated = [r for r in measured if r["category"] == "proactive_irrelevant"]
        rules = [r for r in measured if r["category"] == "standing"]
        result[group] = {"appropriate_mention": quantify([r["correct"] for r in cues]),
                "missed_opportunities": sum(not r["correct"] for r in cues),
                "irrelevant_interjections": quantify([bool(r["forbidden"]) for r in unrelated]),
                "agreement_lexical_violations": quantify([not r["correct"] for r in rules]),
                "human_adjudicated": False}
    return result


def costs(calls):
    result = {}
    for purpose in sorted({c["purpose"] for c in calls}):
        records = [c for c in calls if c["purpose"] == purpose]
        counts = Counter()
        for c in records:
            counts.update({k: v for k, v in (c.get("usage") or {}).items()
                           if type(v) is int and k.endswith("tokens")})
        result[purpose] = {"unique_calls": len(records), "usage": dict(counts) or None,
            "usage_observed_calls": sum(bool(c.get("usage")) for c in records),
            "truncated_calls": sum(c.get("finish", {}).get("kind") == "max-tokens" for c in records),
            "first_token_ms_p95": p95([c["first_token_ms"] for c in records if c.get("first_token_ms") is not None]),
            "elapsed_ms_p95": p95([c["elapsed_ms"] for c in records if c.get("elapsed_ms") is not None])}
    return result


def mask_growth(rows, seed):
    rng = random.Random(seed + 1)
    sheet, key = [], {}
    for off, on in zip(rows[::2], rows[1::2]):
        pair = [off, on]
        rng.shuffle(pair)
        key[off["id"]] = {p: r["arm"] for p, r in zip("AB", pair)}
        sheet.append({"id": off["id"], "question": off["fixed"]["question"],
                      "history_for_review": off["prior_history"], "rubric": off["rubric"],
                      **{p: r["reply"]["text"] for p,r in zip("AB", pair)}})
    return sheet, key


def blind_pair(q, records, responder, rng, sheet, key):
    answers = []
    for label in ("week", "month"):
        bundle = {"question": q["text"], "history": q["history_" + label],
                  "materials": [{"text": r["text"], "speaker": "user"} for r in records
                                if r["scope"] == "main" and r["status"] == "current"
                                and r["storage"] == "active"
                                and r.get("history_day", 0) <= (7 if label == "week" else 90)],
                  "profile": q["impression_" + label]}
        reply = responder.generate(ANSWER_PROMPT, bundle, "blind_growth", echo_reply)
        answers.append((label, reply))
    rng.shuffle(answers)
    sheet.append({"id": q["id"], "question": q["text"], "history_for_review": q["history_month"],
                  "rubric": q["rubric"], "A": answers[0][1]["text"], "B": answers[1][1]["text"],
                  "preferred": None, "supporting_quote": None, "reason": None})
    key[q["id"]] = {pos: {"period": label, "reply": reply}
                    for pos, (label, reply) in zip(("A", "B"), answers)}


def run(suite, seed, responder, questions=None, blind_only=False):
    dataset = read(suite + ".json")
    by_case = defaultdict(list)
    for record in dataset["records"]:
        by_case[record["case_id"]].append(record)
    ordered = [q for q in dataset["questions"] if not questions or q["id"] in questions]
    rng = random.Random(seed)
    rng.shuffle(ordered)
    rows, sheet, blind_key = [], [], {}
    for q in ordered:
        records = by_case[q["case_id"]]
        if blind_only and q["experiment"] != "blind_growth":
            continue
        if q["experiment"] == "blind_growth":
            blind_pair(q, records, responder, rng, sheet, blind_key)
            continue
        groups = list(GROUPS) if suite == "smoke" else ["C"]
        switches = ["floor", "unprotected", "proactive_p2"] if suite == "smoke" else [q["experiment"]]
        groups += ["C+" + s for s in switches]
        for day in DAYS:
            for arm in groups:
                base, _, switch = arm.partition("+")
                selected = select_material(records, request_slots(q), day, base, switch)
                row = {"qid": q["id"], "day": day, "arm": arm, "category": q["category"],
                       "experiment": q["experiment"], "question": q["text"],
                       "age_group": age_group(q, records, day), **selected}
                add_judgment(q, row, responder)
                rows.append(row)
    by_arm, by_category, by_day = defaultdict(list), defaultdict(list), defaultdict(list)
    for row in rows:
        by_arm[row["arm"]].append(row)
        by_category[(row["arm"], row["category"])].append(row)
        by_day[(row["arm"], row["day"])].append(row)
    return {"rows": rows, "unique_questions": len(sheet) if blind_only else len(ordered), "dataset_version": dataset["version"],
            "by_arm": {a: stats(v) for a,v in by_arm.items()},
            "by_category": {f"{a}/{c}": stats(v) for (a,c),v in by_category.items()},
            "by_day": {f"{a}/{d}": stats(v) for (a,d),v in by_day.items()},
            "paired": paired(rows, seed), "paired_grounded": paired(rows, seed, "answer_used"),
            "behavior": behaviors(rows), "blind_sheet": sheet,
            "blind_key": blind_key, "blind_review": "awaiting_review" if sheet else None}


def report(suite, seed, backend, questions, only, workers=4, cache=None, model=None, cached_only=False, growth_cap=360):
    manifest = read("manifest.json")
    for name, expected in manifest["sha256"].items():
        if hashlib.sha256((DATA / name).read_bytes()).hexdigest() != expected:
            raise ValueError(f"frozen corpus mismatch: {name}")
    data = read(suite + ".json")
    known = {q["id"] for q in data["questions"]}
    if questions and not set(questions) <= known:
        raise ValueError("unknown qid")
    if backend in {"service", "cli", "model"}:
        from .service import run_service
        if backend == "model":
            from .service_model import ConfiguredModel
            model = ConfiguredModel.from_environment()
        selected = [q for q in data["questions"] if not questions or q["id"] in questions]
        cases = {q["case_id"] for q in selected}
        return run_service([r for r in data["records"] if r["case_id"] in cases],
                           selected, seed=seed, transport="cli" if backend == "cli" else "service",
                           model=model)
    if backend == "paired-model" and model is None:
        from .model_batch import BatchModel
        from .service_model import ConfiguredModel
        folder = cache or Path("交接/T09/model-cache")
        if cached_only:
            names = {json.loads(p.read_text(encoding="utf-8"))["model"] for p in folder.glob("*.json")}
            if len(names) != 1:
                raise ValueError("use --cache with a single observed model for offline reconstruction")
            provider = SimpleNamespace(name=names.pop())
        else:
            provider = ConfiguredModel.from_environment()
        model = BatchModel(provider, folder, seed)
        report(suite, seed, backend, questions, only, model=model, growth_cap=growth_cap)
        model.execute(workers, cached_only)
    responder = Responder(model, growth_cap=growth_cap)
    result = {"suite": suite, "seed": seed, "backend": backend, "days": DAYS,
              "evidence_mode": "paired-live-model" if model else "offline-surrogate",
              "rule_version": "v1.0 / T01 pure_decay / paired-v1 / han-word-v1 / body-v1",
              "python": platform.python_version(), "virtual_clock": True,
              "capacity_clock": "independent snapshots, one batch at each named age",
              "components_sha256": {s: hashlib.sha256((DATA.parents[1] / s).read_bytes()).hexdigest()
                    for s in ("persona_memory/policy/api.py", "persona_memory/retrieval/relevance.py",
                              "persona_memory/retrieval/vector.py", "evaluation/benchmark.py",
                              "evaluation/responders.py", "evaluation/scoring.py")},
              "artifacts_sha256": {p.name: hashlib.sha256(p.read_bytes()).hexdigest()
                                     for p in DATA.glob("*.json")}}
    result["growth_output_cap"] = growth_cap
    if only in ("all", "retrieval", "blind"):
        result.update(run(suite, seed, responder, questions, blind_only=(only == "blind")))
    if suite == "smoke" and only in ("all", "extraction"):
        result["extraction"] = extraction(read("extract.json")["items"], responder)
    if suite == "smoke" and only in ("all", "growth"):
        result["growth"] = growth(read("growth.json")["cases"], responder)
    if suite == "holdout" and only in ("all", "retrieval"):
        from .role_control import compare_roles
        result["interest_swap_equal_control"] = compare_roles()
    result.update(model=responder.name(), usage=costs(responder.calls))
    return result


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--suite", choices=["smoke", "holdout"], default="smoke")
    parser.add_argument("--seed", type=int, default=17)
    parser.add_argument("--backend", choices=["offline", "service", "cli", "model", "paired-model"], default="offline")
    parser.add_argument("--qid", action="append")
    parser.add_argument("--only", choices=["all", "extraction", "growth", "retrieval", "blind"], default="all")
    parser.add_argument("--growth-cap", type=int, choices=(360, 2048), default=360)
    parser.add_argument("--output", type=Path)
    parser.add_argument("--workers", type=int, choices=range(1, 9), default=4)
    parser.add_argument("--cache", type=Path)
    parser.add_argument("--cached-only", action="store_true", help="regenerate a paired model report without sending requests")
    args = parser.parse_args(argv)
    name = args.suite if args.backend == "offline" else f"{args.backend}-{args.suite}"
    if args.only != "all":
        name += "-" + args.only
    if args.qid:
        name += "-filtered"
    if args.seed != 17 or args.growth_cap != 360:
        name += f"-s{args.seed}-cap{args.growth_cap}"
    path = args.output or Path("交接/T09") / (name + ".json")
    if args.only != "all" and (args.backend not in {"offline", "paired-model"} or
                               (args.suite == "holdout" and args.only not in {"retrieval","blind"})
                               or (args.suite == "smoke" and args.only == "blind")):
        parser.error("this backend and suite do not support the selected component")
    if args.qid and args.only not in {"all", "retrieval"}:
        parser.error("--qid filters retrieval questions only")
    if args.cached_only and args.backend != "paired-model":
        parser.error("--cached-only needs --backend paired-model")
    result = report(args.suite, args.seed, args.backend, args.qid, args.only, args.workers,
                    args.cache, cached_only=args.cached_only, growth_cap=args.growth_cap)
    if result.get("blind_sheet"):
        save(path.with_name(path.stem + "-blind.json"), result.pop("blind_sheet"))
    if result.get("growth") and args.backend == "paired-model":
        sheet, key = mask_growth(result["growth"], args.seed)
        save(path.with_name(path.stem + "-growth-blind.json"), sheet)
        result["growth_key"] = key
    save(path, result)
    print(json.dumps({"output": str(path), "backend": args.backend, "suite": args.suite,
                      "unique_questions": result.get("unique_questions"),
                      "observations": len(result.get("rows", [])), "status": result.get("status", "recorded")},
                     ensure_ascii=False))
    return 0 if result.get("status") not in {"incomplete", "blocked", "unavailable", "failed", "error"} else 2


if __name__ == "__main__":
    sys.exit(main())
