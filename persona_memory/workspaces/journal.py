"""Local export bookkeeping. All calls run under the role's filesystem lock."""

from difflib import unified_diff
import json
import unicodedata

from .disk import atomic_write, digest, read_bytes_or_none
from .layout import INITIAL, KINDS


ACTIVE = "长期记忆/索引/活跃条目清单.md"
ARCHIVE = "存封记忆/索引/存封条目清单.md"


def encode(value):
    return (json.dumps(value, ensure_ascii=False, sort_keys=True, allow_nan=False,
                       separators=(",", ":")) + "\n").encode()


def load(path):
    data = read_bytes_or_none(path)
    return json.loads(data) if data is not None else {}


def save(path, value):
    atomic_write(path, encode(value))


def claim_path(disk, relative, owner):
    """Prevent two differently keyed records from acquiring one physical file."""
    folded = unicodedata.normalize("NFC", relative).casefold()
    path = disk.private("归属/" + digest(folded.encode()) + ".json")
    proposed = {"owner": owner, "path": relative}
    existing = load(path)
    if existing and existing != proposed:
        raise ValueError("多个记录的业务文件路径重合：" + relative)
    if not existing:
        save(path, proposed)


def _stamp(path):
    info = path.stat()
    return {"inode": info.st_ino, "mtime_ns": info.st_mtime_ns, "size": info.st_size}


def setup(disk):
    """Create the six areas, including the user-owned entry point, on first use."""
    marker = disk.private("目录版本")
    if marker.is_file():
        return
    directories = [
        "人设/初始设定", "人设/动态印象", "人设/当前版本", "人设/版本记录",
        "临时记忆/回合记录", "临时记忆/整理批次", "临时记忆/待澄清",
        "存封记忆/条目", "存封记忆/迁移记录",
        "潜意识/人设", "潜意识/整理记录", "潜意识/彩蛋会话",
        "最高意志/生效规则", "最高意志/待发布", "最高意志/版本记录", "最高意志/彩蛋可读",
    ]
    for tier in ("P0_重要", "P1_核心", "P2_日常/常规", "P2_日常/待存封"):
        directories.extend(f"长期记忆/{tier}/{kind}" for kind in KINDS.values())
    for relative in directories:
        disk.business(relative).mkdir(parents=True, exist_ok=True)
    # Exclusive creation also respects a user who has already started writing.
    initial = disk.business(INITIAL)
    try:
        initial.touch(exist_ok=False)
    except FileExistsError:
        pass
    else:
        save(disk.private("初始空白.json"), _stamp(initial))
    known = {}
    for relative in (ACTIVE, ARCHIVE):
        path = disk.business(relative)
        content = index_text(relative, {})
        if not path.exists():
            atomic_write(path, content)
        known[relative] = [digest(content)]
    # Re-running setup after a crash is safe: no business data has been published
    # before the initial marker is written.
    save(disk.private("清单.json"), {"rows": {}, "hashes": known})
    atomic_write(marker, b"1\n")


class Changes:
    """Back up an external edit before replacing or removing a managed file."""

    def __init__(self, disk, job_id, revision):
        self.disk = disk
        self.job_id = job_id
        self.revision = revision
        self.folder = "冲突/" + digest(encode([job_id, revision]))

    def record(self, relative, local, proposed):
        # Distinct edits to the same file between retries each retain their bytes.
        entry = self.folder + "/" + digest(encode([relative, digest(local), digest(proposed)]))
        before = local.decode("utf-8-sig", errors="replace").splitlines()
        after = proposed.decode("utf-8-sig", errors="replace").splitlines()
        diff = "\n".join(unified_diff(before, after, "外部改件", "本次导出", lineterm=""))
        atomic_write(self.disk.private(entry + "/外部改件"), local)
        atomic_write(self.disk.private(entry + "/本次导出"), proposed)
        atomic_write(self.disk.private(entry + "/差异.diff"), (diff + "\n").encode())
        save(self.disk.private(entry + "/说明.json"), {
            "job_id": self.job_id, "revision": self.revision, "relative_path": relative,
            "external_sha256": digest(local), "proposed_sha256": digest(proposed),
        })

    def apply(self, relative, proposed, known):
        path = self.disk.business(relative)
        local = read_bytes_or_none(path)
        if local == proposed:
            return
        if relative == INITIAL:
            placeholder = self.disk.private("初始空白.json")
            if local != b"" or _stamp(path) != load(placeholder):
                self.record(relative, local or b"", proposed or b"")
                return
        if local is not None and digest(local) not in known and relative != INITIAL:
            self.record(relative, local, proposed or b"")
        if proposed is None:
            if local is not None:
                path.unlink()
        else:
            atomic_write(path, proposed)

    def conflict_directory(self):
        path = self.disk.private(self.folder)
        if path.is_dir():
            return "/".join(("程序数据", self.disk.role.name, "文件发布", self.folder))
        return None


def index_text(relative, rows):
    active = relative == ACTIVE
    title = "活跃条目清单" if active else "存封条目清单"
    lines = [f"# {title}", "", "| 记忆 ID | 分数 | 角色内路径 |", "| --- | ---: | --- |"]
    for item_id, row in sorted(rows.items()):
        if row["path"].startswith("长期记忆/") == active:
            lines.append(f"| {item_id} | {row['display']} | {row['path']} |")
    return ("\n".join(lines) + "\n").encode()


def refresh_indexes(disk, edits, item_id, primary, value):
    path = disk.private("清单.json")
    catalog = load(path)
    rows, hashes = catalog["rows"], catalog["hashes"]
    if primary:
        score = value.get("score") or value.get("score_snapshot") or {}
        rows[item_id] = {"path": primary, "display": score.get("display", "")}
    else:
        rows.pop(item_id, None)
    contents = {index: index_text(index, rows) for index in (ACTIVE, ARCHIVE)}
    # Both the pre-crash file and our intended file are recognized on replay,
    # even when a different memory's job updates the same index first.
    for name, data in contents.items():
        hashes[name] = sorted(set(hashes[name]) | {digest(data)})
    save(path, catalog)
    for name, data in contents.items():
        edits.apply(name, data, hashes[name])
    catalog["hashes"] = {name: [digest(data)] for name, data in contents.items()}
    save(path, catalog)
