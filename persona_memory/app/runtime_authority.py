"""Request-local leases. Only process startup can select managed mode."""
import json
import os
import time
from contextlib import contextmanager
from contextvars import ContextVar
from hashlib import sha256
from pathlib import Path

_current = ContextVar("runtime_lease", default=None)


def _key(*parts):
    return sha256(json.dumps(parts, ensure_ascii=False, separators=(",", ":")).encode()).hexdigest()


class RuntimeDenied(PermissionError):
    """A missing or expired host lease, distinct from a deleted role."""


def _retryable_read_error(exc):
    if os.name != "nt":
        return False
    if isinstance(exc, (FileNotFoundError, RuntimeDenied)):
        return False
    winerror = getattr(exc, "winerror", None)
    if winerror is not None:
        return winerror in (5, 32, 33)
    return isinstance(exc, PermissionError)


def _read_authority(path: Path):
    delays = (0.002, 0.004, 0.008)
    deadline = None
    for attempt in range(len(delays) + 1):
        try:
            return path.read_text("utf8")
        except OSError as exc:
            if attempt == len(delays) or not _retryable_read_error(exc):
                raise
            if deadline is None:
                deadline = time.monotonic() + 0.020
            delay = delays[attempt]
            if time.monotonic() + delay >= deadline:
                raise
            time.sleep(delay)
            if time.monotonic() >= deadline:
                raise


def check():
    lease = _current.get()
    if lease:
        lease.validate()


def protect_write(db):
    check()
    lease = _current.get()
    if lease and "governance" in lease.c and (not lease.method.startswith("ledger.") or lease.method=="ledger.append_annotation"):
        from ..store.source_governance import version
        if version(db,lease.c["role_id"]) != lease.c["governance"]:
            raise PermissionError("source permission changed")


def external_enabled():
    lease = _current.get()
    return lease is None or lease.external


def recall_backend():
    lease = _current.get()
    return lease.backend if lease else None


def generation():
    lease = _current.get()
    return lease.identity if lease else None


class Lease:
    def __init__(self, path, runtime, context, method):
        self.path, self.runtime, self.c, self.method = path, runtime, context, method
        self.identity = json.dumps(context.get("runtime"), sort_keys=True)

    def validate(self):
        try:
            doc = json.loads(_read_authority(Path(self.path)))
            self.backend = doc.get("recall_backend", "ledger")
            if self.backend not in ("ledger", "legacy"):
                raise ValueError()
            c = self.c
            role, session, turn = (c[k] for k in ("role_id","session_id","turn_id"))
            policy = doc["roles"].get(_key(role))
            audience = doc["sessions"].get(_key(role,session))
            current = doc["turns"].get(_key(role,session,turn))
            if not self.runtime or doc["runtime_id"] != self.runtime:
                raise ValueError()
            expected = dict(runtime_id=self.runtime, global_generation=doc["global_generation"],
                            role_generation=policy["role_generation"] if policy is not None else 0,
                            session_generation=audience["session_generation"] if audience is not None else 0,
                            turn_generation=current["turn_generation"] if current is not None else 0)
            if (self.identity != json.dumps(expected, sort_keys=True) or
                    any(type(v) is not int or v < 0 for k,v in expected.items() if k!="runtime_id")):
                raise ValueError()
            if self.method == "role.manage":
                return
            if (doc["enabled"] is not True or doc["privacyMode"] is not False or
                    type(policy["localOnlyMode"]) is not bool or type(policy["autoConsolidate"]) is not bool):
                raise ValueError()
            self.external = policy.get("allowHostTools") is True and not policy["localOnlyMode"]
            for state in (audience,current):
                if state is not None and (state["audience_context"]!="private" or state["local_judgment"]!="ok"):
                    if self.method not in ("ledger.privacy","ledger.ingest_turn") or (
                            c.get("audience_context")=="private" and c.get("local_judgment")=="ok"):
                        raise ValueError()
            manual = c.get("manual") is True
            if manual and (not c.get("manual_ticket") or doc.get("manual",{}).get(_key(role,session,turn))!=c["manual_ticket"]):
                raise ValueError()
            if not policy["autoConsolidate"] and not manual and (
                    self.method.startswith("job.") or self.method in ("maintenance.run","emotion.settle","ledger.append_annotation")):
                raise ValueError()
        except (OSError,ValueError,KeyError,TypeError,AttributeError) as exc:
            raise RuntimeDenied("authorization expired") from exc


@contextmanager
def bind(context, method):
    path, runtime = os.getenv("LONGTEMPS_AUTH_FILE"), os.getenv("LONGTEMPS_RUNTIME")
    lease = Lease(path,runtime,context,method) if path is not None or runtime is not None else None
    token = _current.set(lease)
    try:
        check()
        yield
        check()
    finally:
        _current.reset(token)

def watch(service):
    """Process notifications independently of an occupied RPC thread.

    The watcher is only for eviction. Send and commit always read the file
    synchronously, so a delayed notification cannot authorize a stale result.
    """
    import threading
    path=Path(os.environ["LONGTEMPS_AUTH_FILE"])
    stop=threading.Event()

    def monitor():
        previous=None
        while not stop.wait(.05):
            try:
                stat=path.stat()
                stamp=(stat.st_mtime_ns,stat.st_size,stat.st_ino)
                if stamp==previous:
                    continue
                doc=json.loads(path.read_text("utf8"))
                previous=stamp
            except (OSError,ValueError):
                previous=doc=None
            with service.lock:
                if service._closed:
                    break
                for (role,sid),(identity,_) in list(service._cache_authority.items()):
                    try:
                        ticket=json.loads(identity)
                        if (doc["runtime_id"]==ticket["runtime_id"]
                                and doc["enabled"] is True and doc["privacyMode"] is False
                                and doc["global_generation"]==ticket["global_generation"]
                                and doc["roles"][_key(role)]["role_generation"]==ticket["role_generation"]
                                and doc["sessions"].get(_key(role,sid),{}).get("session_generation",0)
                                ==ticket["session_generation"]):
                            continue
                    except (ValueError,KeyError,TypeError,AttributeError):
                        pass
                    service._evict_session(role,sid)
                    service._cache_authority.pop((role,sid),None)
                    service.store._visibility_cache.clear()
                    service.store._governed.clear()
    threading.Thread(target=monitor,name="authority-eviction",daemon=True).start()
    return stop
