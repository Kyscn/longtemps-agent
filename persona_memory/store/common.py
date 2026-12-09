import json
from datetime import datetime


class StoreError(ValueError):
    def __init__(self, code, message):
        super().__init__(message)
        self.code = code


def require(condition, message, code="invalid_input"):
    if not condition:
        raise StoreError(code, message)


def string(value, name):
    require(isinstance(value, str) and value.strip() and "\x00" not in value,
            f"无效字段 {name}")
    return value


def timestamp(value):
    try:
        dt = value if isinstance(value, datetime) else datetime.fromisoformat(str(value))
        require(dt.tzinfo is not None, "时间必须包含时区")
        return dt
    except (TypeError, ValueError) as exc:
        raise StoreError("invalid_input", "时间必须是带时区的 ISO 日期时间") from exc


def dump(value):
    try:
        return json.dumps(value, ensure_ascii=False, allow_nan=False,
                          sort_keys=True, separators=(",", ":"))
    except (ValueError, TypeError) as exc:
        raise StoreError("invalid_input", "变更必须可编码为 JSON") from exc


COLLECTIONS = {
    "memories", "evidence", "turns", "batches", "clarifications", "profiles",
    "policies", "bindings", "grants", "migrations", "subconscious", "egg_turns", "associations", "worknotes",
    "followups","feedback"
}
EXPORT_COLLECTION = {
    "memory": "memories", "turn": "turns", "batch": "batches",
    "clarification": "clarifications", "profile": "profiles", "policy": "policies",
    "migration": "migrations", "subconscious": "subconscious", "egg_turn": "egg_turns", "association": "associations",
    "worknote":"worknotes"
}
EXPORT_COLLECTION.update({value: value for value in EXPORT_COLLECTION.values()})


def texts(items):
    if isinstance(items, str):
        items = [items]
    return [x.strip().casefold() for x in (items or []) if isinstance(x, str) and x.strip()]
