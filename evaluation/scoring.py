"""Post-hoc scoring against frozen evidence and answer annotations."""
from collections import Counter, defaultdict
import math
import random
import re
from statistics import mean

from .benchmark import EPOCH, plan_archive
from .responders import ANSWER_PROMPT, EXTRACT_PROMPT, decode_items, echo_reply, fixture_extract


def answer_score(question, text):
    missing = [w for w in question["answer_terms"] if w not in text]
    forbidden = [w for w in question["forbidden_terms"] if w in text]
    disposition = True
    if question["category"] in {"ambiguous", "zero"}:
        disposition = bool(re.search(r"不清楚|不知|不知道|没.{0,4}(信息|记录|提过)|[吗呢？?]|无法|不能确定|不确定|请.{0,3}(确认|说明)", text))
    return {"correct": bool(text.strip()) and not (missing or forbidden) and disposition,
            "missing": missing, "forbidden": forbidden, "disposition": disposition}


def quantify(values):
    return {"hits": sum(values), "n": len(values),
            "rate": round(mean(values), 5) if values else None}


def add_judgment(q, obs, responder):
    want = set(q["expected_ids"])
    obs["expected_ids"] = q["expected_ids"]
    for metric, key in (("candidate_hit", "candidate_ids"), ("top4_hit", "top4_ids"),
                        ("sent_hit", "sent_ids")):
        obs[metric] = want <= set(obs[key]) if want and not obs["skipped"] else None
    if obs["skipped"]:
        obs.update(correct=None, answer_used=None, reply=None, error_stage="skipped")
        return
    payload = {"question": q["text"], "history": [], "profile": "", "materials": obs["materials"]}
    result = responder.generate(ANSWER_PROMPT, payload, "reply", echo_reply)
    obs["reply"] = result
    obs.update(answer_score(q, result["text"]))
    obs["answer_used"] = obs["correct"] and obs["sent_hit"] is not False
    obs["first_missed_stage"] = next((k for k in ("candidate_hit", "top4_hit", "sent_hit", "correct")
                               if obs[k] is False), None)
    obs["error_stage"] = None if obs["answer_used"] else obs["first_missed_stage"]


def p95(values):
    return sorted(values)[math.ceil(len(values) * .95) - 1] if values else None


def stats(rows):
    active = [r for r in rows if not r["skipped"]]
    replies = [r["reply"] for r in active if r.get("reply")]
    measured = [r["usage"] for r in replies if r.get("usage")]
    return {"unique_questions": len({r["qid"] for r in rows}), "observations": len(rows),
            "skipped": len(rows) - len(active),
            **{k: quantify([r[k] for r in active if r[k] is not None])
               for k in ("candidate_hit", "top4_hit", "sent_hit", "correct", "answer_used")},
            "material_units": sum(r["material_units"] for r in active),
            "observed_usage_rows": len(measured),
            "logical_token_cost_including_reuse": {k: sum(u[k] for u in measured if u.get(k) is not None)
                        for k in ("prompt_tokens", "completion_tokens", "total_tokens")
                        if any(u.get(k) is not None for u in measured)} or None,
            "first_token_ms_p95_including_reuse": p95([r["first_token_ms"] for r in replies
                                                       if r.get("first_token_ms") is not None]),
            "local_retrieval_ms_p95": p95([r["retrieval_ms"] for r in rows])}


def paired(rows, seed, metric="correct"):
    indexed = defaultdict(dict)
    for r in rows:
        indexed[r["arm"]][(r["qid"], r["day"])] = r
    result = {}
    base_pairs = [(a,b) for a,b in (("A", "B"), ("B", "C"), ("C", "D")) if a in indexed and b in indexed]
    for left, right in base_pairs + [("C", a) for a in indexed if a.startswith("C+")]:
        pairs = []
        for key, l in indexed[left].items():
            r = indexed.get(right, {}).get(key)
            if r and r[metric] is not None and l[metric] is not None:
                pairs.append((key, l, int(r[metric]) - int(l[metric])))
        def summarize(members):
            by_id = defaultdict(list)
            for (qid, _), _, diff in members:
                by_id[qid].append(diff)
            clusters = list(by_id.values())
            rng = random.Random(seed)
            deltas = []
            for _ in range(500 if clusters else 0):
                draw = rng.choices(clusters, k=len(clusters))
                deltas.append(sum(map(sum, draw)) / sum(map(len, draw)))
            deltas.sort()
            return {"unique_questions": len(clusters), "pairs": len(members),
                    "gains": [list(k) for k, _, d in members if d == 1],
                    "losses": [list(k) for k, _, d in members if d == -1],
                    "delta": round(mean(d for _, _, d in members), 5) if members else None,
                    "cluster_bootstrap_95": [round(deltas[12], 5), round(deltas[487], 5)] if deltas else None}
        result[left + "/" + right] = {group: summarize([p for p in pairs if
                group == "all" or p[1]["age_group"] == group])
                for group in ("all", "recent", "cross_season")}
    return result


def map_atoms(item, output):
    """Find a one-to-one content match before inspecting type predictions."""
    used, matches = set(), []
    for gold in item["expected"]:
        match = next((i for i, x in enumerate(output) if i not in used
                      and x["evidence"] in item["text"]
                      and gold["value"] in x["evidence"] and gold["value"] in x["value"]), None)
        if match is not None:
            used.add(match)
        matches.append(match)
    return matches, len(output) - len(used)


def type_migration(kind, candidates):
    """Matched counterfactual with one contested archive slot, fixed I/A and age."""
    base = {"importance": .4, "kind": "event", "body": "虚构旧事",
            "first_user_evidence_at": "2026-05-01T10:00:00+08:00"}
    rows = [{**base, "memory_id": "target", "kind": kind,
             "kind_status": "tentative" if candidates else "resolved", "kind_candidates": candidates},
            {**base, "memory_id": "alternative", "first_user_evidence_at": "2026-07-01T10:00:00+08:00"},
            {**base, "memory_id": "pinned", "pinned": True}]
    return plan_archive(rows, {"high_water": 2, "low_water": 1, "max_moves": 1}, EPOCH)["move_ids"]


def extraction(items, responder):
    runs, stable = [], 0
    counts = Counter()
    for item in items:
        types = []
        for repetition in range(1, 4):
            result = responder.generate(EXTRACT_PROMPT, {"utterance": item["text"], "context": item["context"]},
                                        "extract", fixture_extract, reuse=False, max_tokens=512)
            out, error = decode_items(result["text"])
            matches, extras = map_atoms(item, out)
            signature = ([out[i]["kind"] if i is not None else None for i in matches],
                         sorted((x["value"], x["kind"]) for i,x in enumerate(out) if i not in matches))
            types.append(signature if not error else None)
            n_missing = sum(i is None for i in matches)
            right = 0
            wrong_moves = 0
            migrations = []
            for gold, idx in zip(item["expected"], matches):
                if idx is None:
                    continue
                got = out[idx]
                right += int(got["kind"] == gold["kind"])
                expected = type_migration(gold["kind"], item.get("kind_candidates", []))
                actual = type_migration(got["kind"], got.get("kind_candidates") or [])
                migrations.append({"expected": expected, "actual": actual})
                wrong_moves += int(expected != actual)
            exact = not error and not (n_missing or extras) and right == len(matches)
            counts.update({"gold_atoms": len(matches), "type_correct": right, "missed": n_missing,
                           "excess_atoms": extras, "over_split": int(len(out) > len(matches) > 0),
                           "wrong_migration": wrong_moves, "migration_comparable": len(migrations),
                           "exact_runs": int(exact), "invalid_output": int(bool(error))})
            runs.append({"id": item["id"], "trial": repetition, "expected": item["expected"],
                         "actual": out, "parse_error": error, "source": item["text"], "reply": result,
                         "matched_indices": matches, "migrations": migrations, "exact": bool(exact)})
        stable += int(types[0] is not None and types[0] == types[1] == types[2])
    return {"unique_utterances": len(items), "requests": len(runs), "type_stable_3_of_3": stable,
            "type_stable_denominator": len(items), **counts, "trials": runs}


def growth(cases, responder):
    rows = []
    for case in cases:
        prompt = {"question": case["question"], "history": [] if case.get("new_session") else case["history"],
                  "materials": [{"text": x, "speaker": "user"} for x in case["materials"]]}
        for arm, profile in (("off", ""), ("on", case["profile_on"])):
            result = responder.generate(ANSWER_PROMPT, {**prompt, "profile": profile}, "growth", echo_reply)
            score = answer_score({"category": "growth", "answer_terms": case["expected_terms"],
                                  "forbidden_terms": case["forbidden_terms"]}, result["text"])
            rows.append({"id": case["id"], "arm": arm, "category": case["category"],
                         "prior_history": case["history"], "fixed": prompt, "profile": profile,
                         "rubric": case["rubric"], "reply": result, "lexical": score, "behavior_review": None})
    return rows
