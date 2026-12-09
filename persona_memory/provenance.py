"""Project and session provenance supplied by the host, independently of model proposals."""

import ntpath
import posixpath
import re
from hashlib import sha256


def public_project(name):
    value = (name or "").strip()
    return value[:40] if value and value.casefold() not in {"default","default-workspace","default_workspace"} else None


def project_fields(project_id=None, project_name=None):
    """Normalize a host workspace path or preserve a case-sensitive opaque project ID."""
    if project_id is None or project_id == "":
        return {}
    if not isinstance(project_id, str) or len(project_id) > 32768 or any(ord(c) < 32 for c in project_id):
        raise ValueError("无效项目标识")
    key = project_id.strip()
    if not key:
        return {}
    if re.match(r"^[a-zA-Z]:[/\\]|^[/\\]{2}", key):
        original = ntpath.normpath(key)
        name = ntpath.basename(original) or original
        key = ntpath.normcase(original)
    elif key.startswith("/"):
        key = posixpath.normpath(key)
        name = posixpath.basename(key) or key
    else:
        name = key
    if project_name:
        if not isinstance(project_name, str) or any(ord(c) < 32 for c in project_name):
            raise ValueError("无效项目名称")
        name = project_name.strip() or name
    return {"project_id": key, "project_name": name[:256]}


def source_location(event):
    return {k: event[k] for k in ("session_id", "project_id", "project_name") if event.get(k)}


def worker_project(location):
    """A local workspace path need not travel to the model to distinguish two projects."""
    project = location.get("project_id") if isinstance(location, dict) else None
    if not project:
        return {}
    return {"project_key":sha256(project.encode("utf-8")).hexdigest()[:16],
            "project_name":location.get("project_name") or project_fields(project)["project_name"]}


def _locations(memory):
    first = memory.get("source")
    if isinstance(first, dict):
        yield first
    yield from memory.get("source_contexts", ())


def add_source_locations(memory, events):
    """Retain all sessions that provided evidence for the *current* assertion."""
    base = memory.get("source") or {}
    key = lambda loc: (loc.get("session_id"), loc.get("project_id"))
    seen = {key(base)}
    locations = []
    for event in (*memory.get("source_contexts", ()), *events):
        loc = source_location(event)
        if loc.get("session_id") and key(loc) not in seen:
            locations.append(loc)
            seen.add(key(loc))
    if locations:
        memory["source_contexts"] = locations


def project_visible(memory, project_id):
    """Explicit project scope requires a current project with witnessed provenance."""
    if memory.get("scope") != "project":
        return True
    return bool(project_id) and any(
        project_fields(loc.get("project_id")).get("project_id") == project_id
        for loc in _locations(memory) if isinstance(loc, dict) and loc.get("project_id")
    )


def source_scope(memory, ctx):
    locations = list(_locations(memory))
    session = ctx.get("session_id")
    if session and any(loc.get("session_id") == session for loc in locations):
        return "same_session", 2
    project = project_fields(ctx.get("project_id")).get("project_id")
    projects = {project_fields(loc["project_id"])["project_id"] for loc in locations if loc.get("project_id")}
    if project and project in projects:
        return "same_project", 1
    return ("other_project" if project and projects else "unknown"), 0
