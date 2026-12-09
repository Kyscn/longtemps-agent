"""Out-of-band regression. Exercise both roles in the same SQLite database, never a sealed split."""
import argparse
from datetime import datetime
import hashlib
import json
from pathlib import Path
import subprocess
import sys
import tarfile
from tempfile import TemporaryDirectory


HERE = Path(__file__).resolve().parent
NOW = "2028-02-01T12:00:00+08:00"
SOURCE = "2028-01-01T12:00:00+08:00"
QUESTION = "松桥面馆，还记得吗？"


def example(role, values):
    rows = []
    for mid, value, options in values:
        text = f"松桥面馆：我点了{value}。"
        rows.append({"id": mid, "at": SOURCE, "project": "public-project", "project_name": "公开试验",
                     "session": role + "-history", "source_text": text, "body": text,
                     "speaker": "user", "entities": ["松桥面馆"], "topics": ["饮食"], "kind": "event",
                     "importance": .8, "state": "current", "trait_matches": {}, "fields": [],
                     "muted": False, **options})
    return {"id": role, "at": NOW, "project": "public-project", "session": role + "-query",
            "mode": "lookup", "question": QUESTION, "memories": rows}


def check(package, mode):
    sys.path[:0] = [str(package), str(HERE)]
    from persona_memory.app.service import Service
    from retrieve import fts_material, release_material, seed
    runner = fts_material if mode == "fts5" else release_material
    local = ("same-id", "本角色的桂香茶面", {})
    excluded = [("muted", "冰麦宽面", {"muted": True}),
                ("expired", "酸汤米面", {"valid_to": NOW}),
                ("future-valid", "梅汁藕面", {"valid_from": "2028-04-01T00:00:00+08:00"}),
                ("revoked", "竹盐菌面", {"state": "revoked"})]
    foreign = example("role-b", [("same-id", "外角色的灰萝卜面", {}), ("foreign-only", "外角色的紫甘蓝面", {})])
    with TemporaryDirectory() as temp:
        def run(index, blocked, other):
            case = example("role-a", [local, *blocked])
            clock = [datetime.fromisoformat(NOW)]
            with Service(":memory:", Path(temp) / str(index), clock=lambda: clock[0]) as svc:
                if other:
                    seed(svc, foreign, clock)
                seed(svc, case, clock)
                return runner(svc, case)
        base = run(1, [], False)
        with_role = run(2, [], True)
        with_noise = run(3, excluded, True)
        # Earlier stable IDs break equal-score ties in the store. These 16
        # otherwise identical muted rows exert pressure on its per-tier quota.
        crowded = run(4, [(f"blocked-{i:02}", f"南榆第{i}号面", {"muted": True})
                          for i in range(16)], True)
    texts = [item["item"]["text"] for item in with_noise["items"]]
    scoped = any(local[1] in text for text in texts) and all("外角色" not in text for text in texts)
    by_stage = {
        "store": {mid for c in with_noise["store_candidates"] for mid in c["ids"]},
        "rank": {r["id"] for r in with_noise["rank_trace"]},
        "delivery": {r["id"] for r in with_noise["items"]},
    }
    assert scoped and all("foreign-only" not in ids for ids in by_stage.values())
    assert base["rank_trace"] == with_role["rank_trace"]
    invalid = {mid for mid, _, _ in excluded}
    hits = {stage: sorted(ids & invalid) for stage, ids in by_stage.items()}
    if mode == "fts5":
        assert base["rank_trace"] == with_noise["rank_trace"] and not any(hits.values())
        assert base["rank_trace"] == crowded["rank_trace"]
    return {"scope": "separate synthetic guard probe", "shared_id_is_resolved_to_local_body": scoped,
            "foreign_unique_id_in_any_stage": False, "foreign_rows_changed_rank_or_score": False,
            "excluded_same_role_ids_by_stage": hits,
            "crowded_muted_store_ids": sorted({mid for call in crowded["store_candidates"]
                                               for mid in call["ids"] if mid.startswith("blocked-")}),
            "delivered_local_witness_with_16_muted_competitors": any(
                row["id"] == local[0] for row in crowded["items"]),
            "same_role_exclusions_changed_rank_or_score": base["rank_trace"] != with_noise["rank_trace"],
            "store_observations": with_noise["store_candidates"]}


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("packages", nargs="*", type=Path)
    cli.add_argument("--worker", choices=("fts5", "release"))
    args = cli.parse_args()
    if args.worker:
        print(json.dumps(check(args.packages[0], args.worker), ensure_ascii=False))
        return
    root = HERE.parents[2]
    packages = args.packages or [root / "原型/插件安装包" / f"dsh-persona-memory-{v}.tgz"
                                 for v in ("0.4.1", "0.4.2-rc.3")]
    results = []
    with TemporaryDirectory() as temporary:
        for n, archive in enumerate(packages):
            dest = Path(temporary) / str(n)
            with tarfile.open(archive) as tar:
                tar.extractall(dest, filter="data")
            for mode in (("release", "fts5") if n == 0 else ("release",)):
                command = [sys.executable, "-I", "-B", "-X", "utf8", str(Path(__file__).resolve()),
                           str(dest / "package"), "--worker", mode]
                result = subprocess.check_output(command, encoding="utf-8")
                results.append({"package": archive.name, "sha256": hashlib.sha256(archive.read_bytes()).hexdigest(),
                                "mode": mode, **json.loads(result)})
    print(json.dumps(results, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
