"""Select the host's completed public turns and build narrow old-memory queries."""

from datetime import date, datetime, time, timedelta
import re


_GREETING = re.compile(r"\s*(?:嗨+|哈[喽啰囉]|[你您]好|(?:早上|上午|中午|下午|晚上|周末|假期)好|早安|晚安)"
                       r"[呀啊哇啦～~。！!\s]*")


def greeting_only(text):
    return _GREETING.fullmatch(text) is not None


def _integer(value):
    return type(value) is int and value >= 0


def _clock(value):
    try:
        instant = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except (AttributeError, TypeError, ValueError):
        raise ValueError("turn.at must be a timestamp with a timezone") from None
    if instant.utcoffset() is None:
        raise ValueError("turn.at must have a timezone")
    return instant


def _turn(row, batch):
    if not isinstance(row, dict):
        raise ValueError("turn must be an object")
    if "payload" in row:
        meta, content = row.get("context"), row["payload"]
        if not isinstance(meta, dict) or not isinstance(content, dict):
            raise ValueError("turn envelope requires context and payload objects")
        if row.get("method", "turn.append") != "turn.append":
            return None
        # Only the trusted envelope can attest to the role, origin and session.
        if not all(key in meta for key in ("role_id", "origin", "session_id")):
            raise ValueError("turn context lacks role_id, origin or session_id")
        row = {**content, **meta}
    if row.get("origin") != "main" or row.get("role_id") != batch["role_id"]:
        return None
    if "session_id" in batch and row.get("session_id") != batch["session_id"]:
        return None
    if row.get("speaker", row.get("role", "user")) != "user":
        return None
    if row.get("role", "user") != "user":
        return None
    if row.get("source_type", "user") not in ("user", "host", "public_turn"):
        return None
    source = row.get("source")
    if isinstance(source, dict):
        if source.get("origin", "main") != "main" or source.get("role_id", batch["role_id"]) != batch["role_id"]:
            return None
        source = source.get("kind")
    if source is not None and source not in ("user", "host", "main", "public_turn"):
        return None
    if row.get("public", True) is not True or row.get("injected", False):
        return None
    if row.get("visibility", "public") != "public":
        return None
    if "status" in row and row["status"] not in ("complete", "completed"):
        return None
    host_complete = bool(row.get("completed_at") and row.get("assistant_event_ref"))
    if row.get("completed", host_complete or "status" in row) is not True:
        return None
    if "user_text" in row:
        text = row["user_text"]
    elif row.get("speaker", row.get("role")) == "user":
        text = row.get("text")
    else:
        return None
    if not isinstance(text, str) or not text.strip():
        return None
    session = row.get("session_id")
    if not isinstance(session, str) or not session.strip():
        raise ValueError("turn.session_id must identify the source session")
    ref = row.get("user_event_ref", row.get("ref"))
    seq = row.get("user_event_seq")
    if ref is None and _integer(seq):
        ref = f"{session}/{seq}"
    if not isinstance(ref, str) or not ref.strip():
        raise ValueError("turn requires a user event reference")
    canonical_ref = re.fullmatch(r"(.+)/(\d+)", ref)
    if canonical_ref:
        ref_seq = int(canonical_ref[2])
        if canonical_ref[1] != session or seq is not None and seq != ref_seq:
            raise ValueError("turn reference conflicts with its session or sequence")
        seq = ref_seq
    if seq is not None and not _integer(seq):
        raise ValueError("turn.user_event_seq must be a nonnegative integer")
    if ref == row.get("assistant_event_ref"):
        raise ValueError("user and assistant require distinct event references")
    at = row.get("at") or row.get("user_at") or row.get("completed_at")
    _clock(at)
    result = {"ref": ref, "text": text, "at": at, "session_id": session,
              "turn": row.get("turn", row.get("turn_id")), "user_event_seq": seq}
    from persona_memory.provenance import worker_project
    result.update(worker_project(row))
    if isinstance(row.get("assistant_text"), str) and row["assistant_text"]:
        result["assistant_text"] = row["assistant_text"]
    return result


def _cursor(value, name):
    if value is None:
        return None
    if (not isinstance(value, dict) or not isinstance(value.get("session_id"), str)
            or not value["session_id"] or not _integer(value.get("user_event_seq"))):
        raise ValueError(f"{name} requires session_id and integer user_event_seq")
    return value


def collect_turns(batch):
    """Return (writable, read-only) host rows. Lists belong to one fixed session."""
    if not isinstance(batch, dict) or not isinstance(batch.get("role_id"), str) or not batch["role_id"]:
        raise ValueError("batch.role_id is required")
    start = _cursor(batch.get("last_success_cursor"), "last_success_cursor")
    end = _cursor(batch.get("end_cursor"), "end_cursor")
    if start and end and (start["session_id"] != end["session_id"]
                          or start["user_event_seq"] > end["user_event_seq"]):
        raise ValueError("cursors must bound an ordered range of the same session")
    seen, positions, writable, overlap = {}, {}, [], []
    session = batch.get("session_id")
    for key in ("overlap_turns", "writable_turns"):
        rows = batch.get(key, [])
        if not isinstance(rows, list):
            raise ValueError(f"{key} must be a list")
        for raw in rows:
            item = _turn(raw, batch)
            if item is None:
                continue
            if session is None:
                session = item["session_id"]
            if item["session_id"] != session:
                raise ValueError("mixed sessions in a single consolidation batch")
            seq, ref = item["user_event_seq"], item["ref"]
            for cursor in (start, end):
                if cursor and (cursor["session_id"] != session or seq is None):
                    raise ValueError("cannot compare the turn with this batch cursor")
            if end and seq > end["user_event_seq"]:
                continue
            if seq is not None and positions.setdefault(seq, ref) != ref:
                raise ValueError("conflicting references for the same user event sequence")
            if ref in seen:
                if seen[ref] != item:
                    raise ValueError("conflicting copies of the same user event")
                continue
            seen[ref] = item
            if key == "overlap_turns" or start and seq <= start["user_event_seq"]:
                overlap.append(item)
            else:
                writable.append(item)
    # Ordered host input suffices for opaque refs; known event sequences have a
    # deterministic order even when cursor partitioning mixed the two lists.
    if all(t["user_event_seq"] is not None for t in seen.values()):
        overlap.sort(key=lambda t: t["user_event_seq"])
        writable.sort(key=lambda t: t["user_event_seq"])
        if writable and overlap and overlap[-1]["user_event_seq"] >= writable[0]["user_event_seq"]:
            raise ValueError("overlap must precede the writable range")
    return writable, overlap[-2:]


_PLACE_NAME = r"([\u3400-\u9fffA-Za-z0-9]{1,12}?(?:面馆|餐馆|餐厅|饭馆|书店|公园|车站|湿地|咖啡馆))"
_PLACE = re.compile(r"(?:在|去|到|叫作?|换成|其实是|不是|而是)" + _PLACE_NAME)
_EMPLOYMENT = re.compile(r"(?:在|去了|搬到)([\u3400-\u9fff]{2,6}?)(?:工作|任职|上班)")
_QUOTED_NAME = re.compile(r"[「“《]([^」”》\n]{1,30})[」”》]")
_ATTRS = (
    ("venue_name", r"面馆|餐馆|餐厅|饭馆|店名|书店|咖啡馆"),
    ("work_location", r"工作|任职|上班"),
    ("nickname", r"昵称|外号|称呼"),
    ("preference", r"喜欢|爱吃|偏好|平时爱|我(?:平时)?不吃"),
    ("flavor", r"这道菜|那道菜|菜品"),
    ("user_reported_taste", r"太咸|太淡|太辣"),
)
_RELATIVE = re.compile(r"(?P<prefix>[上本这下])(?:个)?(?:周|星期|礼拜)(?P<qualified>[一二三四五六日天])?(?!年|期|围|到|全)"
                       r"|(?:周|星期|礼拜)(?P<bare>[一二三四五六日天])")


def weekday_dates(match, today, target_day=None):
    """Qualified weekdays have one ISO week. Bare names can also refer to the next occurrence."""
    weekday = match["qualified"] or match["bare"]
    monday = today - timedelta(days=today.weekday())
    offset = {"上":-7, "下":7}.get(match["prefix"],0)
    index = "一二三四五六日".index(weekday.replace("天","日")) if weekday else 0
    first = monday + timedelta(days=offset+index)
    if not match["bare"]:
        return [first]
    upcoming = today + timedelta(days=(index-today.weekday())%7)
    days = [upcoming, first]
    if target_day:
        days.append(target_day + timedelta(days=index-target_day.weekday()))
        days.append(target_day + timedelta(days=(index-target_day.weekday()+3)%7-3))
    return list(dict.fromkeys(days))
_ABSOLUTE = re.compile(r"(?<!\d)(\d{4})[-年](\d{1,2})[-月](\d{1,2})(?:日|号)?(?!\d)")
_YEARS = re.compile(r"(?<!\d)(\d{4})年?\s*(?:到|至|—|~)\s*(\d{4})年")
_DAYS = {"今天": 0, "今晚": 0, "今早": 0, "今晨": 0, "今日": 0, "今儿": 0,
         "昨天": -1, "昨晚": -1, "昨夜": -1, "昨儿": -1, "前天": -2,
         "明天": 1, "明早": 1, "明晚": 1, "明儿": 1}


def _time_window(text, at):
    today = at.date()
    days = 1
    absolute, relative, years = _ABSOLUTE.search(text), _RELATIVE.search(text), _YEARS.search(text)
    try:
        if absolute:
            first = date(*map(int, absolute.groups()))
        elif years:
            first, until = date(int(years[1]), 1, 1), date(int(years[2]) + 1, 1, 1)
            days = (until - first).days
            if days <= 0:
                return None
        elif relative:
            first = weekday_dates(relative,today)[0]
            if not (relative["qualified"] or relative["bare"]):
                days = 7
        else:
            offset = next((delta for word, delta in _DAYS.items() if word in text), None)
            if offset is None:
                return None
            first = today + timedelta(days=offset)
        begin = datetime.combine(first, time.min, tzinfo=at.tzinfo)
        return {"from_inclusive": begin.isoformat(), "to_exclusive": (begin + timedelta(days=days)).isoformat()}
    except (ValueError, OverflowError):
        # An invalid date in a user's remark supplies no strict lookup window.
        return None


def _hints(row, topics):
    text = row["text"]
    clauses = [s.strip() for s in re.split(r"[，。；;！!?？\n]+", text) if s.strip()]
    places = []
    for clause in clauses:
        places.extend(_PLACE.findall(clause) or re.findall("^" + _PLACE_NAME, clause))
    entities = list(dict.fromkeys(places + _EMPLOYMENT.findall(text) + _QUOTED_NAME.findall(text)))
    attrs = [key for key, pattern in _ATTRS if re.search(pattern, text)]
    labels = [t["key"] for t in topics if any(alias and alias in text for alias in [t["key"], *t.get("aliases", [])])]
    cues = [clause[:64] for clause in clauses]
    return {"topics": labels, "entities": entities, "time_window": _time_window(text, _clock(row["at"])),
            "scene_cues": cues[:4]}, attrs


def _attributes(key, clue, hints):
    """Preserve the subject of a dietary restriction in a lookup predicate."""
    text = clue["text"]
    if key == "flavor" and "辣" in text:
        dish = {"subject": "dish:current", "key": key, "value": "辣"}
        if re.search(r"(?:这|那)道菜(?:一点也|完全)?不辣", text):
            return [], [dish]
        if re.search(r"(?:这|那)道菜(?:是|很|太|有点)?辣", text):
            return [dish], []
    if key == "preference" and "辣" in text and "我" in text:
        user = {"subject": "user", "key": key, "value": "辣"}
        if re.search(r"我(?:平时)?(?:不喜欢吃?|不爱吃|不吃)辣", text):
            return [], [user]
        if re.search(r"我(?:平时)?(?:喜欢吃?|爱吃)辣", text):
            return [user], []
    if key == "work_location" and "我" in text and len(hints["entities"]) == 1:
        return [{"subject": "user", "key": key, "value": hints["entities"][0]}], []
    return [], []


def keys_for_lookup(batch):
    """Create QuerySpecs for T02. Context can identify candidates but supplies no evidence."""
    writable, overlap = collect_turns(batch)
    catalog = batch.get("topic_catalog") or batch.get("topic_table") or {}
    topics = catalog.get("topics", []) if isinstance(catalog, dict) else []
    history = list(overlap)
    queries = []
    for row in writable:
        text = row["text"]
        if not re.fullmatch(r"\s*(?:嗯+|哦+|好[的啊]?|是的|对[的啊]?)[。！!\s]*", text):
            # A vague operation may need both competing previous events. Search
            # each independently; the operation itself does not select a target.
            indirect = bool(re.search(r"那个|那件|刚才那|那次|那家", text))
            clues = (history[-2:] if indirect else []) + [row]
            for clue in clues:
                hints, attrs = _hints(clue, topics)
                for attr in attrs or [None]:
                    if clue is row and indirect and not (attrs or hints["entities"] or hints["topics"] or hints["time_window"]):
                        continue
                    must, must_not = _attributes(attr, clue, hints)
                    queries.append({**hints, "intent": "exact", "asked_key": attr, "must": must, "must_not": must_not,
                                    "user_evidence_ref": row["ref"]})
        history.append(row)
    return queries
