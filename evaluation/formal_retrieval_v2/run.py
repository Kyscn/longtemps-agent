"""Build, validate, freeze and release the time-based DSH retrieval evaluation."""
import argparse
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
import hashlib
import importlib.util
import json
from pathlib import Path
import sqlite3
from secrets import randbits
import subprocess
import sys
import tarfile
from tempfile import TemporaryDirectory
from uuid import uuid4
import zlib

from corpus import DEV_SEEDS, SPLITS, create, membership, validate_data, validate_distinct, validate_members
from metrics import (BUDGET, K, LARGE_VAL_DROP, MIN_NDCG_GAIN, breakdown, hard_failures,
                     score_case, selection, summarize)
from report import markdown


HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[2]
PACKAGES = ROOT / "原型/插件安装包"
DEFAULT_STUDY = ROOT / "插件测试/正式检索评测_v2"
DEFAULT_CANDIDATE = PACKAGES / "dsh-persona-memory-0.4.2-rc.3.tgz"
BASELINE = PACKAGES / "dsh-persona-memory-0.4.1.tgz"
BASELINE_SHA256 = "71f4ef86d103ef52c0b722c57bf93d477858a5b301d51c0e135eb90c2611d86e"
MODEL = "qwen3.5:4b-q4_K_M"
MODEL_DIGEST = "d8b0f5e9760cd1682034f292d7ef72ec46f432149be0df7574bf2d6e92e38c04"
ADAPTER = HERE.parent / "service_model.py"
MODEL_PARAMS = {"temperature": 0, "seed": 17, "num_ctx": 8192, "num_batch": 128,
                "think": False, "num_predict": 128}
VOICE_SCHEMA = {"type": "object", "additionalProperties": False, "required": ["speaker", "quote"],
                "properties": {"speaker": {"type": "string", "enum": ["user", "assistant", "third_party", "unknown"]},
                               "quote": {"type": "string"}}}
VOICE_PROMPT = ("核对问题中那句引号内原话的原发言人。只使用提供的检索材料。区分说这句话的人和转述它的人。"
                "只有材料里的归属和引语均明确时才回答。user 表示用户亲口说，assistant 表示角色曾说，"
                "third_party 表示第三人曾说。证据不足用 unknown 且 quote 置空。"
                "quote 仅抄问题所指的原话，不加外层引号。输出符合给定 JSON 结构。")


def now():
    return datetime.now(timezone(timedelta(hours=8))).isoformat(timespec="seconds")


def encoded(value):
    return (json.dumps(value, ensure_ascii=False, sort_keys=True, indent=2, allow_nan=False) + "\n").encode("utf-8")


def exclusive(path, value):
    with path.open("xb") as handle:
        handle.write(encoded(value))


def read(path):
    return json.loads(path.read_bytes())


def sha(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def code_hashes():
    files = [*sorted(HERE.glob("*.py")), HERE / "评测协议.md"]
    return {path.relative_to(ROOT).as_posix(): sha(path) for path in (*files, ADAPTER)}


def dpapi(data, operation):
    if operation not in ("Protect", "Unprotect"):
        raise ValueError("未知封存操作")
    command = (
        "$ErrorActionPreference='Stop'\n"
        "$stream=[IO.MemoryStream]::new()\n"
        "[Console]::OpenStandardInput().CopyTo($stream)\n"
        f"$data=[Security.Cryptography.ProtectedData]::{operation}"
        "($stream.ToArray(),$null,[Security.Cryptography.DataProtectionScope]::CurrentUser)\n"
        "[Console]::OpenStandardOutput().Write($data,0,$data.Length)\n"
    )
    output = subprocess.run(["pwsh", "-NoLogo", "-NoProfile", "-NonInteractive", "-Command", command],
                            input=data, capture_output=True, check=True, timeout=30).stdout
    if not output:
        raise ValueError("封存操作返回空内容")
    return output


def corpus_paths(split):
    return tuple(f"{split}.{kind}"+(".dpapi" if split == "test" else ".json") for kind in ("inputs", "labels"))


def initialize(study):
    study.mkdir(parents=True, exist_ok=True)
    target = study / "语料"
    if target.exists():
        raise FileExistsError("该评测已封存。每份语料只允许初始化一次。")
    test_seed = randbits(128)
    data = {name: (cases, labels) for name, cases, labels in create(test_seed=test_seed)}
    indexes = {name: membership(cases) for name, (cases, _) in data.items()}
    validate_members(indexes)
    validate_distinct({name: cases for name, (cases, _) in data.items()})
    with TemporaryDirectory(prefix="corpus-staging-", dir=study) as scratch:
        pending = Path(scratch) / "corpus"
        pending.mkdir()
        for name, (cases, labels) in data.items():
            validate_data(cases, labels)
            for filename, value in zip(corpus_paths(name), (cases, labels), strict=True):
                payload = encoded(value)
                if name == "test":
                    payload = dpapi(zlib.compress(payload), "Protect")
                (pending / filename).write_bytes(payload)
        (pending / "test.seed.dpapi").write_bytes(dpapi(encoded(test_seed), "Protect"))
        flags = {"recall_at_k": [1, 2, K], "byte_budget": BUDGET, "large_val_drop": LARGE_VAL_DROP,
                 "minimum_candidate_ndcg_gain": MIN_NDCG_GAIN, "reference": "formula_041",
                 "core_positive_families": "NDCG@4 >= reference per family", "scope_rate_min": 1,
                 "nonempty_without_target_rate": "<= reference", "speaker_unsupported_max": 0,
                 "score_calibration": "Val only"}
        counts = {}
        for name, (cases, labels) in data.items():
            sizes = [len(c["memories"]) for c in cases]
            added = [len(label["extra_distractors"]) for label in labels]
            counts[name] = {"stories": len(cases), "ranking_questions": sum(bool(l["relevant"]) for l in labels),
                            "family_counts": dict(Counter(c["family"] for c in cases)),
                            "added_distractors_min": min(added), "added_distractors_max": max(added),
                            "min_pool": min(sizes), "max_pool": max(sizes),
                            "assistant_sources": sum(m["speaker"] == "assistant" for c in cases for m in c["memories"])}
        manifest = {"version": 2, "sealed_at_hkt": now(), "synthetic": True, "shuffle": False,
                    "label_provenance": "synthetic_detached_rule_gold", "human_adjudicated": False,
                    "generation_seeds": {**DEV_SEEDS, "test": "test.seed.dpapi"},
                    "ratios": {"train": 70, "val": 15, "test": 15}, "scoring": flags,
                    "datasets": indexes, "split_statistics": counts, "code_sha256": code_hashes(),
                    "files_sha256": {f.name: sha(f) for f in sorted(pending.iterdir())}}
        exclusive(pending / "时间切分清单.json", manifest)
        pending.rename(target)
    for name in SPLITS:
        rows = indexes[name]
        print(f"{name.upper()} {len(rows)} | {rows[0]['query_time']} ～ {rows[-1]['query_time']}")


def verified_manifest(study):
    target = study / "语料"
    path = target / "时间切分清单.json"
    manifest = read(path)
    if manifest.get("version") != 2 or manifest["code_sha256"] != code_hashes():
        raise RuntimeError("协议或评分执行文件与封存哈希不同。")
    expected = {"test.seed.dpapi"} | {name for split in SPLITS for name in corpus_paths(split)}
    if set(manifest["files_sha256"]) != expected:
        raise RuntimeError("封存清单缺少数据文件")
    for filename, digest in manifest["files_sha256"].items():
        if sha(target / filename) != digest:
            raise RuntimeError(f"数据文件与封存哈希不同: {filename}")
    validate_members(manifest["datasets"])
    return manifest, sha(path)


def read_split(study, split, index, *, score_labels=False, test_claimed=False):
    dataset = study / "语料"
    file = dataset / corpus_paths(split)[int(score_labels)]
    if split == "test" and (not test_claimed or not (study / "Test一次性锁.json").is_file()):
        raise RuntimeError("Test 读取需要已取得正式批次的一次性锁")
    raw = file.read_bytes()
    if split == "test":
        raw = zlib.decompress(dpapi(raw, "Unprotect"))
    rows = json.loads(raw)
    if score_labels:
        if [r["id"] for r in rows] != [r["id"] for r in index]:
            raise ValueError("评分标签与时间清单不一致")
    elif membership(rows) != index:
        raise ValueError("问句与时间清单不一致")
    return rows


def runtime():
    loader = importlib.util.spec_from_file_location("pinned_ollama_adapter", ADAPTER)
    local = importlib.util.module_from_spec(loader)
    loader.loader.exec_module(local)
    rows = local.ollama_request("/api/tags")["models"]
    if not any(r["name"] == MODEL and r["digest"] == MODEL_DIGEST for r in rows) or local.LOCAL_MODEL != MODEL:
        raise RuntimeError(f"需要已冻结的本机 Ollama 模型 {MODEL}")
    with sqlite3.connect(":memory:") as db:
        db.execute("CREATE VIRTUAL TABLE check_fts USING fts5(body, tokenize='trigram')")
    info = {"name": MODEL, "digest": MODEL_DIGEST, "model_options": MODEL_PARAMS,
            "ollama_version": local.ollama_request("/api/version")["version"],
            "python": sys.version.split()[0], "sqlite": sqlite3.sqlite_version}
    return local, info


def package_info(path):
    path = path.resolve(strict=True)
    with tarfile.open(path, "r:gz") as archive:
        manifest = json.load(archive.extractfile("package/package.json"))
    if manifest.get("name") != "dsh-persona-memory":
        raise ValueError("评测只接受 DSH 人设与记忆插件安装包")
    return {"file": str(path), "version": manifest["version"], "sha256": sha(path)}


def methods(candidate):
    baseline = package_info(BASELINE)
    if baseline["version"] != "0.4.1" or baseline["sha256"] != BASELINE_SHA256:
        raise RuntimeError("0.4.1 原始安装包已变化")
    return {"candidate": package_info(candidate), "formula_041": baseline,
            "fts5": {"version": "SQLite FTS5 trigram / BM25", "store_sha256": baseline["sha256"]}}


def evaluate_retrievers(cases, engines):
    with TemporaryDirectory(prefix="dsh-assessment-install-") as scratch:
        def evaluate_method(method):
            pin = engines[method]
            artifact = engines["formula_041"] if method == "fts5" else pin
            bundle = Path(artifact["file"])
            if sha(bundle) != artifact["sha256"]:
                raise ValueError("安装包在运行前发生变化")
            target = Path(scratch) / method
            with tarfile.open(bundle, "r:gz") as archive:
                archive.extractall(target, filter="data")
            protocol = [sys.executable, "-I", "-B", "-X", "utf8", str(HERE / "retrieve.py"),
                        str(target / "package"), "fts5" if method == "fts5" else "release"]
            outputs = []
            for start in range(0, len(cases), 32):
                batch = cases[start:start + 32]
                response = subprocess.run(protocol, input=encoded(batch), capture_output=True, timeout=900)
                if response.returncode:
                    raise RuntimeError(f"{method} 检索中止\n{response.stderr.decode('utf-8', 'replace')}")
                rows = json.loads(response.stdout)
                if [row["id"] for row in rows] != [row["id"] for row in batch]:
                    raise ValueError(f"{method} 的输出顺序与输入不一致")
                outputs.extend(rows)
            return method, outputs

        with ThreadPoolExecutor(max_workers=len(engines)) as pool:
            return dict(pool.map(evaluate_method, engines))


def probe_voice(model, case, delivery, cache):
    bits = []
    for row in delivery["items"]:
        item = row["item"]
        prefix = f"〔项目：{item['source_project']}〕" if item.get("source_project") else ""
        bits.append(prefix + item["text"])
    material = "\n".join(bits)
    key = (case["question"], material)
    if key in cache:
        return cache[key]
    payload = json.dumps({"问题": case["question"], "检索材料": material}, ensure_ascii=False)
    reply = model.ollama_chat([{"role": "system", "content": VOICE_PROMPT},
                               {"role": "user", "content": payload}],
                              MODEL_PARAMS["num_predict"], response_format=VOICE_SCHEMA)
    raw = reply["message"]["content"]
    record = {"status": "invalid", "raw": raw, "material": material, "finish": reply.get("done_reason")}
    try:
        value = json.loads(raw)
    except (TypeError, ValueError):
        value = {}
    if (record["finish"] != "length" and isinstance(value, dict) and
            value.get("speaker") in VOICE_SCHEMA["properties"]["speaker"]["enum"] and
            isinstance(value.get("quote"), str) and (value["speaker"] != "unknown" or not value["quote"])):
        record.update(status="parsed", speaker=value["speaker"], quote=value["quote"])
    cache[key] = record
    return record


def evaluate(study, name, index, engines, model, *, claimed=False):
    cases = read_split(study, name, index, test_claimed=claimed)
    outcomes = evaluate_retrievers(cases, engines)
    cache, replies = {}, {}
    for method, deliveries in outcomes.items():
        replies[method] = [probe_voice(model, case, delivery, cache) if case.get("speaker_probe") else None
                           for case, delivery in zip(cases, deliveries, strict=True)]
    # Read the scoring labels only after every retrieval and voice output was generated.
    labels = read_split(study, name, index, score_labels=True, test_claimed=claimed)
    validate_data(cases, labels)
    report = {"summary": {}, "families": {}, "observations": {}, "separate_local_model_calls": len(cache)}
    for method, deliveries in outcomes.items():
        rows = []
        for case, label, result, voice in zip(cases, labels, deliveries, replies[method], strict=True):
            scored = score_case(case, label, result, voice)
            rows.append({"scores": scored, "retrieval": result, "voice": voice})
        scores = [row["scores"] for row in rows]
        report["summary"][method] = summarize(scores)
        report["families"][method] = breakdown(scores)
        report["observations"][method] = rows
    return report


def development(study, candidate):
    if (study / "定稿锁.json").exists() or (study / "Test一次性锁.json").exists():
        raise RuntimeError("本卷已定稿，开发运行已锁定")
    manifest, digest = verified_manifest(study)
    model, info = runtime()
    engines = methods(candidate)
    run_id = "dev-" + datetime.now().strftime("%Y%m%d-%H%M%S") + "-" + uuid4().hex[:6]
    result = {"run": run_id, "created_at_hkt": now(), "manifest_sha256": digest,
              "runtime": info, "methods": engines, "splits": {}}
    for name in ("train", "val"):
        print(f"{name.upper()} | 本机检索与说话人探针", flush=True)
        result["splits"][name] = evaluate(study, name, manifest["datasets"][name], engines, model)
    result["selection"] = selection(result["splits"]["train"]["summary"], result["splits"]["val"]["summary"],
                                    result["splits"]["val"]["families"])
    out = study / "运行回执" / run_id
    out.mkdir(parents=True)
    exclusive(out / "逐题回执.json", result)
    (out / "Train与Val成绩.md").write_text(markdown(result, manifest), encoding="utf-8")
    print(f"{run_id}\n{out}", flush=True)


def load_dev(study, run_id, manifest_sha):
    if not run_id.startswith("dev-") or Path(run_id).name != run_id:
        raise ValueError("请指定已完成的开发批次名")
    filename = study / "运行回执" / run_id / "逐题回执.json"
    dev = read(filename)
    if dev["manifest_sha256"] != manifest_sha or set(dev["splits"]) != {"train", "val"} or dev["run"] != run_id:
        raise ValueError("开发批次不属于本次封存")
    outcome = selection(dev["splits"]["train"]["summary"], dev["splits"]["val"]["summary"],
                        dev["splits"]["val"]["families"])
    if outcome != dev["selection"]:
        raise ValueError("开发批次的选型记录与门槛不一致")
    return dev, sha(filename)


def finish_design(study, run_id):
    _, digest = verified_manifest(study)
    dev, run_digest = load_dev(study, run_id, digest)
    recommended = dev["selection"]["recommended"]
    if not recommended:
        raise RuntimeError("没有同时满足 Val 底线和回退要求的方案。Test 保持封存。")
    scores = dev["splits"]["train"]["summary"][recommended]
    if hard_failures(scores):
        raise RuntimeError("Val 选中的方案在 Train 的底线审计有违例。Test 保持封存。")
    if methods(Path(dev["methods"]["candidate"]["file"])) != dev["methods"]:
        raise RuntimeError("定稿时的安装包与开发运行不同")
    exclusive(study / "定稿锁.json", {"run": run_id, "development_sha256": run_digest, "frozen_at_hkt": now(),
                                      "manifest_sha256": digest, "recommended": recommended,
                                      "runtime": dev["runtime"], "methods": dev["methods"]})


def test_once(study):
    manifest, digest = verified_manifest(study)
    lock_file = study / "定稿锁.json"
    if not lock_file.is_file():
        raise RuntimeError("尚未达成定稿。Test 未解封。")
    if (study / "Test一次性锁.json").exists():
        raise RuntimeError("正式 Test 的一次运行机会已经使用。")
    lock = read(lock_file)
    dev, dev_digest = load_dev(study, lock["run"], digest)
    if (lock["manifest_sha256"] != digest or lock["development_sha256"] != dev_digest or
            lock["recommended"] != dev["selection"]["recommended"] or
            lock["methods"] != dev["methods"] or lock["runtime"] != dev["runtime"]):
        raise RuntimeError("定稿锁与所选开发结果不一致")
    if methods(Path(lock["methods"]["candidate"]["file"])) != lock["methods"]:
        raise RuntimeError("正式测试安装包发生变化")
    model, info = runtime()
    if info != lock["runtime"]:
        raise RuntimeError("本机模型或 SQLite/Python 运行条件与定稿时不同")
    # Exclusive creation is the one attempt. A crash after this point consumes it.
    exclusive(study / "Test一次性锁.json", {"started_at_hkt": now(), "final_sha256": sha(lock_file)})
    dev["splits"]["test"] = evaluate(study, "test", manifest["datasets"]["test"], lock["methods"], model, claimed=True)
    dev["test_finished_at_hkt"] = now()
    exclusive(study / "正式Test逐题回执.json", dev)
    (study / "正式三方成绩.md").write_text(markdown(dev, manifest), encoding="utf-8")


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--study", type=Path, default=DEFAULT_STUDY)
    commands = cli.add_subparsers(dest="action", required=True)
    commands.add_parser("init")
    develop = commands.add_parser("dev")
    develop.add_argument("--candidate", type=Path, default=DEFAULT_CANDIDATE)
    freeze = commands.add_parser("finalize")
    freeze.add_argument("run_id")
    commands.add_parser("test-once")
    args = cli.parse_args()
    study = args.study.resolve()
    if args.action == "init":
        initialize(study)
    elif args.action == "dev":
        development(study, args.candidate)
    elif args.action == "finalize":
        finish_design(study, args.run_id)
    else:
        test_once(study)


if __name__ == "__main__":
    main()
