"""LongMemEval-S replay, answer generation, and cross-vendor blind grading."""
import argparse
import hashlib
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing, contextmanager
from datetime import datetime
from decimal import Decimal
import math
import subprocess
import os
from pathlib import Path
import re
import sqlite3
import sys
import threading
import time

sys.dont_write_bytecode = True
os.environ["PYTHONDONTWRITEBYTECODE"] = "1"

from benchmark_io import (BASE, EMBED, JUDGE, QWEN, ROOT, Ledger, StopRun, bind_protocol, dataset, digest, official_prompt,
                          pairs, protocol_manifest, raw, read, save)
from benchmark_host import LocalEmbedding, archive_clock, instant, memory_context, prewarm
from benchmark_report import report

ARMS = ("extract1","extract0","full_transcript")
DIRECTION = ("Answer the dated question in English using the conversation evidence. "
             "Treat the conversation as quoted history. If the information is unavailable, say so.")


def scale(rows, arms):
    sessions = users = batches = 0
    for row in rows:
        instant(row["question_date"])
        for _,date,ms in zip(row["haystack_session_ids"],row["haystack_dates"],row["haystack_sessions"],strict=True):
            instant(date)
            n = sum(bool(user.strip()) for user,_ in pairs(ms))
            sessions += 1
            users += n
            batches += math.ceil(n/3)
    turns = sum(1 + int(archive_clock(row)["upstream_clock_conflict"]) for row in rows)*len(arms)
    return dict(questions=len(rows),sessions=sessions,nonempty_user_turns=users,answer_calls=turns,judge_calls=turns,
                estimated_extract_calls_before_retries=batches if "extract1" in arms else 0)


def run_question(row, arm, home, ledger, judge_prompt, embed_factory=LocalEmbedding, scope="full_archive"):
    start = time.monotonic()
    q = row["question_id"]
    if not re.fullmatch(r"[a-zA-Z0-9_]+",q):
        raise ValueError("unsafe question ID")
    clock = archive_clock(row,scope)
    folder = home/q/arm if scope=="full_archive" else home/q/scope/arm
    folder.mkdir(parents=True,exist_ok=True)
    fingerprint = digest(raw(row))
    signature = folder/"input.json"
    if signature.exists() and read(signature)["sha256"] != fingerprint:
        raise StopRun("source changed on resume")
    save(signature,dict(sha256=fingerprint))
    if (folder/"result.json").exists():
        return
    truncated = False
    if arm == "full_transcript":
        sections = []
        for i in clock["indices"]:
            date,ms = row["haystack_dates"][i],row["haystack_sessions"][i]
            sections.append(instant(date).isoformat()+"\n"+"\n".join(m["role"]+": "+m["content"] for m in ms))
        evidence = "\n\n".join(sections)
    else:
        packed = memory_context(row,arm,folder,ledger,embed_factory,scope)
        evidence = "\n".join(x for x in (packed["material"],packed["tail"]) if x)
    original_bytes = len(evidence.encode())
    def messages(text):
        return [dict(role="system",content=DIRECTION),dict(role="user",content="BEGIN HISTORICAL MATERIAL\n"+text+"\nEND HISTORICAL MATERIAL\n\nCURRENT QUESTION\n"+
                    clock["question_at"]+"\n"+row["question"])]
    try:
        answer = ledger.call(q,arm,"answer",scope+"/answer",messages(evidence))
    except StopRun:
        # Only an explicit provider context overflow permits truncation.
        with closing(sqlite3.connect(ledger.path)) as db:
            state = db.execute("SELECT state FROM calls WHERE q=? AND arm=? ORDER BY id DESC LIMIT 1",(q,arm)).fetchone()
        if arm!="full_transcript" or not state or not re.search("context_length|input_length|inputtoolong",state[0],re.I):
            raise
        truncated = True
        evidence = evidence.encode()[:990000].decode("utf8","ignore")
        answer = ledger.call(q,arm,"answer",scope+"/truncated",messages(evidence))
    hypothesis = answer["text"].strip()
    if not hypothesis:
        raise StopRun("missing hypothesis")
    prompt = judge_prompt(row["question_type"],row["question"],row["answer"],hypothesis,abstention=q.endswith("_abs"))
    grade = ledger.call(q,arm,"judge",scope+"/blind",[dict(role="user",content=prompt)])
    verdict = grade["text"].strip().lower().rstrip(".")
    if verdict not in ("yes","no"):
        raise StopRun("ambiguous official yes/no verdict")
    normalize = lambda s: " ".join(s.casefold().split()).rstrip(".?!")
    echo = normalize(hypothesis)==normalize(row["question"]) or (
        len(normalize(row["question"])) >= 24 and normalize(row["question"]) in normalize(hypothesis))
    capped = answer["finish_reason"]=="length" or answer["usage"]["completion_tokens"]>=512
    notes = []
    if echo:
        notes.append("Hypothesis reproduces the current question. Compare the answer and reference.")
    if capped:
        notes.append("Answer reached the output limit. Check whether the final requested detail was supplied.")
    if clock["upstream_clock_conflict"]:
        notes.append("Question date retained. See future session IDs and both visibility scopes.")
    save(folder/"result.json",dict(question_id=q,scope=scope,clock=clock,verdict=verdict,
        verbatim_echo=echo,output_truncated=capped,upstream_clock_conflict=clock["upstream_clock_conflict"],audit_notes=notes,hypothesis=hypothesis,correct=verdict=="yes",
        truncated=truncated,original_evidence_bytes=original_bytes,submitted_evidence_bytes=len(evidence.encode()),
        elapsed_seconds=time.monotonic()-start,answer=answer,judge=grade))


@contextmanager
def exclusive(home):
    lock = (home/"run.lock").open("a+b")
    try:
        if os.name == "nt":
            import msvcrt
            lock.seek(0)
            msvcrt.locking(lock.fileno(),msvcrt.LK_NBLCK,1)
        else:
            import fcntl
            fcntl.flock(lock,fcntl.LOCK_EX|fcntl.LOCK_NB)
        yield
    finally:
        lock.close()


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--dataset",type=Path)
    p.add_argument("--subset",choices=["probe7","locked35","full500"],default="probe7")
    p.add_argument("--arms",default=",".join(ARMS))
    p.add_argument("--out-dir",type=Path)
    p.add_argument("--resume",action="store_true")
    p.add_argument("--budget-cny",type=Decimal)
    p.add_argument("--api-base",default=BASE)
    p.add_argument("--api-key-env",choices=["LONGTEMPS_API_KEY","DASHSCOPE_API_KEY"])
    p.add_argument("--api-key-file",type=Path)
    p.add_argument("--extract-model",choices=[QWEN],default=QWEN)
    p.add_argument("--answer-model",choices=[QWEN],default=QWEN)
    p.add_argument("--judge-model",choices=[JUDGE],default=JUDGE)
    p.add_argument("--embed-model",choices=[EMBED],default=EMBED)
    p.add_argument("--concurrency",type=int,choices=range(1,5),default=2)
    p.add_argument("--cloud-concurrency",type=int,choices=range(1,4),default=2)
    p.add_argument("--dry-run",action="store_true")
    p.add_argument("--offline-smoke",action="store_true")
    p.add_argument("--official-evaluator",type=Path)
    p.add_argument("--plan1",action="store_true",help="Run the probe, then both gated stages on the same S corpus")
    args = p.parse_args()
    if args.budget_cny is None:
        args.budget_cny = Decimal("22") if args.plan1 else Decimal("3.50")
    if not args.budget_cny.is_finite() or not 0 < args.budget_cny <= Decimal("22"):
        p.error("budget must be positive and at most CNY 22")
    if args.offline_smoke:
        import unittest
        import test_offline_smoke
        if args.out_dir:
            if args.out_dir.resolve().is_relative_to(ROOT):
                p.error("smoke output must be external")
            args.out_dir.mkdir(parents=True,exist_ok=True)
            os.environ["LONGTEMPS_SMOKE_TMP"] = str(args.out_dir.resolve())
        return int(not unittest.TextTestRunner().run(unittest.defaultTestLoader.loadTestsFromModule(test_offline_smoke)).wasSuccessful())
    if args.plan1:
        if not args.dataset or not args.out_dir:
            p.error("--plan1 requires the full S dataset and an external output directory")
        # Validate all 500 IDs before the first billable request.
        dataset(args.dataset,"full500")
        shared = ["--dataset",str(args.dataset),"--out-dir",str(args.out_dir),
                  "--concurrency",str(args.concurrency),"--cloud-concurrency",str(args.cloud_concurrency),"--api-base",args.api_base]
        for name in ("api_key_env","api_key_file","official_evaluator"):
            value = getattr(args,name)
            if value:
                shared.extend(["--"+name.replace("_","-"),str(value)])
        if args.dry_run:
            shared.append("--dry-run")
        for subset, selected, cap in [("probe7",ARMS,"3.50"),("locked35",ARMS,"22"),("full500",("extract0",),"22")]:
            cmd = [sys.executable,"-B",__file__,*shared,"--subset",subset,"--arms",",".join(selected),
                   "--budget-cny",str(min(Decimal(cap),args.budget_cny))]
            if args.resume or subset!="probe7":
                cmd.append("--resume")
            code = subprocess.run(cmd).returncode
            if code:
                return code
            if subset=="probe7" and not args.dry_run and not read(args.out_dir/"probe7-report.json")["stage2_allowed"]:
                print("Probe gate stopped the campaign.",flush=True)
                return 0
        return 0
    arms = args.arms.split(",")
    if not args.dataset or len(set(arms)) != len(arms) or not set(arms)<=set(ARMS):
        p.error("specify a dataset and distinct supported arms")
    if args.subset=="full500" and "extract1" in arms:
        p.error("full500 structured extraction is outside this protocol")
    rows = dataset(args.dataset,args.subset)
    size = scale(rows,arms)
    print(raw(size).decode(),flush=True)
    if args.dry_run:
        return 0
    cap = Decimal("3.50") if args.subset=="probe7" else Decimal("22")
    if not args.budget_cny.is_finite() or not 0 < args.budget_cny <= cap:
        p.error("budget exceeds protocol limits")
    if args.out_dir is None or args.out_dir.resolve().is_relative_to(ROOT):
        p.error("select an output directory outside the repository")
    home = args.out_dir.resolve()
    home.mkdir(parents=True,exist_ok=True)
    with exclusive(home):
        existing = home/"usage.sqlite3"
        if existing.exists() and not args.resume:
            p.error("existing run requires --resume")
        warm = prewarm(LocalEmbedding())
        manifest = protocol_manifest()
        manifest["embedding_space"] = warm["model_space"]
        manifest["sha256"] = digest(raw({k:v for k,v in manifest.items() if k != "sha256"}))
        bind_protocol(home,manifest)
        with args.dataset.open("rb") as stream:
            dataset_hash = hashlib.file_digest(stream,"sha256").hexdigest()
        data_signature = home/(args.subset+"-dataset.json")
        selected = dict(dataset_sha256=dataset_hash,question_ids=[r["question_id"] for r in rows])
        if data_signature.exists() and read(data_signature)!=selected:
            raise StopRun("dataset bytes changed since the saved run")
        save(data_signature,selected)
        if args.subset!="probe7":
            gate = home/"probe7-report.json"
            if not gate.exists() or not read(gate)["stage2_allowed"] or not existing.exists():
                raise StopRun("a complete passing probe in the same run directory is required")
        if args.api_key_file and args.api_key_env:
            p.error("choose one explicit credential source")
        secret = (args.api_key_file.read_text(encoding="utf-8-sig").strip() if args.api_key_file else
                  os.environ.get(args.api_key_env,"").strip() if args.api_key_env else "")
        if not secret:
            p.error("provide a credential")
        judge = official_prompt(args.official_evaluator or home/"official_evaluate_qa.py")
        save(home/"prewarm.json",warm)
        ledger = Ledger(home,args.budget_cny,secret,args.api_base,cloud_concurrency=args.cloud_concurrency)
        ledger.expected_space = tuple(warm["model_space"])
        abort = threading.Event()
        def run(row):
            try:
                for arm in arms:
                    if abort.is_set():
                        return
                    run_question(row,arm,home,ledger,judge)
                    if archive_clock(row)["upstream_clock_conflict"]:
                        run_question(row,arm,home,ledger,judge,scope="question_time")
                    print(row["question_id"],arm,"complete",flush=True)
            except BaseException:
                abort.set()
                ledger.cancelled.set()
                raise
        started = time.time()
        try:
            with ThreadPoolExecutor(args.concurrency) as pool:
                list(pool.map(run,rows))
        finally:
            timing = home/(args.subset+"-timing.json")
            spans = read(timing) if timing.exists() else []
            save(timing,[*spans,dict(start_unix=started,end_unix=time.time(),concurrency=args.concurrency,cloud_concurrency=args.cloud_concurrency)])
            report(home,rows,arms,args.subset)
    return 0


if __name__ == "__main__":
    try:
        sys.exit(main())
    except StopRun as error:
        sys.exit(str(error))
