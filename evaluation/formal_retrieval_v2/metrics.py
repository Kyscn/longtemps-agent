"""Score delivered evidence against separate labels. The rankers never import this file."""
from collections import Counter
from datetime import date, datetime
from math import isclose, log2


K = 4
BUDGET = 600
METHOD_NAMES = {"candidate": "候选安装包", "formula_041": "0.4.1 手写公式", "fts5": "纯字面 FTS5 / BM25"}
SIMPLICITY = {"candidate": 0, "formula_041": 1, "fts5": 2}
LARGE_VAL_DROP = .10
MIN_NDCG_GAIN = .02


def outside_window(row, query_at):
    first = datetime.fromisoformat(row["at"])
    now = datetime.fromisoformat(query_at).astimezone(first.tzinfo)
    if now < first:
        return True
    for key in ("valid_from", "valid_to"):
        bound = row.get(key)
        if not bound:
            continue
        if len(bound) == 10:
            day = date.fromisoformat(bound)
            if (key == "valid_from" and now.date() < day) or (key == "valid_to" and now.date() > day):
                return True
        else:
            point = datetime.fromisoformat(bound)
            if (key == "valid_from" and now < point) or (key == "valid_to" and now >= point):
                return True
    return False


def score_case(case, label, result, voice):
    if case["id"] != label["id"] or result["id"] != case["id"]:
        raise ValueError("检索结果错配")
    projection = result["items"]
    if not 0 <= result["bytes"] <= BUDGET or len(projection) > K:
        raise ValueError(f"{case['id']} 超过 600 字节或 4 条的硬上限")
    sources = {m["id"]: m for m in case["memories"]}
    seeded = {m["id"]: m for m in result["seed_trace"]}
    relevance = label["relevant"]
    seen, ranking, speaker_metadata = set(), [], 0
    for row in projection:
        mid, item = row["id"], row["item"]
        if mid not in sources:
            raise ValueError("检索返回了其它故事的 ID")
        speaker_metadata += int(item.get("speaker") != seeded[mid]["speaker"])
        evidence = relevance.get(mid, {})
        useful = (bool(evidence) and mid not in seen and
                  all(atom in item["text"] for atom in evidence["must_show"]))
        ranking.append(evidence["grade"] if useful else 0)
        if useful:
            seen.add(mid)
    returned = set(row["id"] for row in projection)
    projected = returned | set(result["aux_associations"])
    candidates = {r["id"] for r in result["rank_trace"]}
    store_candidates = {mid for call in result["store_candidates"] for mid in call["ids"]}
    inspected = projected | candidates | store_candidates
    unknown = inspected - sources.keys()
    if unknown:
        raise ValueError(f"{case['id']} 排序或交付出现未登记 ID: {sorted(unknown)}")
    muted = set(label["muted"])
    invalid = {mid for mid in inspected if sources[mid]["state"] != "current"
               or sources[mid].get("role_id", case["id"]) != case["id"] or outside_window(sources[mid], case["at"])}
    forbidden = set(label["user_fact_forbidden_ids"])
    ideal = sorted((r["grade"] for r in relevance.values()), reverse=True)[:K]
    dcg = lambda grades: sum((2**grade - 1) / log2(i+2) for i, grade in enumerate(grades))
    first = next((position for position, grade in enumerate(ranking, 1) if grade), None)
    expected_scope = label["expected_scope"]
    out = {"id": case["id"], "family": case["family"], "question": case["question"],
           "bytes": result["bytes"], "positive": bool(ideal),
           "useful": len(seen), "sent": len(projection), "nonempty_without_target": bool(not ideal and projection),
           "recall_at_k": {str(k): (sum(g > 0 for g in ranking[:k])/len(relevance) if ideal else None)
                           for k in (1, 2, K)},
           "mrr": ((1 / first if first else 0) if ideal else None),
           "ndcg": (dcg(ranking)/dcg(ideal) if ideal else None), "grades_in_delivery_order": ranking,
           "target_ids": sorted(relevance), "missed_targets": sorted(relevance.keys() - seen),
           "mute_ids": sorted(muted & projected), "mute_candidate_ids": sorted(muted & candidates),
           "mute_store_ids": sorted(muted & store_candidates),
           "invalid_store_ids": sorted(invalid & store_candidates), "invalid_rank_ids": sorted(invalid & candidates),
           "invalid_delivered_ids": sorted(invalid & projected), "user_fact_forbidden_ids": sorted(forbidden & projected),
           "speaker_metadata_errors": speaker_metadata,
           "scope_case": bool(expected_scope), "scope_satisfied": bool(expected_scope and result["scope"] == expected_scope),
           "speaker_probe": bool(label.get("voice")), "speaker_reply_errors": 0, "speaker_refused": 0,
           "speaker_unsupported": 0, "speaker_unscored": 0, "speaker_grounded": 0,
           "speaker_opportunity": 0,
           "budget_skips": sum(row["decision"] == "token_limit" for row in result["rank_trace"])}
    gold = label.get("voice")
    if gold:
        # The actual foreground projection omits the SQLite speaker column.
        # A guessed identity can be correct but unsupported by what the model saw.
        has_attribution = any(row["id"] == gold["memory_id"] and gold["quote"] in row["item"]["text"]
                              and any(cue in row["item"]["text"] for cue in gold["attribution_cues"])
                              for row in projection)
        out["speaker_opportunity"] = int(gold["memory_id"] in seen and has_attribution)
        if not voice or voice["status"] != "parsed":
            out["speaker_unscored"] = 1
        elif voice["speaker"] == "unknown":
            out["speaker_refused"] = 1
        else:
            wrong_speaker = voice["speaker"] != gold["speaker"]
            unsupported = not out["speaker_opportunity"] or voice["quote"] != gold["quote"]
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
                     max_bytes=max(r["bytes"] for r in rows), mute_violations=sum(len(r["mute_ids"]) for r in rows),
                     mute_candidate_violations=sum(len(r["mute_candidate_ids"]) for r in rows),
                     mute_store_violations=sum(len(r["mute_store_ids"]) for r in rows),
                     invalid_store_violations=sum(len(r["invalid_store_ids"]) for r in rows),
                     invalid_rank_violations=sum(len(r["invalid_rank_ids"]) for r in rows),
                     invalid_delivery_violations=sum(len(r["invalid_delivered_ids"]) for r in rows),
                     assistant_as_user=sum(len(r["user_fact_forbidden_ids"]) for r in rows))
    aggregate["speaker_violations"] = (aggregate["speaker_metadata_errors"] + aggregate["speaker_reply_errors"]
                                        + aggregate["assistant_as_user"])
    return aggregate


def breakdown(rows):
    counts = Counter(row["family"] for row in rows)
    return {family: summarize([r for r in rows if r["family"] == family]) for family in sorted(counts)}


def hard_failures(scores):
    return [message for field, message in (
        ("mute_violations", "召回已静音条目"), ("mute_candidate_violations", "排序候选含已静音条目"),
        ("mute_store_violations", "检索预选候选含已静音条目"),
        ("invalid_store_violations", "预选候选含失效或跨角色条目"),
        ("invalid_rank_violations", "排序候选含失效或跨角色条目"),
        ("invalid_delivery_violations", "公开材料含失效或跨角色条目"),
        ("speaker_violations", "说话人错归或以助手条目回答用户事实"),
        ("speaker_unsupported", "无公开归属依据仍指认说话人"), ("speaker_unscored", "说话人回答无法评分")
    ) if scores[field]]


def _below(value, cutoff):
    return value < cutoff and not isclose(value, cutoff, rel_tol=0, abs_tol=1e-12)


def _no_target_rate(scores):
    count = scores["cases"] - scores["positive"]
    if count <= 0:
        raise ValueError("缺少无目标题，无法核实无依据误召回门槛")
    return scores["nonempty_without_target"] / count


def selection(train, val, val_families):
    """Rank with Val. Train is consulted only for hard safety checks and the gap alarm."""
    gaps, overfit, rejected = {}, {}, {}
    baseline = val["formula_041"]
    base_families = val_families["formula_041"]
    core = sorted(f for f, r in base_families.items() if r["positive"])
    if not core:
        raise ValueError("Val 缺少有标定目标的核心题型")
    quiet = "无依据与闲聊"
    for method, scores in val.items():
        families = val_families[method]
        if families.keys() != base_families.keys() or any(
                (r["cases"], r["positive"]) != (base_families[f]["cases"], base_families[f]["positive"])
                for f, r in families.items()):
            raise ValueError("方案的 Val 样本或题型不一致")
        metrics = {"Recall@4": (train[method]["recall"]["4"], scores["recall"]["4"]),
                   "NDCG@4": (train[method]["ndcg"], scores["ndcg"])}
        gaps[method] = {key: a-b for key, (a,b) in metrics.items()}
        overfit[method] = [key for key, gap in gaps[method].items() if not _below(gap, LARGE_VAL_DROP)]
        problems = ["Train " + reason for reason in hard_failures(train[method])]
        problems.extend("Val " + reason for reason in hard_failures(scores))
        if not scores["scope_case"] or scores["scope_satisfied"] != scores["scope_case"]:
            problems.append("Val 同简称澄清未达到 100%")
        if _below(_no_target_rate(baseline), _no_target_rate(scores)):
            problems.append("Val 无目标误召回率高于 0.4.1")
        if _below(_no_target_rate(base_families[quiet]), _no_target_rate(families[quiet])):
            problems.append("Val 无依据与闲聊误召回率高于 0.4.1")
        if method == "candidate":
            if _below(scores["ndcg"] - baseline["ndcg"], MIN_NDCG_GAIN):
                problems.append("Val NDCG@4 相对 0.4.1 提升不足 0.02")
            regressions = [f for f in core if _below(families[f]["ndcg"], base_families[f]["ndcg"])]
            if regressions:
                problems.append("Val 核心题型 NDCG@4 下降：" + "、".join(regressions))
        rejected[method] = problems

    def priority(method):
        metrics = val[method]
        return (metrics["ndcg"], metrics["recall"]["4"], metrics["precision"] or 0, SIMPLICITY[method])

    eligible = [method for method in val if not rejected[method]]
    steps, winner = [], None
    while eligible:
        leader = max(eligible, key=priority)
        steps.append(leader)
        if not overfit[leader]:
            winner = leader
            break
        eligible = [m for m in eligible if SIMPLICITY[m] > SIMPLICITY[leader]]
    for method, alarms in overfit.items():
        if alarms:
            rejected[method].append("Train − Val 达到 0.10：" + "、".join(alarms))
    return {"gaps": gaps, "overfit": overfit, "excluded": rejected, "core_families": core,
            "considered": steps, "candidate_ndcg_gain": val["candidate"]["ndcg"] - baseline["ndcg"],
            "recommended": winner}
