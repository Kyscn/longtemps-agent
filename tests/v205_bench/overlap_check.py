"""Fail closed on absent public fixtures. Never recurse through the C4 tree."""
from collections import Counter
from hashlib import sha256
import json
from pathlib import Path
import re
import subprocess
from unicodedata import normalize

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
DATA = HERE / "datasets/dev_synthetic_v1.json"
REPORTS = HERE / "reports"
PUBLIC = ROOT.parent / "插件测试" / "Longtemps_C4_60d_SovereigntyCompanion_2026-12-10" / "dataset/public"
BASE = "fb6bac540bc1543f2cf80e15500dd877b36ad878"
BLOCK = re.compile("private|gold|answer|lock|一次性锁", re.I)


def write(name, data):
    REPORTS.mkdir(exist_ok=True)
    (REPORTS/name).write_bytes((json.dumps(data, ensure_ascii=False, sort_keys=True, indent=2)+"\n").encode())


def norm(s):
    return "".join(re.findall("[a-z一-鿿]", normalize("NFKC", s).casefold()))


def grams(s):
    return {s[i:i+4] for i in range(len(s)-3)}


def public_paths():
    tracked = subprocess.check_output(["git", "ls-tree", "-rz", "--name-only", BASE, "--", "tests", "dsh/tests"], cwd=ROOT)
    for name in tracked.decode().split("\0"):
        if name.startswith(("tests/", "dsh/tests/")) and not BLOCK.search(name) and Path(name).suffix in {
                ".py", ".json", ".mjs", ".ts", ".js", ".md", ".txt", ".jsonl"}:
            yield ROOT/name, ROOT
    for i in range(1, 5):
        yield PUBLIC/f"arc_{i:02}_public.json", PUBLIC


def validate(cases):
    assert len({c["id"] for c in cases}) == len(cases) == 120
    assert Counter(c["category"] for c in cases) == dict(
        privacy=30, retrieval=24, packing=18, inventory=18, concurrency=12, companion=18)
    families = {c["family"] for c in cases}
    assert len(families) == 40
    for f in families:
        a, b, d = sorted((c for c in cases if c["family"] == f), key=lambda c: c["id"])
        assert [a["variant"], b["variant"], d["variant"]] == ["core","equivalent","counterfactual"]
        assert a["expect"] == b["expect"] != d["expect"]
        assert len({c["category"] for c in (a,b,d)}) == 1
        assert len({json.dumps([c[k] for k in ("rows","query","options")]) for c in (a,b,d)}) == 3
    for c in cases:
        rows = {r["id"]: r["text"] for r in c["rows"]}
        assert len(rows) == len(c["rows"]) and c["names"]
        for item in c["expect"]["proof"]:
            for key in [item["id"], *item.get("also", [])]:
                assert all(s and s in rows[key] for s in item["all"]), (c["id"], item)
        for r in c["rows"]:
            for claim in r.get("claims", []):
                assert claim["value"] in claim["quote"] and claim["quote"] in r["text"]


def audit(cases):
    validate(cases)
    records, fingerprints, texts = {}, set(), []
    for path, root in public_paths():
        if BLOCK.search(str(path)) or not path.resolve().is_relative_to(root.resolve()) or path.resolve()!=path:
            raise ValueError("unsafe public path")
        raw = path.read_bytes()
        records[path.relative_to(root).as_posix()] = sha256(raw).hexdigest()
        s = norm(raw.decode("utf-8-sig"))
        texts.append(s)
        fingerprints.update(grams(s))
    corpus = "\n".join(texts)
    results = {}
    for c in cases:
        material = [c["query"], *(r["text"] for r in c["rows"])]
        tokens = set().union(*(grams(norm(s)) for s in material))
        names = {norm(n) for n in c["names"]}
        results[c["id"]] = dict(grams=len(tokens), names=len(names),
            gram_hits=sorted(tokens & fingerprints), name_hits=sorted(n for n in names if n in corpus))
    out = dict(scope="unverified_private_excluded", public_sha256=records,
               normalization="NFKC/casefold, concatenate Han + a-z per utterance; annotated names vs full corpus",
               cases=results, **{k:sum(len(r[k]) for r in results.values()) for k in ("gram_hits","name_hits")})
    write("overlap_audit.json",out)
    return out


if __name__ == "__main__":
    result = audit(json.loads(DATA.read_bytes()))
    for k,v in result["cases"].items():
        if v["gram_hits"] or v["name_hits"]:
            print(k,v["gram_hits"],v["name_hits"])
    raise SystemExit(bool(result["gram_hits"] or result["name_hits"]))
