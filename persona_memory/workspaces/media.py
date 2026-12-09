"""Resolve admitted DSH objects and publish role-owned, verified attachment copies."""
import hashlib
import os
from pathlib import Path
import re
import tempfile

from .disk import _check_regular, safe_component


def object_path(ref):
    kind, digest = ref["host_type"], ref["sha256"]
    if not re.fullmatch("[0-9a-f]{64}", digest) or kind not in ("image", "file"):
        raise ValueError("附件标识无效")
    root = Path(os.environ.get("DSH_HOME") or Path.home()/".dsh") / "attachments/v1"
    if kind == "image":
        path = root / "objects" / digest[:2] / digest
    else:
        path = root / "files" / digest[:2] / digest / safe_component(ref["name"])
    _check_regular(path)
    return path


def relative_file(mid, ref, storage="active"):
    mid = safe_component(ref.get("parent_id") or mid)
    if not re.fullmatch(r"media-[0-9a-f]{24}", mid):
        raise ValueError("附件记忆无效")
    filename = safe_component(ref["name"])
    if ref["host_type"] == "image":
        ext = {"image/png":".png","image/jpeg":".jpg","image/gif":".gif","image/webp":".webp"}[ref["media_type"]]
        filename = str(Path(filename).with_suffix(ext))
    if ref.get("media_layout") and re.fullmatch(r"总览\.md|片段-\d+\.md|"+re.escape(mid)+r"\.md", filename,re.I):
        filename="原件-"+filename
    area="存封记忆" if storage=="archived" else "长期记忆"
    return f"{area}/附件/{mid}/{filename}"


def publish_object(disk, mid, ref, keep, storage="active"):
    target = disk.business(relative_file(mid, ref,storage))
    _check_regular(target)
    if not keep:
        if target.is_file():
            target.unlink()
        return
    if target.is_file():
        with target.open("rb") as local:
            verified = hashlib.file_digest(local,"sha256").hexdigest()
        if target.stat().st_size != ref["bytes"] or verified != ref["sha256"]:
            raise ValueError("角色目录的附件副本与原件不符")
        return
    alternate=disk.business(relative_file(mid,ref,"active" if storage=="archived" else "archived"))
    _check_regular(alternate)
    source = alternate if alternate.is_file() else object_path(ref)
    target.parent.mkdir(parents=True, exist_ok=True)
    _check_regular(target)
    tmp = None
    try:
        digest = hashlib.sha256()
        size = 0
        with source.open("rb") as raw, tempfile.NamedTemporaryFile(dir=target.parent, delete=False) as out:
            tmp = Path(out.name)
            for chunk in iter(lambda:raw.read(1024*1024), b""):
                digest.update(chunk)
                size += len(chunk)
                out.write(chunk)
        if size != ref["bytes"] or digest.hexdigest() != ref["sha256"]:
            raise ValueError("附件内容校验失败")
        os.replace(tmp, target)
    finally:
        if tmp:
            tmp.unlink(missing_ok=True)
