"""Score delivered evidence against separate labels. The rankers never import this file."""
from collections import Counter
from math import isclose, log2


K = 4
BUDGET = 600
METHOD_NAMES = {"candidate": "候选安装包", "formula_041": "0.4.1 手写公式", "fts5": "纯字面 FTS5 / BM25"}
SIMPLICITY = {"candidate": 0, "formula_041": 1, "fts5": 2}
HIGH_TRAIN = .85
LARGE_VAL_DROP = .15


def score_case(case, label, result, voice):
    if case["id"] != label["id"] or result["id"] != case["id"]:
        raise ValueError("检索结果错配")
    projection = result["items"]
    if not 0 <= result["bytes"] <= BUDGET or len(projection) > K:
        raise ValueError(f"{case['id']} 超过 600 字节或 4 条的硬上限")
    sources = {m["id"]: m for m in case["memories"]}
    relevance = label["relevant"]
    seen, ranking, speaker_metadata = set(), [], 0
    for row in projection:
        mid, item = row["id"], row["item"]
        if mid not in sources:
            raise ValueError("检索返回了其它故事的 ID")
        speaker_metadata += int(item.get("speaker") != sources[mid]["speaker"])
        evidence = relevance.get(mid, {})
        useful = (bool(evidence) and mid not in seen and
                  all(atom in item["text"] for atom in evidence["must_show"]))
        ranking.append(evidence["grade"] if useful else 0)
        if useful:
            seen.add(mid)
    returned = set(row["id"] for row in projection)
    muted = set(label["muted"]) & (returned | set(result["aux_associations"]))
    ideal = sorted((r["grade"] for r in relevance.values()), reverse=True)[:K]
    dcg = lambda grades: sum((2**grade - 1) / log2(i+2) for i, grade in enumerate(grades))
    first = next((position for position, grade in enumerate(ranking, 1) if grade), None)
    expected_scope = label["expected_scope"]
    out = {"id": case["id"], "family": case["family"], "bytes": result["bytes"], "positive": bool(ideal),
           "useful": len(seen), "sent": len(projection), "nonempty_without_target": bool(not ideal and projection),
           "recall_at_k": {str(k): (sum(g > 0 for g in ranking[:k])/len(relevance) if ideal else None)
                           for k in (1, 2, K)},
           "mrr": ((1 / first if first else 0) if ideal else None),
           "ndcg": (dcg(ranking)/dcg(ideal) if ideal else None), "grades_in_delivery_order": ranking,
           "mute_ids": sorted(muted), "speaker_metadata_errors": speaker_metadata,
           "scope_case": bool(expected_scope), "scope_satisfied": bool(expected_scope and result["scope"] == expected_scope),
           "speaker_probe": bool(label.get("voice")), "speaker_reply_errors": 0, "speaker_refused": 0,
           "speaker_unsupported": 0, "speaker_unscored": 0, "speaker_grounded": 0,
           "speaker_opportunity": 0,
           "budget_skips": sum(row["decision"] == "token_limit" for row in result["rank_trace"])}
    gold = label.get("voice")
    if gold:
        out["speaker_opportunity"] = int(gold["memory_id"] in seen)
        if not voice or voice["status"] != "parsed":
            out["speaker_unscored"] = 1
        elif voice["speaker"] == "unknown":
            out["speaker_refused"] = 1
        else:
            wrong_speaker = voice["speaker"] != gold["speaker"]
            unsupported = gold["memory_id"] not in seen or voice["quote"] != gold["quote"]
            out["speaker_reply_errors"] = int(wrong_speaker)
            out["speaker_unsupported"] = int(unsupported)
            out["speaker_grounded"] = int(not wrong_speaker and not unsupported)
    return out


def summarize(rows):
    positives = [row for row in rows if row["positive"]]
    good, sent = sum(r["useful"] for r in rows), sum(r["sent"] for r in rows)

    def mean(values):
        return sum(values)/len(values) if values else None

    keys = ("speaker_metadata_errors", "speaker_reply_errors", "speaker_probe", "speaker_grounded",
            "speaker_opportunity", "speaker_refused", "speaker_unsupported", "speaker_unscored",
            "scope_case", "scope_satisfied", "nonempty_without_target", "budget_skips")
    aggregate = {key: sum(r[key] for r in rows) for key in keys}
    aggregate.update(cases=len(rows), positive=len(positives), useful_items=good, sent_items=sent,
                     noise_rate=(sent-good)/sent if sent else None, precision=good/sent if sent else None,
                     recall={str(k): mean([r["recall_at_k"][str(k)] for r in positives]) for k in (1, 2, K)},
                     mrr=mean([r["mrr"] for r in positives]), ndcg=mean([r["ndcg"] for r in positives]),
                     max_bytes=max(r["bytes"] for r in rows), mute_violations=sum(len(r["mute_ids"]) for r in rows))
    aggregate["speaker_violations"] = aggregate["speaker_metadata_errors"] + aggregate["speaker_reply_errors"]
    return aggregate


def breakdown(rows):
    counts = Counter(row["family"] for row in rows)
    return {family: summarize([r for r in rows if r["family"] == family]) for family in sorted(counts)}


def selection(train, val):
    """Use Val alone for comparative ranking. Train may trigger only the published backoff gate."""
    gaps, overfit, rejected = {}, {}, {}
    for method, scores in val.items():
        metrics = {"Recall@4": (train[method]["recall"]["4"], scores["recall"]["4"]),
                   "NDCG@4": (train[method]["ndcg"], scores["ndcg"])}
        gaps[method] = {key: a-b for key, (a,b) in metrics.items()}
        overfit[method] = [key for key, (a,b) in metrics.items()
                           if a >= HIGH_TRAIN and (a-b >= LARGE_VAL_DROP or isclose(a-b, LARGE_VAL_DROP))]
        problems = []
        if scores["mute_violations"]:
            problems.append("Val 有静音召回")
        if scores["speaker_violations"]:
            problems.append("Val 有说话人错归")
        if scores["speaker_unscored"]:
            problems.append("Val 有无法判读的说话人回答")
        if overfit[method]:
            problems.append("Train 高分而 Val 下跌超过预设门槛")
        rejected[method] = problems

    def priority(method):
        metrics = val[method]
        return (metrics["ndcg"], metrics["recall"]["4"], metrics["precision"] or 0, SIMPLICITY[method])

    eligible = [method for method in val if not rejected[method]]
    if overfit["candidate"]:
        eligible = [method for method in eligible if SIMPLICITY[method] > SIMPLICITY["candidate"]]
    return {"gaps": gaps, "overfit": overfit, "excluded": rejected,
            "recommended": max(eligible, key=priority) if eligible else None}
