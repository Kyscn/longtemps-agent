"""Path-local serialization of short authority hand-offs and sidecar access."""
from contextlib import contextmanager
from functools import wraps
from contextvars import ContextVar

_budget = ContextVar("index_deadline",default=None)
_metrics = ContextVar("index_metrics",default=None)


def measure(key, amount=1):
    values=_metrics.get()
    if values is not None:
        values[key]=values.get(key,0)+amount


@contextmanager
def metrics(values):
    token=_metrics.set(values)
    try:
        yield
    finally:
        _metrics.reset(token)


@contextmanager
def timing(key):
    start=monotonic()
    try:
        yield
    finally:
        measure(key,(monotonic()-start)*1000)
from hashlib import sha256
import os
import sqlite3
import threading
from time import monotonic
from weakref import WeakValueDictionary

_registry = WeakValueDictionary()
_guard = threading.Lock()

if os.name == "nt":
    import ctypes
    from ctypes import wintypes as wt
    kernel = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel.CreateMutexW.argtypes = (wt.LPVOID, wt.BOOL, wt.LPCWSTR)
    kernel.CreateMutexW.restype = wt.HANDLE
    kernel.WaitForSingleObject.argtypes = (wt.HANDLE, wt.DWORD)
    kernel.WaitForSingleObject.restype = wt.DWORD
    for op in (kernel.ReleaseMutex, kernel.CloseHandle):
        op.argtypes = (wt.HANDLE,)
        op.restype = wt.BOOL


class Gate:
    def __init__(self, key, kind):
        self.kind=kind
        self.validated=None
        self.key = key
        self.lock = threading.Lock()
        self.owner = None

    @contextmanager
    def hold(self, timeout=3):
        ident = threading.get_ident()
        if self.owner == ident:
            raise RuntimeError("recursive authority gate")
        start=monotonic()
        deadline=min(start+timeout,_budget.get() or float("inf"))
        if not self.lock.acquire(timeout=max(0,deadline-start)):
            raise sqlite3.OperationalError("gate busy")
        self.owner = ident
        try:
            metric=("send" if self.kind=="send" else "side")+"_gate_wait_ms"
            if self.key is None:
                measure(metric,(monotonic()-start)*1000)
                yield
            elif os.name == "nt":
                name = "Local\\Longtemps-" + sha256(self.key.encode()).hexdigest()
                handle = kernel.CreateMutexW(None, False, name)
                if not handle:
                    raise ctypes.WinError(ctypes.get_last_error())
                try:
                    status = kernel.WaitForSingleObject(handle, max(0,int(1000*(deadline-monotonic()))))
                    if status == 258:
                        raise sqlite3.OperationalError("gate busy")
                    if status not in (0, 0x80):  # WAIT_OBJECT_0 or WAIT_ABANDONED
                        raise ctypes.WinError(ctypes.get_last_error())
                    try:
                        measure(metric,(monotonic()-start)*1000)
                        yield
                    finally:
                        if not kernel.ReleaseMutex(handle):
                            raise ctypes.WinError(ctypes.get_last_error())
                finally:
                    kernel.CloseHandle(handle)
            else:
                import fcntl
                with open(self.key + ".lock", "a+b") as file:
                    while True:
                        try:
                            fcntl.flock(file, fcntl.LOCK_EX | fcntl.LOCK_NB)
                            break
                        except BlockingIOError:
                            wait_retry(deadline)
                    measure(metric,(monotonic()-start)*1000)
                    yield
        finally:
            self.owner = None
            self.lock.release()


def gate(path, kind):
    if str(path) == ":memory:":
        return Gate(None,kind)
    key = os.path.normcase(os.path.realpath(str(path))) + "." + kind
    with _guard:
        return _registry.setdefault(key, Gate(key,kind))


def busy(error):
    return (getattr(error, "sqlite_errorcode", 0) & 255) in (sqlite3.SQLITE_BUSY, sqlite3.SQLITE_LOCKED) or str(error)=="gate busy"


def wait_retry(deadline):
    remaining = deadline-monotonic()
    if remaining <= 0:
        raise sqlite3.OperationalError("index contention deadline")
    threading.Event().wait(min(remaining, .01))


def retry_busy(fn):
    """Retry one database phase only, after unwinding all context managers."""
    @wraps(fn)
    def run(*args, **kwargs):
        # Borrowed ledger methods cannot unwind the outer RPC transaction.
        if args and getattr(getattr(args[0],"store",None),"borrowed_transaction",False):
            return fn(*args, **kwargs)
        if _budget.get() is not None:
            return fn(*args, **kwargs)
        deadline = monotonic()+1.5
        token=_budget.set(deadline)
        try:
            while True:
                try:
                    return fn(*args, **kwargs)
                except sqlite3.OperationalError as exc:
                    if not busy(exc):
                        raise
                    side=getattr(exc,"side_busy",False) or str(exc)=="gate busy"
                    measure("side_busy_retries" if side else "main_busy_retries")
                    wait_retry(deadline)
        finally:
            _budget.reset(token)
    return run


def checkpoint_until_clean(conn, deadline):
    if conn.in_transaction:
        raise RuntimeError("checkpoint in transaction")
    started=monotonic()
    previous = conn.execute("PRAGMA busy_timeout").fetchone()[0]
    conn.execute("PRAGMA busy_timeout=50")
    try:
        while True:
            try:
                if conn.execute("PRAGMA wal_checkpoint(TRUNCATE)").fetchone()[0] == 0:
                    return
            except sqlite3.OperationalError as exc:
                if not busy(exc):
                    raise
            wait_retry(deadline)
    finally:
        measure("checkpoint_ms",(monotonic()-started)*1000)
        conn.execute(f"PRAGMA busy_timeout={previous}")
