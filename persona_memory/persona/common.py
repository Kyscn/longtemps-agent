"""Shared transaction and clock primitives for pure persona planners."""
from copy import deepcopy
from datetime import datetime, timezone


class VersionConflict(ValueError):
    code = "conflict"


def instant(value):
    """Compare RFC 3339 instants in UTC, including around DST boundaries."""
    if isinstance(value, str):
        value = datetime.fromisoformat(value.replace("Z", "+00:00"))
    if not isinstance(value, datetime) or value.utcoffset() is None:
        raise ValueError("An RFC 3339 timestamp with time zone is required")
    return value.astimezone(timezone.utc)


EXPORT_KINDS = {
    "memories": "memory", "clarifications": "clarification", "profiles": "profile",
    "policies": "policy", "subconscious": "subconscious", "migrations": "migration",
}


class Plan:
    """Build one compare-and-swap against one role snapshot without mutating it."""

    def __init__(self, snapshot, op_id):
        if not isinstance(op_id, str) or not op_id.strip():
            raise ValueError("op_id is required")
        self.snapshot = snapshot
        self.op_id = op_id
        self.role = snapshot["role_id"]
        self.epoch = snapshot["epoch"]
        if not self.role or type(self.epoch) is not int or self.epoch < 0:
            raise ValueError("invalid role snapshot")
        self.writes = {}
        self.conditions = {}
        self.exports = {}

    def put(self, collection, key, value, *, export=True):
        old = self.snapshot.get(collection, {}).get(key)
        if not isinstance(key, str) or not key or not isinstance(value, dict):
            raise ValueError("invalid record")
        if value.get("role_id", self.role) != self.role or (
            old is not None and old.get("role_id", self.role) != self.role
        ):
            raise ValueError("record belongs to another role")
        previous = None if old is None else old["revision"]
        record = deepcopy(value)
        record.update(role_id=self.role, revision=(previous or 0) + 1)
        pair = (collection, key)
        self.conditions[pair] = {"collection": collection, "key": key, "revision": previous}
        self.writes[pair] = {
            "collection": collection, "key": key, "operation": "upsert", "value": record,
        }
        if export and collection in EXPORT_KINDS:
            self.exports[pair] = {"object_kind": EXPORT_KINDS[collection], "object_id": key}
        return record

    def finish(self, evidence_refs=()):
        return {
            "op_id": self.op_id, "expected_epoch": self.epoch,
            "preconditions": list(self.conditions.values()), "changes": list(self.writes.values()),
            "evidence_refs": list(dict.fromkeys(evidence_refs)), "export_keys": list(self.exports.values()),
        }
