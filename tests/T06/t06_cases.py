"""用公共样例构造 T02 形状的已提交快照。样例中的人物和事件均为虚构。"""

from copy import deepcopy
import json
import os
from pathlib import Path
import subprocess
import sys


SHARED = Path(__file__).resolve().parents[2] / "tests" / "fixtures" / "shared_acceptance_samples.json"
SAMPLE = json.loads(SHARED.read_text(encoding="utf-8"))
ROLE = SAMPLE["memory"]["role_id"]
ITEM = SAMPLE["memory"]["memory_id"]
REGULAR = SAMPLE["export_example"]["new_relative_path"]
CANDIDATE = f"长期记忆/P2_日常/待存封/经历/{ITEM}.md"
ARCHIVED = f"存封记忆/条目/2027-01/经历/{ITEM}.md"
ACTIVE_INDEX = "长期记忆/索引/活跃条目清单.md"
ARCHIVE_INDEX = "存封记忆/索引/存封条目清单.md"
INITIAL = "人设/初始设定/初始人设.md"
CURRENT_PROFILE = "人设/当前版本/短人设.md"
EGG_TURN = "潜意识/彩蛋会话/e003/回合记录/r000001.md"
ARCHIVE_AT = "2027-01-15T10:00:00+08:00"
RESTORE_AT = "2027-02-01T10:00:00+08:00"


def crash(root, pair, stage):
    """让独立发布进程在给定位置骤停，返回退出码、标准输出和标准错误。"""
    child = """
import json, os, sys
from pathlib import Path
from persona_memory.workspaces import api
root, job, snap, cut = json.load(sys.stdin)
def stop_at(stage):
    if stage == cut:
        os._exit(73)
api._checkpoint = stop_at
api.publish(job, snap, Path(root))
"""
    return subprocess.run(
        [sys.executable, "-B", "-c", child], cwd=Path(__file__).resolve().parents[2],
        input=json.dumps([str(root), *pair, stage]).encode("ascii"), capture_output=True,
        timeout=60, env={**os.environ, "PYTHONDONTWRITEBYTECODE": "1"},
    )


def task(kind, object_id, revision, path, value, old=None, *, job_id=None):
    job = {
        "job_id": job_id or f"x-{kind}-{revision}",
        "role_id": ROLE,
        "object_kind": kind,
        "object_id": object_id,
        "revision": revision,
        "old_relative_path": old,
        "new_relative_path": path,
    }
    snap = {"value": value, "revision": revision, "current_revision": revision, "obsolete": False}
    return job, snap


def memory_case(revision):
    """依次为初次记录、第45天跨档、存封、下月明确重认后恢复。"""
    previous, target, case = {
        1: (None, REGULAR, 0),
        2: (REGULAR, CANDIDATE, 1),
        3: (CANDIDATE, ARCHIVED, 1),
        4: (ARCHIVED, REGULAR, 3),
    }[revision]
    value = deepcopy(SAMPLE["memory"])
    value.update(
        revision=revision,
        score=deepcopy(SAMPLE["score_cases"][case]),
        score_as_of=(SAMPLE["clock"]["initial"] if revision == 1 else ARCHIVE_AT),
    )
    if revision == 3:
        value.update(storage="archived", archived_at=ARCHIVE_AT, archive_reason="容量整理")
    if revision == 4:
        value.update(
            confirmations_after_creation=1, last_reconfirmed_at=RESTORE_AT, score_as_of=RESTORE_AT
        )
    return task("memory", ITEM, revision, target, value, old=previous)


def migration_case(restored):
    mid, moved_at, old, new, reason = (
        ("g0002", RESTORE_AT, ARCHIVED, REGULAR, "用户明确再次确认")
        if restored else ("g0001", ARCHIVE_AT, CANDIDATE, ARCHIVED, "容量整理")
    )
    value = {
        "migration_id": mid, "memory_id": ITEM, "moved_at": moved_at,
        "old_relative_path": old, "new_relative_path": new, "reason": reason,
    }
    path = f"存封记忆/迁移记录/{moved_at[:7]}/{mid}.json"
    return task("migration", mid, 1, path, value, job_id=f"x-{mid}")


def profile_case(revision):
    text = "用虚构称呼「松果」问候。" if revision == 1 else "直接问候用户。"
    value = {"text": text, "profile_version": f"p{revision:04}", "agreements": [], "habits": []}
    return task("profile", "current", revision, CURRENT_PROFILE, value,
                old=CURRENT_PROFILE if revision > 1 else None)


def egg_case():
    value = {
        "session_id": "e003", "turn": 1, "origin": "egg",
        "user_text": "彩蛋里那棵虚构的树叫什么？", "assistant_text": "星纹胡桃树。",
        "completed_at": ARCHIVE_AT,
    }
    return task("egg_turn", "e003/r000001", 1, EGG_TURN, value, job_id="x-egg-e003-1")


def supporting_records():
    """定稿第三节中其余可见材料，含主线回合、澄清关闭、规则分发和独立彩蛋。"""
    at = SAMPLE["clock"]["initial"]
    turn = {
        "session_id": "s007", "turn": 12, "origin": "main", "completed_at": at,
        "user_text": SAMPLE["evidence"][0]["text"], "assistant_text": "那碗汤的味道很重。",
        "user_event_ref": "s007/124", "assistant_event_ref": "s007/125",
    }
    question_path = "临时记忆/待澄清/s007/q0002.json"
    q = {"session_id": "s007", "clarification_id": "q0002",
         "source_refs": ["s007/124"], "state": "pending", "candidate_ids": [ITEM, "fiction-2"]}
    key = "s007/q0002"
    pending_path = "最高意志/待发布/v0003.yaml"
    policy = {
        **deepcopy(SAMPLE["policy"]), "state": "pending",
        "topic_catalog": {"version": 1, "topics": [{"key": "饮食", "aliases": ["饭菜"]}]},
        "principle_summary": "留意日常饮食回忆。", "internal_note": "虚构后台边界标记",
    }
    return [
        task("turn", "s007/r000012", 1, "临时记忆/回合记录/s007/2026-12/r000012.md", turn),
        task("batch", "s007/b0004", 1, "临时记忆/整理批次/s007/b0004.json",
             {"session_id": "s007", "batch_id": "b0004", "writable_refs": ["s007/124"],
              "overlap_refs": [], "policy_version": "v0003", "state": "committed"}),
        task("clarification", key, 1, question_path, q),
        task("clarification", key, 2, question_path, {**q, "state": "closed"}, old=question_path),
        task("policy", "current", 1, pending_path, policy),
        task("policy", "current", 2, "最高意志/生效规则/成长规则.yaml",
             {**policy, "state": "published"}, old=pending_path),
        task("subconscious", "current", 1, "潜意识/人设/潜意识人设.md",
             {"subtype": "profile", "text": "在彩蛋里扮演虚构的档案管理员。"},
             job_id="x-subconscious-profile"),
        task("subconscious", "s007-b0004", 1, "潜意识/整理记录/2026-12/s007-b0004.md",
             {"subtype": "reflection", "session_id": "s007", "batch_id": "b0004", "at": at,
              "text": "这批虚构回合只支持一次用餐经历。"}, job_id="x-reflection"),
        egg_case(),
        task("subconscious", "e003-summary", 1, "潜意识/彩蛋会话/e003/会话摘要.md",
             {"subtype": "egg_summary", "session_id": "e003", "text": "在彩蛋里给树取了名字。"},
             job_id="x-egg-summary"),
    ]


def bodies(role_dir):
    return sorted(
        p.relative_to(role_dir).as_posix()
        for zone in ("长期记忆", "存封记忆")
        for p in (role_dir / zone).rglob(f"{ITEM}.md")
    )
