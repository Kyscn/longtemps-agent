"""Aggregate committed sessions, matched question pairs, and provider usage."""
from collections import Counter, defaultdict
from contextlib import closing
from math import comb
import sqlite3
import json

from benchmark_io import PROBE, QWEN, price_units, read, save
from benchmark_host import archive_clock, grounding


def report(home, rows, arms, subset):
    scores = defaultdict(dict)
    types = defaultdict(lambda: defaultdict(list))
    totals = defaultdict(Counter)
    funnel = defaultdict(Counter)
    reasons, exact, validations, downgrades = Counter(), Counter(), Counter(), Counter()
    jobs, counts = set(), Counter()
    samples, receipts, questions = [], [], {}
    dual_scores, rejected_rows = {}, []
    failure_codes, sentence_cases = Counter(), Counter()
    for row in rows:
        q = row["question_id"]
        group = "abstention" if q.endswith("_abs") else row["question_type"]
        clock = archive_clock(row)
        questions[q] = {"stratum":group,"arms":{},"clock":clock}
        dual_scores[q] = {}
        for arm in arms:
            folder = home/q/arm
            if arm == "extract1" and (folder/"memory.sqlite3").exists():
                with closing(sqlite3.connect((folder/"memory.sqlite3").as_uri()+"?mode=ro",uri=True)) as db:
                    batches = {idx:json.loads(data) for idx,data in db.execute("SELECT idx,entries FROM benchmark_sessions")}
                if (folder/"last-session.json").exists():
                    partial = read(folder/"last-session.json")
                    batches.setdefault(partial["index"],partial["entries"])
                for entries in batches.values():
                    for e in entries:
                        if e["event"] == "prepare":
                            jobs.add((q,e["job_id"]))
                        if e["event"] == "model":
                            counts["bare_chat"] += int(e["bare_chat"])
                        if e["event"] == "validation":
                            failure_codes[e["code"]] += 1
                            validations[e["code"]+" / "+e["diagnostic"]] += 1
                        if e["event"] != "complete":
                            continue
                        counts.update({k:e[k] for k in ("proposals","accepted")})
                        downgrades.update(d.get("reason","unknown") for d in e.get("downgrades",[]))
                        for rej in e["rejected"]:
                            counts["rejected"] += 1
                            reasons[rej["reason"]] += 1
                            exact[rej["detail"]+" / "+rej["exact"]] += 1
                            failed_spans = [w for w in rej["witnesses"] if not w["quote"] or not w["user_turn"] or
                                            not grounding.direct_statement(w["user_turn"],w["quote"])]
                            period = (rej["reason"] in ("direct_statement","non_assertion") and bool(failed_spans)
                                      and all(w["period_split_pass"] for w in failed_spans))
                            counts["period_false_reject"] += int(period)
                            if rej["reason"] in ("direct_statement","non_assertion") and any("?" in w["quote"] for w in rej["witnesses"]):
                                rejected_rows.append(dict(question=q,job=e["job_id"],index=rej["index"],body=rej.get("body"),
                                                          witnesses=rej["witnesses"]))
                            if rej["reason"] in ("direct_statement","non_assertion"):
                                if period:
                                    sentence_cases["literal_quote_passes_after_period_split"] += 1
                                elif any("?" in w["quote"] for w in rej["witnesses"]):
                                    sentence_cases["submitted_quote_includes_question_mark"] += 1
                                else:
                                    sentence_cases["other_or_unresolved"] += 1
                            if rej["witnesses"]:
                                witness = next((w for w in rej["witnesses"] if w["period_split_pass"]),rej["witnesses"][0])
                                samples.append(dict(q=q,job=e["job_id"],reason=rej["reason"],native=rej["detail"],
                                                    exact=rej["exact"],**witness))
            if (folder/"packed.json").exists():
                m = read(folder/"packed.json")
                receipts.append(dict(q=q,arm=arm,**{k:m[k] for k in ("integrity","main_bytes","tail_bytes","cards","db","cand","box","expected","box_ids","renderer_box_ids","candidates","visible_fragments","vector_cache","clock")}))
                if m["expected"]:
                    for k in ("db","cand","box"):
                        funnel[arm][k] += bool(m[k])
                        funnel[arm][k+"_sessions"] += len(m[k])
                    funnel[arm]["eligible_questions"] += 1
                    funnel[arm]["gold_sessions"] += len(m["expected"])
            if (folder/"result.json").exists():
                result = read(folder/"result.json")
                scores[arm][q] = result["correct"]
                types[group][arm].append(result["correct"])
                questions[q]["arms"][arm] = dict(correct=result["correct"],seconds=result["elapsed_seconds"],
                                                  truncated=result["truncated"],**{k:result[k] for k in
                                                  ("verdict","verbatim_echo","output_truncated","upstream_clock_conflict","audit_notes")})
                def grade_view(r):
                    return {k:r[k] for k in ("correct","hypothesis","verdict","verbatim_echo","output_truncated",
                                               "upstream_clock_conflict","audit_notes","elapsed_seconds","clock")}
                dual_scores[q][arm] = {"full_archive":grade_view(result)}
                secondary = home/q/"question_time"/arm/"result.json"
                if clock["upstream_clock_conflict"]:
                    if secondary.exists():
                        dual_scores[q][arm]["question_time"] = grade_view(read(secondary))
                else:
                    dual_scores[q][arm]["question_time"] = {"same_as":"full_archive"}
                if (folder/"local-preparation.json").exists():
                    prep = read(folder/"local-preparation.json")["elapsed_seconds"]
                    questions[q]["arms"][arm].update(local_preparation_seconds=prep,
                            foreground_seconds=result["elapsed_seconds"],seconds=prep+result["elapsed_seconds"])
    with closing(sqlite3.connect(home/"usage.sqlite3")) as db:
        states = dict(db.execute("SELECT state,count(*) FROM calls GROUP BY state"))
        cumulative = db.execute("SELECT coalesce(sum(cost),0) FROM calls").fetchone()[0]/1e8
        reserved = db.execute("SELECT coalesce(sum(reserved),0) FROM calls WHERE state='pending'").fetchone()[0]/1e8
        answer_input = defaultdict(dict)
        stages = defaultdict(Counter)
        ids = {r["question_id"] for r in rows}
        submitted_attempts = 0
        invalid_tool_json = 0
        cached_tokens, savings = Counter(), Counter()
        for q,arm,n,receipt in db.execute("SELECT q,arm,input_tokens,receipt FROM calls WHERE state='settled'"):
            if q not in ids or arm not in arms:
                continue
            rec = json.loads(receipt)
            cached = (rec["usage"].get("prompt_tokens_details") or {}).get("cached_tokens",0)
            cached_tokens[arm] += cached
            if n and rec["model"]==QWEN:
                rate = price_units(QWEN,n,0)//n
                savings[arm] += cached*rate*4//5
        for q,record in db.execute("SELECT q,receipt FROM calls WHERE kind='extract' AND state='settled'"):
            if q not in ids or "extract1" not in arms:
                continue
            for call in json.loads(record)["tool_calls"]:
                try:
                    value = json.loads(call["function"]["arguments"])
                except (TypeError,ValueError):
                    invalid_tool_json += 1
                    continue
                if isinstance(value,dict) and isinstance(value.get("proposals"),list):
                    submitted_attempts += len(value["proposals"])
        for q,arm,kind,n,m,c in db.execute("""SELECT q,arm,kind,sum(input_tokens),sum(output_tokens),sum(cost)
                    FROM calls WHERE state IN ('settled','invalid') GROUP BY q,arm,kind"""):
            if q in ids and arm in arms:
                totals[arm].update(input_tokens=n,output_tokens=m,cost_units=c)
                stages[kind].update(input_tokens=n,output_tokens=m,cost_units=c)
                record = questions[q]["arms"].setdefault(arm,{})
                record.setdefault("usage",{})[kind] = dict(input_tokens=n,output_tokens=m,cost_cny=c/1e8)
                if kind == "answer":
                    answer_input[arm][q] = n
    paired = set(scores["extract1"]) & set(scores["extract0"])
    wins = sum(scores["extract1"][q] and not scores["extract0"][q] for q in paired)
    losses = sum(scores["extract0"][q] and not scores["extract1"][q] for q in paired)
    n = wins + losses
    p = min(1,2*sum(comb(n,i) for i in range(min(wins,losses)+1))/2**n)
    common = set(answer_input["extract1"]) & set(answer_input["full_transcript"])
    compressed = sum(answer_input["extract1"][q] for q in common)
    ratio = sum(answer_input["full_transcript"][q] for q in common)/compressed if compressed else None
    greens = sum(r["cards"]["green"] for r in receipts if r["arm"]=="extract1")
    structured = sum(r["cards"]["m"] for r in receipts if r["arm"]=="extract1")
    decisions = counts["accepted"] + counts["rejected"]
    acceptance = counts["accepted"]/decisions if decisions else None
    false_rate = counts["period_false_reject"]/counts["rejected"] if counts["rejected"] else (0 if decisions else None)
    gates = {}
    complete = all(len(scores[a]) == len(rows) and all("question_time" in dual_scores[row["question_id"]].get(a,{}) for row in rows) for a in arms)
    if subset == "probe7":
        ready = complete and set(arms)=={"extract1","extract0","full_transcript"} and {r["question_id"] for r in rows}==set(PROBE)
        if ready:
            gates = dict(G1=len(receipts)==14 and all(r["integrity"]=="ok" and r["main_bytes"]<=600 and r["tail_bytes"]<=300 for r in receipts)
                    and counts["bare_chat"]==0,
                G2=acceptance is not None and acceptance>=.70 and false_rate<.15 and greens>0,
                G3=sum(t["cost_units"] for t in totals.values())/1e8/7<=.55,
                G4=wins-losses>=-1 and funnel["extract1"]["box"]>=funnel["extract0"]["box"]-1)
        else:
            gates = dict.fromkeys(("G1","G2","G3","G4"))
            if counts["bare_chat"] or any(r["integrity"]!="ok" or r["main_bytes"]>600 or r["tail_bytes"]>300 for r in receipts):
                gates["G1"] = False
    # Prefer distinct reasons and distinct questions before repeated examples.
    concrete = [s for s in samples if s["period_split_pass"] and s["reason"] in ("direct_statement","non_assertion")]
    diverse = [min(concrete,key=lambda s:len(s["user_turn"]))] if concrete else []
    for key in ("reason","q","job"):
        seen = {s[key] for s in diverse}
        for sample in samples:
            if len(diverse)<15 and sample[key] not in seen:
                diverse.append(sample)
                seen.add(sample[key])
    save(home/(subset+"-question-mark-rejections.json"),rejected_rows)
    obj = dict(visibility_scores=dual_scores,subset=subset,questions=len(rows),complete=complete,scores=dict(scores),per_question=questions,
               by_type={g:{a:dict(correct=sum(v),n=len(v)) for a,v in t.items()} for g,t in types.items()},
               gates=gates,stage2_allowed=bool(gates) and all(x is True for x in gates.values()),
               extract=dict(tasks=len(jobs),**counts,submitted_across_attempts=submitted_attempts,
                            malformed_tool_arguments=invalid_tool_json,acceptance=acceptance,period_false_reject_share_of_rejected=false_rate,
                            period_false_reject_share_of_decisions=counts["period_false_reject"]/decisions if decisions else None,
                            green=greens,structured=structured,green_ratio=greens/structured if structured else None,
                            reasons=reasons,exact_reasons=exact,validation_failures=validations,
                            validation_codes=failure_codes,downgrade_reasons=downgrades,sentence_cases=sentence_cases,
                            diagnostic_counts={**{k:reasons[k] for k in ("direct_statement","non_assertion",
                                "literal_body","time_projection","target_ambiguity")},
                                "INVALID_JSON":failure_codes["INVALID_JSON"],"bare_chat":counts["bare_chat"]},samples=diverse),
               recall=funnel,memory_receipts=receipts,states=states,cumulative_list_cny=cumulative,
               pending_reservation_cny=reserved,
               by_purpose={k:dict(**v,cost_cny=v["cost_units"]/1e8) for k,v in stages.items()},
               qwen_cache_adjusted_list_cny=sum(v["cost_units"]-savings[a] for a,v in totals.items())/1e8,
               by_arm={a:dict(**v,cost_cny=v["cost_units"]/1e8,cached_tokens=cached_tokens[a],
                              qwen_cache_adjusted_list_cny=(v["cost_units"]-savings[a])/1e8) for a,v in totals.items()},
               paired_mcnemar=dict(n=len(paired),wins=wins,losses=losses,p_two_sided=p if paired else None),
               mean_answer_input_compression=ratio,compression_pairs=len(common))
    save(home/(subset+"-report.json"),obj)
    return obj
