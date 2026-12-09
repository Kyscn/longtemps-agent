"""六区的纯路径契约和 UTF-8 文件序列化；仅使用已提交的快照。"""

import json
import re
from datetime import date, datetime

from .disk import safe_component


KINDS = {"fact": "事实", "preference": "偏好", "agreement": "约定", "event": "经历"}
INITIAL = "人设/初始设定/初始人设.md"
SHORT = "人设/当前版本/短人设.md"
AGREEMENTS = "人设/动态印象/交流约定.md"
HABITS = "人设/动态印象/相处习惯.md"
GROWTH = "最高意志/生效规则/成长规则.yaml"
TOPICS = "最高意志/生效规则/主题词表.yaml"
PRINCIPLES = "最高意志/彩蛋可读/原则摘要.md"
RETIRED = {"superseded", "revoked", "expired", "retired"}
_ALIASES = {
    "initial": "initial_profile", "memories": "memory", "turns": "turn",
    "batches": "batch", "clarifications": "clarification", "profiles": "profile",
    "policies": "policy", "migrations": "migration", "egg_turns": "egg_turn", "associations": "association",
    "worknotes":"worknote",
}
_OBJECT_KINDS = set(_ALIASES.values()) | {"subconscious", "egg_summary"}


def normalize_kind(kind):
    kind = _ALIASES.get(kind, kind)
    if kind not in _OBJECT_KINDS:
        raise ValueError(f"不支持导出的记录种类 {kind!r}")
    return kind


def _month(value):
    if not isinstance(value, str):
        raise ValueError("导出缺少业务日期")
    if re.fullmatch(r"\d{4}-\d{2}", value):
        parsed = date.fromisoformat(value + "-01")
    elif len(value) == 10:
        parsed = date.fromisoformat(value)
    else:
        stamp = datetime.fromisoformat(value.replace("Z", "+00:00"))
        if stamp.utcoffset() is None:
            raise ValueError("业务时间需要时区")
        parsed = stamp.date()
    return parsed.isoformat()[:7]


def _get(value, *names):
    return next((value[k] for k in names if value.get(k) is not None), None)


def _record_name(value, field, object_id):
    # A session-scoped database key may be "s007/b0004" or "s007/r000012".
    key = value.get(field)
    if key is None:
        parts = object_id.split("/")
        if len(parts) > 2 or (len(parts) == 2 and parts[0] != value.get("session_id")):
            raise ValueError("对象 ID 与会话不符")
        key = parts[-1]
    return safe_component(key)


def _turn_name(value, object_id):
    turn = _get(value, "turn", "turn_number", "turn_no", "turn_id")
    if turn is None:
        turn = _record_name(value, "turn_id", object_id)
    token = str(turn)
    if "/" in token:
        parts = token.split("/")
        if len(parts) != 2 or parts[0] != value.get("session_id"):
            raise ValueError("回合 ID 与会话不符")
        token = parts[-1]
    if re.fullmatch(r"r?[0-9]+", token):
        return f"r{int(token.removeprefix('r')):06d}"
    # Some hosts issue opaque stable turn IDs.
    return safe_component(token)


def _version(value, field, prefix, fallback):
    version = _get(value, field, "version")
    if version is None:
        version = fallback
    if isinstance(version, int) or (isinstance(version, str) and version.isdecimal()):
        version = f"{prefix}{int(version):04d}"
    return safe_component(version)


def _memory_path(object_id, value):
    memory_id = safe_component(object_id)
    if value.get("memory_id", memory_id) != memory_id:
        raise ValueError("快照与任务的记忆 ID 不同")
    try:
        category = KINDS[value["kind"]]
    except KeyError as err:
        raise ValueError("记忆缺少支持的类型") from err
    if value.get("media_layout") and value.get("attachment"):
        group=safe_component(value.get("group_id"))
        part=value.get("part_index",0)
        if not re.fullmatch(r"media-[0-9a-f]{24}",group) or memory_id!=(f"{group}-p{part:02d}" if part else group):
            raise ValueError("附件分片标识不匹配")
        name=f"片段-{part:02d}" if part else "总览" if value.get("chunk_ids") else group
        area="存封记忆" if value["storage"]=="archived" else "长期记忆"
        return f"{area}/附件/{group}/{name}.md"
    if value.get("storage") == "archived":
        month = _month(_get(value, "archived_at", "archive_month"))
        return f"存封记忆/条目/{month}/{category}/{memory_id}.md"
    if value.get("storage") != "active":
        raise ValueError("记忆缺少有效归属")
    score = _get(value, "score", "score_snapshot") or {}
    tier = score.get("tier")
    if tier == "P2" and isinstance(score.get("archive_candidate"), bool):
        directory = "P2_日常/待存封" if score["archive_candidate"] else "P2_日常/常规"
    elif tier in ("P0", "P1"):
        directory = {"P0": "P0_重要", "P1": "P1_核心"}[tier]
    else:
        raise ValueError("活跃记忆缺少已提交的 tier 或 P2 archive_candidate")
    return f"长期记忆/{directory}/{category}/{memory_id}.md"


def _egg_dir(value):
    session = safe_component(_get(value, "egg_session_id", "session_id"))
    return f"潜意识/彩蛋会话/{session}"


def relative_path(object_kind, object_id, value):
    """T02 对旧值和新值分别调用。None 表示该对象没有当前业务文件。"""
    kind = normalize_kind(object_kind)
    if value is None or value.get("retired") is True or value.get("status") == "revoked":
        return None
    if kind in ("profile", "policy") and value.get("status") in RETIRED:
        return None
    if kind == "memory":
        return None if value.get("status") in RETIRED or value.get("attachment_hidden") else _memory_path(object_id, value)
    if kind == "initial_profile":
        return INITIAL
    if kind == "worknote":
        from persona_memory.app.worker_files import export_path, working_path
        working_path(value["path"])
        return export_path(value) if value["visible"] else None
    if kind == "association":
        from persona_memory.associations import published_groups
        if not published_groups(value):
            return None
        filename = "关联记忆" if value["user_id"]=="local-user" else safe_component(object_id)
        return f"长期记忆/关联记忆/{filename}.md"
    if kind == "migration":
        month = _month(_get(value, "moved_at", "at"))
        return f"存封记忆/迁移记录/{month}/{safe_component(object_id)}.json"
    if kind in ("turn", "egg_turn"):
        filename = _turn_name(value, object_id) + ".md"
        if kind == "egg_turn":
            if value.get("origin", "egg") != "egg":
                raise ValueError("彩蛋回合来源错误")
            return f"{_egg_dir(value)}/回合记录/{filename}"
        if value.get("origin", "main") != "main":
            raise ValueError("主线目录仅接收主线回合")
        session = safe_component(value.get("session_id"))
        month = _month(_get(value, "completed_at", "at"))
        return f"临时记忆/回合记录/{session}/{month}/{filename}"
    if kind in ("batch", "clarification"):
        session = safe_component(value.get("session_id"))
        directory, field = (("整理批次", "batch_id") if kind == "batch"
                            else ("待澄清", "clarification_id"))
        name = _record_name(value, field, object_id)
        return f"临时记忆/{directory}/{session}/{name}.json"
    state = _get(value, "state", "status")
    if kind == "profile":
        if state in ("historical", "history") or re.fullmatch(r"p[0-9]+", object_id):
            ver = _version(value, "profile_version", "p", object_id)
            return f"人设/版本记录/{ver}.md"
        return SHORT
    if kind == "policy":
        version = _version(value, "policy_version", "v", object_id)
        if state in ("pending", "draft"):
            return f"最高意志/待发布/{version}.yaml"
        if state in ("historical", "history"):
            return f"最高意志/版本记录/{version}.yaml"
        return GROWTH
    subtype = _get(value, "subtype", "record_kind", "kind") or object_id
    if kind == "egg_summary" or subtype == "egg_summary":
        return f"{_egg_dir(value)}/会话摘要.md"
    if subtype in ("profile", "persona", "subconscious_profile", "current"):
        return "潜意识/人设/潜意识人设.md"
    if subtype in ("reflection", "note", "consolidation") or "batch_id" in value:
        month = _month(_get(value, "at", "completed_at", "created_at"))
        session = safe_component(value.get("session_id"))
        batch = safe_component(value.get("batch_id"))
        return f"潜意识/整理记录/{month}/{session}-{batch}.md"
    raise ValueError(f"无法确定潜意识记录类别 {subtype!r}")


def _json(value, pretty=False):
    return json.dumps(value, ensure_ascii=False, allow_nan=False,
                      sort_keys=True, indent=2 if pretty else None)


def _yaml_fields(data):
    # JSON flow values are YAML 1.2 values too. Quoting protects arbitrary
    # user text, dates, and embedded line breaks without a third-party parser.
    lines = []
    for key, value in data.items():
        name = key if re.fullmatch(r"[A-Za-z_]\w*", key) else _json(key)
        lines.append(f"{name}: {_json(value)}")
    return "\n".join(lines) + "\n"


def _md(meta, body):
    if not isinstance(body, str):
        raise ValueError("Markdown 正文须为文本")
    return ("---\n" + _yaml_fields(meta) + "---\n" + body.rstrip("\n") + "\n").encode()


def _sentences(items):
    if isinstance(items, str):
        return items
    if not isinstance(items, list):
        raise ValueError("动态印象应为句子列表")
    lines = []
    for item in items:
        if isinstance(item, dict):
            if item.get("status") in RETIRED:
                continue
            item = item.get("text")
        if not isinstance(item, str):
            raise ValueError("动态印象缺少句子文本")
        lines.append(item)
    return "\n".join(lines)


def _profile_files(value, revision, meta, relative):
    version = _version(value, "profile_version", "p", revision)
    short = _get(value, "text", "short_text")
    entries = value.get("entries", [])
    agreements = value.get("agreements", [e for e in entries if e.get("scope") == "every_turn"])
    habits = value.get("habits", [e for e in entries if e.get("scope") == "habit"])
    if short is None:
        short = "\n".join(filter(None, (_sentences(agreements), _sentences(habits))))
    files = {}
    # T05 enqueues both its "current" record and a separate history object.
    # Simpler snapshots can publish their history with the current record.
    if relative != SHORT or not value.get("history_separately_exported"):
        history_path = f"人设/版本记录/{version}.md" if relative == SHORT else relative
        history_meta = {k: v for k, v in value.items() if k not in ("text", "short_text")}
        files[history_path] = _md({**history_meta, **meta, "profile_version": version}, short)
    if relative == SHORT:
        files[SHORT] = _md({**meta, "profile_version": version}, short)
        files[AGREEMENTS] = _md(meta, _sentences(agreements))
        files[HABITS] = _md(meta, _sentences(habits))
        checked=[e for e in habits if isinstance(e,dict) and e.get("growth_review")]
        if checked:
            lines=["# 生效中的人设变更依据",""]
            for e in checked:
                review=e["growth_review"]
                lines.extend([f"- {review['category']} · {e['text']}",
                              f"  {review['turns']} 次独立反馈，覆盖 {review['days']} 天。已核对矛盾与手稿边界。",
                              "  来源："+ "、".join(e["source_refs"])])
            files["人设/动态印象/变更依据.md"]=_md(meta,"\n".join(lines))
    return files


def _policy_files(value, revision, meta, relative):
    data = _yaml_fields({**value, **meta}).encode()
    files = {relative: data}
    if relative != GROWTH:
        return files
    version = _version(value, "policy_version", "v", revision)
    if not value.get("history_separately_exported"):
        files[f"最高意志/版本记录/{version}.yaml"] = data
    catalog = _get(value, "topic_catalog", "topic_table", "topics")
    if not isinstance(catalog, dict):
        catalog = {"topics": [] if catalog is None else catalog}
    files[TOPICS] = _yaml_fields({**catalog, **meta}).encode()
    summary = value.get("principle_summary", "")
    files[PRINCIPLES] = _md(meta, summary)
    return files


def render_files(kind, object_id, value, revision, role_id, relative, old_relative):
    """Return managed paths and bytes. The caller journals replacements/cleanup."""
    kind = normalize_kind(kind)
    expected = relative_path(kind, object_id, value)
    if relative != expected:
        raise ValueError(f"任务路径与快照不符，预期 {expected!r}")
    if relative is None:
        return {}
    meta = {"role_id": role_id, "revision": revision}
    if kind == "initial_profile":
        return {relative: value["text"].encode("utf-8")}
    if kind == "worknote":
        lines = []
        for entry in value["visible"]:
            lines += [entry["text"], "来源 "+entry["ref"]+" · "+entry["memory_id"], ""]
        return {relative:_md({**meta,"job_id":value["job_id"],"updated_at":value["updated_at"]},"\n".join(lines))}
    if kind == "association":
        from persona_memory.associations import published_groups
        rows = ["# 关联记忆", "", "按共同对象整理。每项保留原发言的来源，评价对应当次经历。"]
        for name, group in sorted(published_groups(value).items()):
            rows.extend(["", "## " + name])
            for n in group["members"]:
                rows += ["", n["detail"], f"- 来源项目：{n['project'] or '未登记'}；会话：{n['session']}",
                         f"- 发言时间：{n['at']}；记忆：{n['memory_id']}；证据：{n['ref']}"]
                if n.get("event_date"):
                    rows.append("- 事情日期：" + str(n["event_date"]))
                if n.get("valid_from") or n.get("valid_to"):
                    rows.append(f"- 有效期：{n.get('valid_from') or '未指定'} 至 {n.get('valid_to') or '未指定'}")
                if n.get("anchor_ref"):
                    rows.append("- 指代所依据的已命名记录：" + n["anchor_ref"])
        return {relative:_md(meta,"\n".join(rows))}
    if kind == "profile":
        return _profile_files(value, revision, meta, relative)
    if kind == "policy":
        return _policy_files(value, revision, meta, relative)
    if kind in ("migration", "batch", "clarification"):
        content = _json({**value, **meta}, pretty=True) + "\n"
        return {relative: content.encode()}
    if kind == "memory":
        data = {k: v for k, v in value.items() if k not in ("score", "body")}
        data.update(meta, memory_id=object_id)
        score = _get(value, "score", "score_snapshot")
        if score is not None:
            data["score_snapshot"] = score
            if "affinity" in score:
                data["affinity"] = score["affinity"]
            if "base" in score:
                data["base_score"] = score["base"]
        if value["storage"] == "archived" and old_relative and old_relative != relative:
            data.setdefault("original_relative_path", old_relative)
        body = value["body"]
        if value.get("attachment") and value["attachment"].get("host_type")!="inline_text":
            import posixpath
            from urllib.parse import quote
            from .media import relative_file
            target = relative_file(object_id, value["attachment"],value["storage"] if value.get("media_layout") else "active")
            link = quote(posixpath.relpath(target, posixpath.dirname(relative)), safe="/.")
            body += f"\n\n[打开本地附件]({link})"
        return {relative: _md(data, body)}
    if kind in ("turn", "egg_turn"):
        fields = ("session_id", "project_id", "project_name", "egg_session_id", "turn", "turn_id", "origin", "completed_at",
                  "at", "user_event_ref", "assistant_event_ref", "turn_ref", "user_event_seq")
        head = {**meta, **{k: value[k] for k in fields if k in value}}
        body = f"## 用户\n\n{value['user_text']}\n\n## 助手\n\n{value['assistant_text']}"
        return {relative: _md(head, body)}
    body = _get(value, "text", "body", "summary")
    head = {**meta, **{k: value[k] for k in ("session_id", "batch_id", "at", "source_refs")
                       if k in value}}
    return {relative: _md(head, body)}
