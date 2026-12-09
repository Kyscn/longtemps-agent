"""Filesystem primitives shared by the six-area publisher."""

from __future__ import annotations

import errno
import hashlib
import os
import re
import stat
import tempfile
import time
from contextlib import contextmanager
from contextvars import ContextVar
from pathlib import Path
from uuid import uuid4


_DOS_DEVICES = {"AUX", "CON", "CONIN$", "CONOUT$", "NUL", "PRN"}
_DOS_DEVICES.update(prefix + n for prefix in ("COM", "LPT") for n in "123456789¹²³")
_ILLEGAL = frozenset('<>:"/\\|?*')
_LOCKED_ROLE = ContextVar("workspace_locked_role", default=None)


def safe_component(value: str) -> str:
    """Validate one portable filename or directory name, keeping its exact spelling."""
    if not isinstance(value, str) or not value or value.endswith((" ", ".")):
        raise ValueError(f"Invalid workspace name: {value!r}")
    if any(char in _ILLEGAL or ord(char) < 32 for char in value):
        raise ValueError(f"Invalid workspace name: {value!r}")
    if value.partition(".")[0].rstrip(" ").upper() in _DOS_DEVICES:
        raise ValueError(f"Reserved workspace name: {value!r}")
    return value


def _check_chain(path: Path) -> None:
    """Reject even dangling links and Windows junctions at any existing component."""
    for entry in (*reversed(path.parents), path):
        try:
            info = entry.lstat()
        except FileNotFoundError:
            break
        if stat.S_ISLNK(info.st_mode) or (
            getattr(info, "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT
        ):
            raise ValueError(f"Linked workspace path: {entry}")


def _subpath(base: Path, relative: str | Path) -> Path:
    raw = relative.as_posix() if isinstance(relative, Path) else relative
    if not isinstance(raw, str):
        raise ValueError("Workspace path must be a relative string or Path")
    result = base.joinpath(*(safe_component(part) for part in raw.split("/")))
    _check_chain(result)
    return result


def _ensure_directory(path: Path) -> None:
    _check_chain(path)
    path.mkdir(parents=True, exist_ok=True)
    _check_chain(path)


def _check_regular(path: Path) -> None:
    _check_chain(path)
    try:
        info = path.lstat()
    except FileNotFoundError:
        return
    if not stat.S_ISREG(info.st_mode):
        raise ValueError(f"Expected regular file: {path}")


class RoleDisk:
    """Role files and private publishing state below the supplied runtime root."""

    def __init__(self, root: str | Path, role_id: str):
        root = Path(os.path.abspath(root))
        role_id = safe_component(role_id)
        self.role = _subpath(root, f"角色资料/{role_id}")
        self.state = _subpath(root, f"程序数据/{role_id}/文件发布")
        self._check_role_spelling()

    def _check_role_spelling(self) -> None:
        # NTFS normally maps case variants (and short-name aliases) to one directory.
        if os.name == "nt":
            for directory in (self.role, self.state.parent):
                if directory.exists() and directory.resolve(strict=True).name != directory.name:
                    raise ValueError(f"Role ID does not match existing directory: {directory.name}")

    def business(self, relative: str | Path) -> Path:
        return _subpath(self.role, relative)

    def private(self, relative: str | Path) -> Path:
        return _subpath(self.state, relative)

    @contextmanager
    def locked(self):
        """Hold an OS lock for this role until close (also released on process exit)."""
        self._check_role_spelling()
        _ensure_directory(self.state)
        self._check_role_spelling()
        lock = self.private("publisher.lock")
        _check_regular(lock)
        with lock.open("a+b", buffering=0) as stream:
            if os.name == "nt":
                import msvcrt

                stream.seek(0)
                while True:
                    try:
                        # A lock may extend beyond EOF, including on an empty lock file.
                        msvcrt.locking(stream.fileno(), msvcrt.LK_NBLCK, 1)
                        break
                    except OSError as exc:
                        if exc.errno not in {errno.EACCES, errno.EAGAIN, errno.EDEADLK}:
                            raise
                        time.sleep(0.05)
            else:
                import fcntl

                fcntl.flock(stream, fcntl.LOCK_EX)
            # Closing the handle releases the lock. Keep its directory entry: waiters
            # and the next publisher must continue to address the same file.
            _recover_temporaries(self)
            token = _LOCKED_ROLE.set(self)
            try:
                yield
            finally:
                _LOCKED_ROLE.reset(token)


def digest(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def read_bytes_or_none(path: Path) -> bytes | None:
    _check_regular(path)
    try:
        return path.read_bytes()
    except FileNotFoundError:
        return None


def _replace(source: Path, dest: Path) -> None:
    # Virus scanners and editor previews can briefly deny sharing on Windows.
    for attempt in range(5):
        try:
            os.replace(source, dest)
            return
        except PermissionError as exc:
            if os.name != "nt" or getattr(exc, "winerror", None) not in {5, 32, 33} or attempt == 4:
                raise
            time.sleep(0.025 * (2 ** attempt))


def _recover_temporaries(disk: RoleDisk) -> None:
    # A crashed job may be superseded by one targeting a different directory. Visit
    # this role's receipts on lock acquisition even when none of the paths recur.
    receipts = disk.private("暂存登记")
    for marker in receipts.glob("*.stage"):
        match = re.fullmatch(r"([0-9a-f]{64})\.([0-9a-f]{32})\.([0-9a-f]{64})\.stage", marker.name)
        if not match:
            continue
        try:
            descriptor = read_bytes_or_none(marker)
            if not descriptor or digest(descriptor) != match[1]:
                continue
            area, relative = descriptor.decode("utf-8").split("/", 1)
            if area == "business":
                target = disk.business(relative)
            elif area == "private":
                target = disk.private(relative)
            else:
                continue
            staged = target.with_name(f".t06-{match[2]}.tmp")
            saved = read_bytes_or_none(staged)
        except ValueError:
            # A damaged marker cannot authorize a path or a redirect.
            continue
        if saved is not None and digest(saved) == match[3]:
            staged.unlink()
        # Different bytes may have come from an editor. Leave those in place.
        # If the replace already succeeded, only the marker remains.
        marker.unlink()


def _temporary_for(path: Path, data: bytes):
    disk = _LOCKED_ROLE.get()
    if disk is None:
        stream = tempfile.NamedTemporaryFile(mode="wb", dir=path.parent, prefix=".t06-",
                                             suffix=".tmp", delete=False)
        return stream, Path(stream.name), None

    if path.is_relative_to(disk.role):
        descriptor = "business/" + path.relative_to(disk.role).as_posix()
    elif path.is_relative_to(disk.state):
        descriptor = "private/" + path.relative_to(disk.state).as_posix()
    else:
        raise ValueError(f"Write outside locked workspace: {path}")
    encoded = descriptor.encode("utf-8")
    receipts = disk.private("暂存登记")
    _ensure_directory(receipts)
    nonce = uuid4().hex
    marker = receipts / f"{digest(encoded)}.{nonce}.{digest(data)}.stage"
    staged = path.with_name(f".t06-{nonce}.tmp")
    # Record the validated destination before creating a disposable sibling file.
    with marker.open("xb") as receipt:
        receipt.write(encoded)
    try:
        stream = staged.open("xb")
    except BaseException:
        marker.unlink()
        raise
    return stream, staged, marker


def atomic_write(path: Path, data: bytes) -> None:
    """Flush a complete sibling file, replace the target, and discard failed attempts."""
    _ensure_directory(path.parent)
    _check_regular(path)
    stream, temporary, marker = _temporary_for(path, data)
    try:
        with stream:
            stream.write(data)
            stream.flush()
            os.fsync(stream.fileno())
        _check_regular(path)
        _replace(temporary, path)
        if os.name != "nt":
            parent_fd = os.open(path.parent, os.O_RDONLY)
            try:
                os.fsync(parent_fd)
            finally:
                os.close(parent_fd)
    finally:
        temporary.unlink(missing_ok=True)
        if marker is not None:
            marker.unlink()
