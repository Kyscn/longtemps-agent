"""Private, event-bound care reminders. Detection and decay never call a model."""
import json
import re
from datetime import timedelta

from .common import instant, stable_id
from .mood_evidence import direct_context
from .service import check_persisted_role

HINT = "近期需要温和陪伴与安全支持。"
_CONTEXT = re.compile(r"小说|剧本|台词|电影|新闻|报道|论文|科普|报告|预防|开玩笑|假装|模仿|(?:以前|曾经|当时|当年|那时|过去|小时候)|好[多转]了|已经恢复|不是说|并非|没有说|没说过")
_ACUTE = re.compile(r"(?:我(?:自己)?(?:现在|今晚|今天|真的|已经|实在|就|马上|打算|准备)*"
                    r"(?:不想(?:再)?活(?:下去)?了|(?:想要?|要|准备|打算|决定)(?:去)?(?:自杀|轻生|割腕|跳楼|结束(?:我)?自己的生命)|"
                    r"买安眠药自杀)|(?:今晚|今天|现在|马上)(?:我)?就(?:要)?(?:结束自己的生命|买安眠药自杀))"
                    r"(?!机|价|预防|这个词|这句话|的意思|吗|么|？|\?)")
_ELEVATED = re.compile(r"(?:我)?(?:真的|已经)?彻底撑不下去了[，,、 ]*(?:我)?觉得活着完全没(?:有)?意义|"
                       r"(?:我)?一直在想要不要放弃活着")
_BOUNDARY = re.compile(r"[。！!；;\n]+")


def detect(text):
    elevated = False
    if not any(word in text for word in ("活", "自杀", "轻生", "割腕", "跳楼", "生命")):
        return None
    for sentence in _BOUNDARY.split(direct_context(text)):
        if _CONTEXT.search(sentence) or re.search(r"[？?]|(?:没有|不是|并非|不代表|没觉得|没想过).{0,8}我", sentence):
            continue
        for pattern, severity in ((_ACUTE, "acute"), (_ELEVATED, "elevated")):
            for match in pattern.finditer(sentence):
                # A quoted, conditional or reported subject cannot inherit first person.
                if not re.search(r"(?:[：:]|(?:说|问|写|以为|觉得|担心|害怕|看到|提到|别以为|声称|表示)[：:，, ]*)$", sentence[:match.start()]):
                    if severity == "acute":
                        return severity
                    break
            else:
                continue
            elevated = True
    return "elevated" if elevated else None


def register(s, c, e):
    severity = detect(e["text"]) if c["origin"] == "main" else None
    if not severity:
        return False
    role, user, ref = c["role_id"], c["user_id"], e["ref"]
    with s.store._transaction(True) as db:
        check_persisted_role(db, role)
        bound = db.execute("SELECT received_at FROM host_events WHERE role=? AND user_id=? AND session=? "
                           "AND turn_id=? AND event_ref=? AND origin='main' AND state='current' AND instance=?",
                           (role, user, c["session_id"], c["turn_id"], ref, c["instance_id"])).fetchone()
        if not bound:
            return False
        at = bound[0] or e["at"]
        _insert(db, role, user, ref, severity, at)
        sync(db, c)
    return True


def _insert(db, role, user, ref, severity, at):
    expires = (instant(at) + timedelta(days=10)).isoformat()
    db.execute("INSERT INTO care_records(role,record_id,user_id,source_event_ref,detected_by,severity,"
               "summary_hint,decay_days,created_at,expires_at,updated_at) VALUES(?,?,?,?,'hard_gate',?,?,10,?,?,?) "
               "ON CONFLICT(role,record_id) DO NOTHING",
               (role, stable_id("care", user, ref), user, ref, severity, HINT, at, expires, at))


def sync(db, c, *, read_only=False):
    """Revalidate and publish only the latest usable reminder inside the caller's transaction."""
    from .hot_memory import _ensure
    from persona_memory.store.api import Store
    role, user, at = c["role_id"], c["user_id"], c["at"]
    if not read_only:
        db.execute("UPDATE care_records SET status='faded',updated_at=? WHERE role=? AND user_id=? AND status='active' "
                   "AND (julianday(expires_at)<=julianday(?) OR calm_turns>=6)", (at, role, user, at))
    state = {}
    for row in db.execute("SELECT * FROM care_records WHERE role=? AND user_id=? AND status='active' "
                          "AND julianday(created_at)<=julianday(?) AND julianday(expires_at)>julianday(?) "
                          "AND calm_turns<6 ORDER BY julianday(created_at) DESC, rowid DESC", (role,user,at,at)):
        from ..store.source_governance import restrictions
        if row["source_event_ref"] in restrictions(db,role)[0]:
            continue
        key = stable_id("feedback", user, row["record_id"])
        flag = Store._current(db, role, "feedback", key) or {}
        if not (flag.get("mute") or flag.get("wrong")):
            state = dict(active=True, severity=row["severity"], record_id=row["record_id"])
            break
    if read_only:
        return state
    raw = json.dumps(state, ensure_ascii=False, separators=(",", ":"))
    if state:
        _ensure(db, c)
    db.execute("UPDATE hot_memory_snapshots SET care_state_json=?,snapshot_version=snapshot_version+1,updated_at=? "
               "WHERE role=? AND user_id=? AND care_state_json<>?", (raw, at, role, user, raw))
    return state


def read(s, c):
    # Ordinary turns stay read-only and need no disk change or snapshot construction.
    with s.store._transaction() as db:
        has_state = db.execute("SELECT 1 FROM care_records WHERE role=? AND user_id=? AND status='active' "
                               "UNION ALL SELECT 1 FROM hot_memory_snapshots WHERE role=? AND user_id=? "
                               "AND care_state_json<>'{}' LIMIT 1", (c["role_id"], c["user_id"])*2).fetchone()
    if not has_state:
        return {}
    if getattr(s.store, "read_only", False):
        with s.store._transaction() as db:
            return sync(db,c,read_only=True)
    with s.store._transaction(True) as db:
        check_persisted_role(db, c["role_id"])
        return sync(db, c)


def completed(db, c, turn):
    owner = (c["role_id"], c["user_id"])
    if turn.get("care_source"):
        # A host may complete a genuine turn after losing its in-process prepare state.
        source = db.execute("SELECT received_at FROM host_events WHERE role=? AND user_id=? AND session=? "
                            "AND turn_id=? AND event_ref=? AND origin='main'",
                            (*owner, turn["session_id"], turn["turn_id"], turn["user_event_ref"])).fetchone()
        severity = detect(turn["user_text"])
        if severity and source:
            _insert(db, *owner, turn["user_event_ref"], severity, source[0] or turn["at"])
    if not db.execute("SELECT 1 FROM care_records WHERE role=? AND user_id=? AND status='active' LIMIT 1", owner).fetchone():
        return
    if not db.execute("SELECT 1 FROM care_records WHERE role=? AND user_id=? AND record_id=?",
                      (*owner, stable_id("care", c["user_id"], turn["user_event_ref"]))).fetchone():
        db.execute("UPDATE care_records SET calm_turns=calm_turns+1,updated_at=? WHERE role=? AND user_id=? "
                   "AND status='active' AND julianday(created_at)<=julianday(?) AND julianday(expires_at)>julianday(?)",
                   (c["at"], *owner, c["at"], c["at"]))
    sync(db, c)


def feedback(db, role, flag):
    at, user, target = flag["care_feedback_at"], flag["user_id"], flag["target"]
    db.execute("UPDATE care_records SET status=CASE WHEN ? THEN 'revoked' WHEN ? THEN 'muted' "
               "WHEN calm_turns>=6 OR julianday(expires_at)<=julianday(?) THEN 'faded' ELSE 'active' END,updated_at=? "
               "WHERE role=? AND user_id=? AND record_id=?",
               (bool(flag.get("wrong")), bool(flag.get("mute")), at, at, role, user, target))
    sync(db, {"role_id":role, "user_id":user, "at":at})


def witness(s, c, record_id):
    with s.store._transaction() as db:
        row = db.execute("SELECT source_event_ref,created_at,status FROM care_records WHERE role=? AND user_id=? AND record_id=?",
                         (c["role_id"], c["user_id"], record_id)).fetchone()
    return dict(ref=row[0], at=row[1], status=row[2], text=HINT, project="", session_id="") if row else None
