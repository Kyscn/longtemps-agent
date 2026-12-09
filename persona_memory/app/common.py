import hashlib
import json
import re
from datetime import datetime, timezone


class Problem(Exception):
    def __init__(self, code, message):
        self.code = code
        super().__init__(message)


def digest(value):
    encoded = json.dumps(value, sort_keys=True, ensure_ascii=False,
                         separators=(",", ":"), allow_nan=False).encode("utf-8")
    return hashlib.sha256(encoded).hexdigest()


def stable_id(prefix, *parts):
    return prefix + "-" + digest(parts)[:24]


def instant(value):
    result = datetime.fromisoformat(value) if isinstance(value, str) else value
    if not isinstance(result, datetime) or result.utcoffset() is None:
        raise ValueError("时间需要带时区")
    return result


def utcnow():
    return datetime.now(timezone.utc)


def require(condition, message, code="invalid_input"):
    if not condition:
        raise Problem(code, message)


def safe_component(value):
    return (isinstance(value, str) and len(value) <= 128 and
            re.fullmatch(r"[\w.\-]+", value) and value not in (".", "..")
            and not value.endswith(".") and
            value.split(".")[0].upper() not in
            {"CON","PRN","AUX","NUL",*(f"COM{i}" for i in range(1,10)),
             *(f"LPT{i}" for i in range(1,10))})


def change(collection, key, value):
    return {"collection": collection, "key": key, "operation": "upsert", "value": value}


def public_job(job):
    from .worker_files import may_use_files
    keys = ("job_id", "role_id", "expected_epoch", "purpose", "profile_kind", "source_refs",
            "messages", "output_kind", "public_answer", "public_answers", "private_markers",
            "public_facts", "public_answer_candidates", "egg_session_id", "request_inputs")
    result = {k: job[k] for k in keys if k in job}
    if may_use_files(job):
        result["work_files"] = True
    return result


DEFAULT_POLICY = {
    "policy_version": "default-v1", "variant": "pure_decay", "directions": {},
    "half_lives": {"event": 45, "preference": 240, "fact": 365, "agreement": 365},
    "recent_protection_days": 30, "restore_protection_days": 7,
    "high_water": 1000, "low_water": 900, "max_moves": 50,
}
