"""Publish committed snapshots to one role's six work areas."""

import re
import unicodedata

from .disk import RoleDisk, digest, read_bytes_or_none
from .journal import Changes, claim_path, encode, load, refresh_indexes, save, setup
from .layout import INITIAL, KINDS, normalize_kind, relative_path, render_files


def read_initial(root, role_id):
    disk = RoleDisk(root, role_id)
    with disk.locked():
        setup(disk)
        raw = read_bytes_or_none(disk.business(INITIAL))
        if raw is None:
            # Deleting the manuscript is also a user edit. Provide a blank entry.
            try:
                disk.business(INITIAL).touch(exist_ok=False)
            except FileExistsError:
                pass
            raw = disk.business(INITIAL).read_bytes()
    return {"text": raw.decode("utf-8-sig"), "source_hash": digest(raw)}


def _checkpoint(stage):
    """Fault-injection seam used by subprocess crash tests."""


def _revision(value):
    if type(value) is not int or value < 1:
        raise ValueError("导出版本应为正整数")
    return value


def _is_history(path):
    return path.startswith(("人设/版本记录/", "最高意志/版本记录/"))


def _memory_location(path, item_id):
    """Only the current ID's body is eligible for cleanup from DB path history."""
    parts = path.split("/")
    media=re.fullmatch(r"(media-[0-9a-f]{24})(?:-p(\d{2,}))?",item_id)
    if media and len(parts)==4 and parts[:2] in (["长期记忆","附件"],["存封记忆","附件"]) and parts[2]==media[1]:
        return parts[3] in ({f"片段-{int(media[2]):02d}.md"} if media[2] else {"总览.md",media[1]+".md"})
    if len(parts) < 4 or parts[-1] != item_id + ".md" or parts[-2] not in KINDS.values():
        return False
    folder = "/".join(parts[:-2])
    return folder in ("长期记忆/P0_重要", "长期记忆/P1_核心", "长期记忆/P2_日常/常规",
                      "长期记忆/P2_日常/待存封") or bool(
        re.fullmatch(r"存封记忆/条目/[0-9]{4}-(?:0[1-9]|1[0-2])", folder))


def _publish_locked(disk, job, snapshot, kind, item_id, revision, receipt):
    key = digest(encode([kind, unicodedata.normalize("NFC", item_id).casefold()]))
    journal_path = disk.private(f"对象/{key}.json")
    state = load(journal_path)
    if state and state["object_id"] != item_id:
        raise ValueError("稳定 ID 的文件名拼写与已有记录冲突")
    if state.get("revision", 0) > revision:
        return receipt
    value = snapshot["value"]
    if value is not None:
        if not isinstance(value, dict) or value.get("role_id", job["role_id"]) != job["role_id"]:
            raise ValueError("导出快照的角色不符")
        if value.get("revision", revision) != revision:
            raise ValueError("导出快照内外版本不一致")
    primary = relative_path(kind, item_id, value)
    if "new_relative_path" in job and job["new_relative_path"] != primary:
        raise ValueError("任务目标不符合已提交快照")
    old = job.get("old_relative_path")
    fingerprint = digest(encode([value, old, primary]))
    if state.get("revision") == revision and state["fingerprint"] != fingerprint:
        raise ValueError("同一记录版本出现不同快照")
    # Even a previously written revision needs verification on lease replay:
    # a user could have edited it before its receipt reached the database.
    files = render_files(kind, item_id, value, revision, job["role_id"], primary, old)
    paths = state.get("paths", {})
    previous = snapshot.get("previous_paths") or []
    if not isinstance(previous, list):
        raise ValueError("previous_paths 必须为旧路径列表")
    for source in [old, *previous]:
        if source is None:
            continue
        disk.business(source)  # validate even when the source is already absent
        if kind == "memory":
            if not _memory_location(source, item_id):
                raise ValueError("只能清理该记忆的历史位置")
            paths.setdefault(source, [])
    # A newer job inherits all reachable paths from a prior interrupted move.
    # Persist the union before touching any business file. A retry can therefore
    # distinguish a partially published file from a genuine external edit.
    for path, data in files.items():
        paths[path] = sorted(set(paths.get(path, [])) | {digest(data)})
    setup(disk)
    state = {"kind": kind, "object_id": item_id, "revision": revision,
             "job_id": job["job_id"], "fingerprint": fingerprint, "paths": paths}
    for path in files:
        claim_path(disk, path, key)
    save(journal_path, state)
    edits = Changes(disk, job["job_id"], revision)
    _checkpoint("before_replace")
    if kind == "memory" and value and value.get("attachment") and value["attachment"].get("host_type")!="inline_text" and not value.get("parent_id"):
        from .media import publish_object
        storage=value["storage"] if value.get("media_layout") else "active"
        publish_object(disk,item_id,value["attachment"],primary is not None,storage)
        if value.get("media_layout"):
            publish_object(disk,item_id,value["attachment"],False,"active" if storage=="archived" else "archived")
    for path, data in files.items():
        edits.apply(path, data, paths[path])
    _checkpoint("after_replace")
    for path in sorted(paths.keys() - files.keys()):
        if not _is_history(path) and disk.business(path).exists():
            claim_path(disk, path, key)
            edits.apply(path, None, paths[path])
    if kind == "memory":
        refresh_indexes(disk, edits, item_id, primary, value)

    result = {**receipt, "result": "written", "relative_path": primary}
    conflicts = edits.conflict_directory()
    if conflicts:
        result.update(result="conflict", conflict_dir=conflicts)
    state["paths"] = {path: [digest(data)] for path, data in files.items()}
    state["receipt"] = result
    save(journal_path, state)
    _checkpoint("before_receipt")
    return result


def publish(job, snapshot, root):
    """Return a T02 receipt only after replacement, cleanup, and index publication."""
    revision = _revision(job["revision"])
    if revision != _revision(snapshot["revision"]):
        raise ValueError("任务与快照版本不同")
    job_id, item_id = job["job_id"], job["object_id"]
    if not all(isinstance(key, str) and key for key in (job_id, item_id)):
        raise ValueError("导出任务缺少稳定 ID")
    kind = normalize_kind(job["object_kind"])
    disk = RoleDisk(root, job["role_id"])
    receipt = {"job_id": job_id, "revision": revision, "result": "obsolete",
               "relative_path": None}
    if not snapshot["obsolete"] and snapshot["current_revision"] == revision:
        with disk.locked():
            receipt = _publish_locked(disk, job, snapshot, kind, item_id, revision, receipt)
    if "lease_token" in job:
        # A restarted publisher can lease the same job with a new token.
        receipt = {**receipt, "lease_token": job["lease_token"]}
    return receipt
