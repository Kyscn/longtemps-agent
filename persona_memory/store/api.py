"""SQLite authority for one or more roles. Only internal service code receives a Store."""
import hashlib
import json
import os
import sqlite3
import threading
import time
import uuid
from contextlib import contextmanager
from pathlib import Path

from .common import COLLECTIONS, EXPORT_COLLECTION, StoreError, dump, require, string, texts, timestamp
from .index import CandidatePool, apply_validity, candidate_rows, collect_matches, memory_terms, write_index
from .speech import index_speech_refs, speech_events
from .leases import dead_owner
from . import network


def open_store(path):
    return Store(path)


def _role(ctx):
    require(isinstance(ctx, dict), "缺少受信角色上下文")
    return string(ctx.get("role_id"), "role_id")


def _collection(value):
    require(isinstance(value, str) and value in COLLECTIONS, "不支持的记录种类")
    return value


class Store:
    lease_seconds = 30

    def __init__(self, path):
        if str(path) != ":memory:":
            Path(path).parent.mkdir(parents=True, exist_ok=True)
        self._db = sqlite3.connect(path, isolation_level=None, check_same_thread=False, timeout=15)
        self._db.row_factory = sqlite3.Row
        self._lock = threading.RLock()
        from .ledger_index import LedgerIndex
        self.ledger_index = LedgerIndex(path)
        self._visibility_cache = {}
        self._governed = {}
        self._writing = False
        self._owner = f"{os.getpid()}:{uuid.uuid4().hex}"
        try:
            # Set this on every writer before the first UPSERT. Enabling it only
            # during erasure cannot scrub free space left by earlier revisions.
            self._db.execute("PRAGMA secure_delete=ON")
            self._db.execute("PRAGMA foreign_keys=ON")
            self._db.execute("PRAGMA busy_timeout=15000")
            if str(path) != ":memory:":
                self._db.execute("PRAGMA journal_mode=WAL")
            self._db.execute("PRAGMA synchronous=FULL")
            self._migrate()
        except BaseException:
            self._db.close()
            raise

    def _migrate(self):
        files = sorted((Path(__file__).parent / "migrations").glob("*.sql"))
        with self._transaction(True) as db:
            version = db.execute("PRAGMA user_version").fetchone()[0]
            require(version <= len(files), "数据库版本高于当前程序", "conflict")
            for number, file in enumerate(files, 1):
                if number <= version:
                    continue
                foundation = file.name == "008_phase_b_foundation.sql"
                host_columns = {c["name"] for c in db.execute("PRAGMA table_info(host_events)")} if foundation else set()
                cascade = file.name == "009_network_cascade.sql"
                if cascade:
                    require(not db.execute("PRAGMA foreign_key_check(memory_links)").fetchone(),
                            "发现缺失端点的记忆边，迁移已回滚", "conflict")
                # executescript() implicitly commits; individual statements keep migration atomic.
                statement = ""
                for line in file.read_text(encoding="utf-8").splitlines(True):
                    statement += line
                    if sqlite3.complete_statement(statement):
                        words = statement.split()
                        # SQLite has no ADD COLUMN IF NOT EXISTS. A restored version marker
                        # may precede columns already present on the host receipt table.
                        if (file.name == "013_v2_multidim_schema.sql" and words[:2] == ["ALTER","TABLE"]
                                and words[5] in {c["name"] for c in db.execute(f"PRAGMA table_info({words[2]})")}):
                            statement = ""
                            continue
                        if not (foundation and words[:5] == ["ALTER", "TABLE", "host_events", "ADD", "COLUMN"]
                                and words[5] in host_columns):
                            db.execute(statement)
                        statement = ""
                require(not statement.strip(), "迁移脚本不完整")
                if file.name in ("004_speech_refs.sql", "005_mood_sources.sql"):
                    for role, key, raw in db.execute("SELECT role,key,value FROM versions WHERE collection='memories'"):
                        memory = {**json.loads(raw), "memory_id": key}
                        index_speech_refs(db, role, memory, with_keys=file.name == "005_mood_sources.sql")
                if file.name=="007_memory_network.sql":
                    for area,zone in (("active",1),("archive",2)):
                        db.execute(f"INSERT OR IGNORE INTO memory_nodes(role_id,memory_id,net_zone,status) "
                                   f"SELECT role,key,?,status FROM {area}_docs ORDER BY role,key",(zone,))
                if foundation:
                    self._backfill_foundation(db)
                if cascade:
                    from persona_memory.app.role_catalog import _fence_network_links, _has_table
                    if _has_table(db, "pm_characters"):
                        _fence_network_links(db)
                    require(not db.execute("PRAGMA foreign_key_check").fetchone(), "迁移后外键校验失败")
                if file.name=="010_runtime_telemetry.sql":
                    from persona_memory.app.role_catalog import _fence_role_inserts, _has_table
                    if _has_table(db,"pm_characters"):
                        _fence_role_inserts(db,"runtime_telemetry")
                if file.name == "011_private_regression_cases.sql":
                    from persona_memory.app.role_catalog import _fence_role_inserts, _has_table
                    if _has_table(db, "pm_characters"):
                        _fence_role_inserts(db, "private_regression_cases")
                if file.name in ("012_v2_immutable_ledger.sql", "013_v2_multidim_schema.sql"):
                    from persona_memory.app.role_catalog import _fence_ledger, _has_table
                    if _has_table(db, "pm_characters"):
                        _fence_ledger(db)
                db.execute(f"PRAGMA user_version={number}")

    @staticmethod
    def _backfill_foundation(db):
        db.execute("UPDATE host_events SET delivery_status=CASE WHEN state='finished' "
                   "THEN 'completed' ELSE 'pending' END")
        for table in ("active_docs", "archive_docs"):
            db.execute(f"""INSERT OR IGNORE INTO memory_lineage(role,memory_id,birth_recorded_at,updated_at)
                           SELECT role,key,coalesce(json_extract(value,'$.created_at'),json_extract(value,'$.updated_at')),
                                  json_extract(value,'$.updated_at') FROM {table}""")
        turns = db.execute("""SELECT h.role,h.collection,h.key,v.value FROM heads h JOIN versions v
                              USING(role,collection,key,revision)
                              WHERE h.collection IN ('turns','egg_turns') AND h.retired=0
                              ORDER BY v.epoch,h.key""")
        for role, collection, key, raw in turns:
            turn = json.loads(raw)
            origin = turn.get("origin", "egg" if collection == "egg_turns" else "main")
            db.execute("""UPDATE host_events SET user_id=coalesce(user_id,?),user_text=coalesce(user_text,?),
                              received_at=coalesce(received_at,?),completed_at=coalesce(completed_at,?)
                          WHERE role=? AND session=? AND origin=? AND turn_id=?""",
                       (turn.get("user_id"), turn.get("user_text"),
                        turn.get("received_at") or turn.get("user_spoken_at") or turn.get("at"),
                        turn.get("completed_at"), role, turn.get("session_id"), origin, turn.get("turn_id")))
            if collection == "turns" and turn.get("completed") == 1 and turn.get("origin") == "main" and turn.get("status") != "revoked":
                Store._index_public_reply(db, role, key, turn, turn.get("at"))

    @staticmethod
    def _index_public_reply(db, role, key, turn, fallback_at):
        user, session = turn.get("user_id"), turn.get("session_id")
        completed_at = turn.get("completed_at") or fallback_at
        if not (user and session and completed_at):
            return
        message = turn.get("assistant_message_id")
        ref = turn.get("user_event_ref") or turn.get("turn_id")
        if message and ref:
            db.execute("""INSERT OR REPLACE INTO reply_basis_index
                          (role,user_id,session_id,assistant_message_id,turn_key,turn_ref,completed_at)
                          VALUES(?,?,?,?,?,?,?)""", (role, user, session, message, key, ref, completed_at))
        if turn.get("assistant_text") and turn.get("assistant_event_ref") and turn.get("turn_id"):
            db.execute("""INSERT OR REPLACE INTO assistant_speech_drawer
                          (role,turn_key,user_id,session_id,turn_id,assistant_event_ref,assistant_text,
                           persona_rev,emotion_stamp,completed_at) VALUES(?,?,?,?,?,?,?,?,?,?)""",
                       (role, key, user, session, turn["turn_id"], turn["assistant_event_ref"],
                        turn["assistant_text"], turn.get("persona_rev"), turn.get("emotion_stamp"), completed_at))

    @staticmethod
    def _write_lineage(db, role, key, memory):
        # Older writers supply only business fields. Preserve already recorded provenance
        # on their subsequent edits, including the original birth timestamp.
        fields = ("owner_role", "owner_name", "writer_version", "extractor_model", "skill_rev",
                  "source_memory_ids", "birth_persona_rev", "birth_emotion_stamp", "birth_recorded_at",
                  "heat_score", "last_mentioned_turn", "cooldown_until_turn", "updated_at")
        values = {name: memory[name] for name in fields if name in memory}
        # The lineage owner column describes human plan ownership. Authorship is
        # kept verbatim on the immutable memory version and assistant event.
        if values.get("owner_role") == "assistant" and memory.get("speaker") == "assistant" and (memory.get("source") or {}).get("speaker") == "assistant":
            values.pop("owner_role")
        if "source_memory_ids" in values:
            require(isinstance(values["source_memory_ids"], list), "血缘来源须为列表")
            values["source_memory_ids"] = dump(values["source_memory_ids"])
        birth_fields = {"birth_persona_rev", "birth_emotion_stamp", "birth_recorded_at"}
        updates = [f"{name}=coalesce(memory_lineage.{name},excluded.{name})" if name in birth_fields
                   else f"{name}=excluded.{name}" for name in values]
        values.setdefault("birth_recorded_at", memory.get("created_at") or memory.get("updated_at"))
        action = "DO UPDATE SET " + ",".join(updates) if updates else "DO NOTHING"
        db.execute(f"INSERT INTO memory_lineage(role,memory_id,{','.join(values)}) "
                   f"VALUES(?,?,{','.join('?' for _ in values)}) ON CONFLICT(role,memory_id) {action}",
                   (role, key, *values.values()))

    @contextmanager
    def _transaction(self, write=False, *, reserve=False, short=False):
        with self._lock:
            if self._db is None:
                raise RuntimeError("store is closed")
            if short or reserve:
                previous=self._db.execute("PRAGMA busy_timeout").fetchone()[0]
                self._db.execute("PRAGMA busy_timeout=50")
                try:
                    self._db.execute("BEGIN IMMEDIATE" if write or reserve else "BEGIN")
                finally:
                    self._db.execute(f"PRAGMA busy_timeout={previous}")
            else:
                self._db.execute("BEGIN IMMEDIATE" if write else "BEGIN")
            self._writing = write
            try:
                yield self._db
                if write:
                    from ..app.runtime_authority import protect_write
                    protect_write(self._db)
                self._db.commit()
            except BaseException:
                self._db.rollback()
                raise
            finally:
                self._writing = False

    def checkpoint_truncate(self):
        from .index_coordination import checkpoint_until_clean
        from time import monotonic
        with self._lock:
            checkpoint_until_clean(self._db,monotonic()+.65)

    def close(self):
        with self._lock:
            if self._db is None:
                return
            self._db.execute("UPDATE exports SET state='pending',lease_until=0,lease_token=NULL,"
                             "lease_owner=NULL WHERE state='leased' AND lease_owner=?", (self._owner,))
            self._db.close()
            self.ledger_index.close()
            self._db = None

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        self.close()

    @staticmethod
    def _epoch(db, role):
        row = db.execute("SELECT epoch FROM roles WHERE role=?", (role,)).fetchone()
        return row[0] if row else 0

    @staticmethod
    def _current(db, role, collection, key, *, live_only=False):
        visible = " AND h.retired=0" if live_only else ""
        row = db.execute("SELECT v.value FROM heads h JOIN versions v "
                         "USING(role,collection,key,revision) WHERE h.role=? AND h.collection=? AND h.key=?" + visible,
                         (role, collection, key)).fetchone()
        return json.loads(row[0]) if row else None

    @staticmethod
    def _records(db, role, collection):
        rows = db.execute("SELECT h.key,v.value FROM heads h JOIN versions v "
                          "USING(role,collection,key,revision) WHERE h.role=? AND h.collection=?",
                          (role, collection))
        return {key: json.loads(value) for key, value in rows}

    def _restricted(self, db, role):
        from .source_governance import version, restrictions
        from ..app.runtime_authority import generation
        stamp = (version(db, role), generation(), self._epoch(db,role))
        previous = self._governed.get(role)
        if not self._writing and previous and previous[0]==stamp:
            return previous[1]
        result = restrictions(db,role) if stamp[0] else (frozenset(),frozenset())
        if not self._writing:
            self._governed[role]=(stamp,result)
        return result

    def _visible_current(self,db,role,collection,key,*,live_only=False):
        hidden,objects=self._restricted(db,role)
        if key in hidden or (collection,key) in objects:
            return None
        return self._current(db,role,collection,key,live_only=live_only)

    def _visible_records(self,db,role,collection):
        refs, objects = self._restricted(db,role)
        rows = self._records(db,role,collection)
        if not refs: return rows
        return {k:v for k,v in rows.items() if k not in refs and (collection,k) not in objects}

    def records(self, ctx, collection, *, curated=False):
        """Internal controller API. Generic memory enumeration is restricted to active documents."""
        role = _role(ctx)
        _collection(collection)
        with self._transaction() as db:
            if collection == "memories":
                refs,_ = self._restricted(db,role)
                rows = db.execute("SELECT key,value FROM active_docs WHERE role=?", (role,))
                result = {}
                for key, value in rows:
                    row = json.loads(value)
                    if key in refs: continue
                    if curated and (row.get("user_record") or row.get("assistant_record")):
                        continue
                    if row.get("assistant_record") or self._enumerable(db, ctx, row):
                        result[key] = row
                return result
            return self._visible_records(db, role, collection)

    def _enumerable(self, db, ctx, row):
        if row.get("memory_id") in self._restricted(db,_role(ctx))[0]: return False
        if ctx.get("origin") == "worker" and row.get("assistant_record"):
            return False
        if not row.get("user_record"):
            return True
        from .utterance_privacy import visible
        return (row["memory_id"] not in self._hidden_targets(db, _role(ctx), ctx.get("user_id", "local-user"))
                and visible(self, db, ctx, row))

    def followup_before_panel_mute(self, ctx, target, feedback_key):
        """Restore a legacy plan only if its current head is the panel mutation itself."""
        with self._transaction() as db:
            rows = db.execute(
                "SELECT cur.value, prev.value, f.value, prior.value FROM heads h "
                "JOIN versions cur USING(role,collection,key,revision) "
                "JOIN versions prev ON prev.role=h.role AND prev.collection=h.collection "
                "AND prev.key=h.key AND prev.revision=h.revision-1 "
                "JOIN versions f ON f.role=h.role AND f.collection='feedback' AND f.key=? AND f.epoch=cur.epoch "
                "LEFT JOIN versions prior ON prior.role=f.role AND prior.collection=f.collection "
                "AND prior.key=f.key AND prior.revision=f.revision-1 "
                "WHERE h.role=? AND h.collection='followups' AND h.key=? AND NOT h.retired",
                (feedback_key, _role(ctx), target)).fetchone()
        if rows:
            now, old, flag, before = (json.loads(v) if v else {} for v in rows)
            if (now.get("user_id") == ctx["user_id"] == flag.get("user_id") and flag.get("target") == target
                    and flag.get("mute") and not before.get("mute") and old.get("status") != "muted"
                    and now == {**old, "status":"muted", "revision":now["revision"]}):
                return old
        return None

    def role_mind(self,ctx):
        """Read the three current heads needed for voice and emotion, without loading old chats."""
        role=_role(ctx)
        with self._transaction() as db:
            return {key:self._current(db,role,collection,key) or {} for collection,key in
                    (("subconscious","mood"),("subconscious","will"),("profiles","current"))}

    def mood_witness(self, ctx, ref, *, archive_media=False):
        """Open one completed user event and only its currently public, same-owner documents."""
        with self._transaction() as db:
            return self._mood_witness(db, ctx, ref, archive_media=archive_media)

    def _mood_witness(self, db, ctx, ref, *, archive_media=False):
        from persona_memory.app.common import stable_id
        role, user = _role(ctx), ctx["user_id"]
        blocked = set((self._current(db, role, "profiles", "current") or {}).get("revoked_refs", ()))
        blocked.update(self._restricted(db,role)[0])
        def public_source(key):
            ev = self._current(db, role, "evidence", key) or {}
            return ev if (key not in blocked and ev.get("role_id") == role and ev.get("user_id") == user
                          and ev.get("origin") == "main" and ev.get("speaker") == "user"
                          and ev.get("status", "current") == "current" and ev.get("completed") is not False
                          and ev.get("at") and timestamp(ev["at"]) <= timestamp(ctx["at"])) else None
        ev = public_source(ref)
        if not ev and ref not in blocked and not self._current(db, role, "evidence", ref):
            linked = db.execute("SELECT 1 FROM memory_speech_refs WHERE role=? AND ref=?", (role,ref)).fetchone()
            if not linked:
                return {"missing": True}
        if not ev or not isinstance(ev.get("text"), str):
            return None
        session = ev["session_id"]
        host = db.execute("SELECT text_hash, project_id, project_name FROM host_events WHERE role=? AND "
                          "session=? AND turn_id=? AND event_ref=? AND origin='main' AND state='finished'",
                          (role, session, ev["turn_id"], ref)).fetchone()
        key = stable_id("turn", session, ref)
        turn = self._current(db, role, "turns", key) or {}
        if (not host or host["text_hash"] != hashlib.sha256(ev["text"].encode()).hexdigest()
                or turn.get("completed") is not True or turn.get("status", "current") != "current"
                or turn.get("user_text") != ev["text"] or turn.get("user_id") != user
                or turn.get("session_id") != session or turn.get("user_event_ref") != ref):
            return None
        def published(kind, key, value):
            row = db.execute("SELECT new_path FROM exports WHERE role=? AND kind=? AND object_id=? "
                             "AND revision=? AND state='written'", (role, kind, key, value["revision"])).fetchone()
            return row[0] if row else ""
        if archive_media:
            require(ctx.get("origin")=="egg","仅限馆员归档查阅","denied")
            # Archiving removes the active index entry. Only this shelf may consult the
            # same owner's archived attachment when checking the original public event.
            records=db.execute("""
                SELECT coalesce(d.value,a.value) FROM memory_source_keys k
                  LEFT JOIN active_docs d USING(role,key)
                  LEFT JOIN archive_docs a ON a.role=k.role AND a.key=k.key AND a.status='current'
                       AND json_extract(a.value,'$.attachment.source_user')=?
                 WHERE k.role=? AND k.ref=? ORDER BY k.key
            """,(user,role,ref))
        else:
            records=db.execute("""SELECT d.value FROM memory_source_keys k LEFT JOIN active_docs d USING(role,key)
                                   WHERE k.role=? AND k.ref=? ORDER BY k.key""",(role,ref))
        memories, restricted, hidden_slice = [], False, False
        for (raw,) in records:
            memory = json.loads(raw) if raw else {}
            refs = memory.get("evidence_refs", ())
            if memory.get("user_record"):
                from .utterance_privacy import visible
                if (memory["memory_id"] in self._hidden_targets(db, role, user)
                        or not visible(self, db, {**ctx, "origin": "main"}, memory)):
                    hidden_slice = True
                continue
            if (ref not in refs or memory.get("attachment_hidden") or not apply_validity(memory, ctx["at"])
                    or not all(public_source(r) for r in refs)):
                restricted = True
                continue
            if any(a.get("action") == "correct" and a.get("user_event_ref") != ref
                   for a in memory.get("action_history", ())):
                restricted = True
            if memory.get("storage")!="archived":
                memories.append((memory, published("memory", memory["memory_id"], memory)))
        return {**({"pasted_text_intro":turn.get("pasted_text_intro","")} if turn.get("pasted_text_captured") else {}),
                "text": ev["text"], "at": ev["at"], "session_id": session,
                "project": host["project_name"] or ev.get("project_name") or host["project_id"] or ev.get("project_id") or "",
                "turn_path": published("turn", key, turn), "memories": memories, "restricted": restricted or hidden_slice,
                "only_hidden_slice": hidden_slice and not restricted}

    def attachment_head(self, ctx, key):
        """The host checks this one event-bound id before attaching or retrying a note."""
        with self._transaction() as db:
            return self._current(db, _role(ctx), "memories", key)

    def library_rows(self, ctx, collection, query, key=None, offset=0, limit=16, parent=None, recent=False):
        """Search one bound librarian's shelves. Search and open use the same owner filters."""
        role = _role(ctx)
        require(ctx.get("origin") == "egg","仅限本场馆员查阅","denied")
        with self._transaction() as db:
            active = db.execute("""SELECT 1 FROM heads h JOIN versions v USING(role,collection,key,revision)
                WHERE h.role=? AND h.collection='bindings' AND h.retired=0
                AND json_extract(v.value,'$.egg_session_id')=? AND json_extract(v.value,'$.state')='egg'
                AND json_extract(v.value,'$.user_event_ref')=?
                AND coalesce(json_extract(v.value,'$.library_user'),'local-user')=?""",
                (role,ctx["session_id"],ctx["user_event_ref"],ctx["user_id"])).fetchone()
            require(active,"彩蛋已关闭或本轮已结束","denied")
            if collection == "turns":
                sql = """SELECT h.key,v.value FROM heads h JOIN versions v USING(role,collection,key,revision)
                    JOIN host_events x ON x.role=h.role AND x.session=json_extract(v.value,'$.session_id')
                      AND x.turn_id=json_extract(v.value,'$.turn_id') AND x.event_ref=json_extract(v.value,'$.user_event_ref')
                      AND x.origin='main' AND x.state='finished'
                    WHERE h.role=? AND h.collection='turns' AND h.retired=0
                      AND json_extract(v.value,'$.origin')='main' AND json_extract(v.value,'$.completed')=1
                      AND coalesce(json_extract(v.value,'$.status'),'current')='current'
                      AND json_extract(v.value,'$.user_id')=?
                      AND julianday(json_extract(v.value,'$.at'))<=julianday(?)
                      AND (? IS NULL OR h.key=?)
                      AND (instr(lower(json_extract(v.value,'$.user_text')),lower(?))>0
                        OR instr(lower(json_extract(v.value,'$.assistant_text')),lower(?))>0
                        OR instr(lower(coalesce(x.project_name,json_extract(v.value,'$.project_name'),'')),lower(?))>0)
                    ORDER BY """
                args = [role,ctx["user_id"],ctx["at"],key,key,query,query,query]
                if not recent:
                    sql += "(x.session=?) DESC, (x.project_id=?) DESC, "
                    args.extend([parent,ctx.get("project_id")])
                sql += "julianday(json_extract(v.value,'$.at')) DESC, h.key"
            else:
                require(collection == "archive","未知资料区")
                sql = """SELECT a.key,a.value FROM archive_docs a WHERE a.role=?
                    AND (? IS NULL OR a.key=?) AND instr(lower(a.value),lower(?))>0 ORDER BY a.key"""
                args = [role,key,key,query]
            hidden=self._restricted(db,role)[0]
            return [(k,json.loads(raw)) for k,raw in db.execute(sql+" LIMIT ? OFFSET ?",(*args,limit,offset))
                    if k not in hidden]

    def active_attachments(self, ctx):
        with self._transaction() as db:
            pool = self._candidate_pool(db, ctx, ctx["at"])
            rows = db.execute("SELECT key FROM active_docs WHERE role=? AND status='current' "
                              "AND json_extract(value,'$.attachment.source_user')=?",
                              (_role(ctx),ctx["user_id"]))
            return [memory for (key,) in rows if (memory := pool.get(key)) is not None]

    def hidden_shared_text(self,ctx):
        """A yes/no owner-scoped check; never load or return the withdrawn text."""
        with self._transaction() as db:
            return db.execute("""SELECT 1 FROM heads h JOIN versions v USING(role,collection,key,revision)
                WHERE h.role=? AND h.collection='memories' AND json_extract(v.value,'$.part_index')=0
                AND json_extract(v.value,'$.attachment.source_user')=?
                AND (json_extract(v.value,'$.attachment.host_type')='inline_text' OR json_extract(v.value,'$.attachment.basis')='文件文字摘录')
                AND (json_extract(v.value,'$.attachment_hidden')=1 OR json_extract(v.value,'$.status')='revoked') LIMIT 1""",
                (_role(ctx),ctx["user_id"])).fetchone() is not None

    def missing_vector_documents(self,ctx,space,*,count_only=False,limit=None):
        # An unscoped maintenance worker builds the role's local index. Bind each
        # project card to its witnessed source project before checking visibility.
        # Foreground retrieval continues to use its original request context.
        from persona_memory.provenance import project_fields
        with self._transaction() as db:
            pool=self._candidate_pool(db,ctx,ctx["at"])
            project=pool.project_id
            role_maintenance=ctx.get("origin")=="worker" and not project
            rows=db.execute("""SELECT d.key,d.value FROM active_docs d WHERE d.role=? AND d.status='current'
                AND NOT EXISTS (SELECT 1 FROM memory_vectors v WHERE v.role=d.role AND v.memory_id=d.key
                AND v.revision=d.revision AND (v.provider,v.model_id,v.dim,v.doc_schema_version)=(?,?,?,?))
                ORDER BY d.key""",(_role(ctx),*space))
            docs=[]
            projectors = {}
            count=0
            for key,raw in rows:
                if limit is not None and count>=limit:
                    break
                value=json.loads(raw)
                if role_maintenance:
                    source=value.get("source") or {}
                    pool.project_id=project_fields(source.get("project_id")).get("project_id")
                if value.get("memory_id")!=key or not pool.permits(value):
                    continue
                if pool.project_id not in projectors:
                    # Vector maintenance indexes the owner's visible foreground view.
                    projectors[pool.project_id] = self._speaker_projection(
                        db, {**ctx, "origin": "main", "user_id": pool.user_id, "project_id": pool.project_id})
                projected = projectors[pool.project_id](value)
                if projected is None:
                    continue
                count+=1
                if not count_only:
                    docs.append(projected)
            return count if count_only else docs

    def begin_event(self, ctx, ref, text, *, completing=False, received_at=None):
        """Receive an authentic host event exactly once, independently of the role's policy epoch."""
        identity = (_role(ctx),ctx["session_id"],ctx["origin"])
        user = ctx.get("user_id") or "local-user"
        received_at = received_at or ctx.get("at")
        fingerprint = hashlib.sha256(text.encode("utf-8")).hexdigest()
        # A managed host can revoke during streaming. Until append, the live
        # event cache owns the text and SQLite only binds its digest.
        content = None if getattr(self,"managed",False) and not completing else text
        with self._transaction(True) as db:
            row = db.execute("SELECT * FROM host_events WHERE role=? AND session=? AND origin=? "
                             "AND (turn_id=? OR event_ref=?)",(*identity,ctx["turn_id"],ref)).fetchone()
            if row:
                require(row["user_id"] in (None, user), "当前回合所属用户不符", "denied")
                require(row["turn_id"]==ctx["turn_id"] and row["event_ref"]==ref and
                        row["text_hash"] in (None,fingerprint),"用户事件与原记录不符","conflict")
                require(not row["project_id"] or not ctx.get("project_id") or row["project_id"] == ctx["project_id"],
                        "本轮项目与初次登记不符","conflict")
                require(completing or (row["state"]=="current" and row["instance"]==ctx["instance_id"]),
                        "旧回合不可重新激活","denied")
                if any(row[k] is None for k in ("user_id", "user_text", "received_at")):
                    db.execute("""UPDATE host_events SET user_id=coalesce(user_id,?),user_text=coalesce(user_text,?),
                                  received_at=coalesce(received_at,?) WHERE sequence=?""",
                               (user, content, received_at, row["sequence"]))
                return {k:row[k] for k in ("project_id","project_name") if row[k]}
            db.execute("UPDATE host_events SET state='superseded' WHERE role=? AND session=? AND origin=? "
                       "AND state='current'",identity)
            db.execute("""INSERT INTO host_events(role,session,origin,turn_id,event_ref,text_hash,instance,state,
                          project_id,project_name,user_id,user_text,received_at,delivery_status,completed_at)
                          VALUES(?,?,?,?,?,?,?,'current',?,?,?,?,?,'pending',NULL)""",
                       (*identity, ctx["turn_id"], ref, fingerprint, ctx["instance_id"], ctx.get("project_id"),
                        ctx.get("project_name"), user, content, received_at))
            return {k:ctx[k] for k in ("project_id","project_name") if ctx.get(k)}

    _event_fields = ("sequence,event_ref,turn_id,session AS session_id,origin,user_id,user_text,"
                     "received_at,state,delivery_status,completed_at")

    def pending_events(self, ctx, session_id=None, *, origin=None, limit=32):
        role = _role(ctx)
        scope = origin if origin is not None else ctx.get("origin", "main")
        if ctx.get("origin") in ("main", "egg") and scope != ctx["origin"]:
            return []
        require(type(limit) is int and limit >= 0, "事件数量无效")
        sql = (f"SELECT {self._event_fields} FROM host_events WHERE role=? AND origin=? "
               "AND delivery_status='pending' AND user_id=?")
        args = [role, scope, ctx.get("user_id") or "local-user"]
        if session_id is not None:
            sql += " AND session=?"
            args.append(session_id)
        with self._transaction() as db:
            hidden=self._restricted(db,role)[0]
            return [dict(row) for row in db.execute(sql + " ORDER BY sequence DESC LIMIT ?", (*args, limit))
                    if row["user_text"] is not None and row["event_ref"] not in hidden]

    def raw_event(self, ctx, ref):
        with self._transaction() as db:
            row = db.execute(f"""SELECT {self._event_fields} FROM host_events
                                 WHERE role=? AND user_id=? AND origin=? AND event_ref=?
                                 ORDER BY (session=?) DESC,sequence DESC LIMIT 1""",
                             (_role(ctx), ctx.get("user_id") or "local-user", ctx.get("origin", "main"),
                              ref, ctx.get("session_id"))).fetchone()
            return dict(row) if row and ref not in self._restricted(db,_role(ctx))[0] else None

    def turn_by_assistant_message(self, ctx, session_id, assistant_message_id):
        role, user = _role(ctx), ctx.get("user_id") or "local-user"
        if ctx.get("origin") == "egg":
            return None
        with self._transaction() as db:
            row = db.execute("""SELECT turn_key FROM reply_basis_index WHERE role=? AND user_id=?
                                AND session_id=? AND assistant_message_id=?""",
                             (role, user, session_id, assistant_message_id)).fetchone()
            if row and row["turn_key"] not in self._restricted(db,role)[0]:
                turn = self._current(db, role, "turns", row["turn_key"], live_only=True)
                if (turn and turn.get("completed") == 1 and turn.get("origin") == "main"
                        and turn.get("status") != "revoked" and turn.get("user_id") == user
                        and turn.get("session_id") == session_id and turn.get("assistant_message_id") == assistant_message_id):
                    return turn
        return None

    def verify_event(self,ctx,ref,*,visible_receipt=False):
        with self._transaction() as db:
            row = db.execute("SELECT turn_id,event_ref,instance,state,project_id FROM host_events WHERE role=? AND session=? "
                             "AND origin=? ORDER BY sequence DESC LIMIT 1",
                             (_role(ctx),ctx["session_id"],ctx["origin"])).fetchone()
            require(row and row["turn_id"]==ctx["turn_id"] and row["event_ref"]==ref and
                    row["instance"]==ctx["instance_id"] and
                    (row["state"]=="current" or visible_receipt and row["state"]=="finished"),
                    "请求不属于当前用户回合","denied")
            require(not ctx.get("project_id") or not row["project_id"] or ctx["project_id"] == row["project_id"],
                    "本轮项目与初次登记不符","conflict")

    def current_epoch(self,ctx):
        with self._transaction() as db:
            return self._epoch(db,_role(ctx))

    def source_file_locations(self,ctx,turn_keys):
        """Resolve actual public turn filenames without reading the raw chat transcript."""
        keys = list(turn_keys)
        with self._transaction() as db:
            result = []
            for start in range(0,len(keys),256):
                batch = keys[start:start+256]
                slots = ",".join("?" for _ in batch)
                rows = db.execute(f"""SELECT h.key,h.revision,json_extract(v.value,'$.user_event_ref') AS ref,
                      json_extract(v.value,'$.session_id') AS session_id,json_extract(v.value,'$.turn') AS turn,
                      json_extract(v.value,'$.completed_at') AS completed_at FROM heads h
                      JOIN versions v USING (role,collection,key,revision)
                      WHERE h.role=? AND h.collection='turns' AND h.retired=0 AND h.key IN ({slots})
                      AND json_extract(v.value,'$.user_id')=? AND json_extract(v.value,'$.origin')='main'
                      AND json_extract(v.value,'$.completed')=1""",(_role(ctx),*batch,ctx["user_id"]))
                result.extend(dict(r) for r in rows)
            return result

    def role_snapshot(self, ctx):
        role = _role(ctx)
        with self._transaction() as db:
            result = {"role_id": role, "epoch": self._epoch(db, role)}
            for collection in ("profiles", "policies", "bindings", "grants", "batches", "clarifications",
                               "subconscious"):
                result[collection] = self._visible_records(db, role, collection)
            return result

    def rpc_receipt(self, ctx, op_id, request_hash):
        with self._transaction() as db:
            row = db.execute("SELECT request_hash,receipt FROM operations WHERE role=? AND op_id=?",
                             (_role(ctx), string(op_id, "op_id"))).fetchone()
            if row is None:
                return None
            require(row[0] is not None and row[0] == request_hash, "该操作标识已用于其他请求", "conflict")
            receipt = json.loads(row[1])
            return None if receipt.get("in_progress") else receipt

    @staticmethod
    def _unfinished_exports(db, role):
        rows = db.execute("SELECT job_id FROM exports WHERE role=? AND state IN ('pending','leased') ORDER BY seq",
                          (role,))
        return [row[0] for row in rows]

    def unfinished_exports(self, role_id):
        """Include live leases. An empty lease offer by itself does not prove that publication finished."""
        with self._transaction() as db:
            return self._unfinished_exports(db, string(role_id, "role_id"))

    def reserve_maintenance(self, ctx, op_id, request_hash):
        """Reserve the public operation ID and its initial set of exports, without advancing the role epoch."""
        role = _role(ctx)
        require(ctx.get("origin") == "worker", "维护操作需由宿主调度", "denied")
        string(op_id, "op_id")
        string(request_hash, "request_hash")
        with self._transaction(True) as db:
            old = db.execute("SELECT request_hash,receipt FROM operations WHERE role=? AND op_id=?",
                             (role,op_id)).fetchone()
            if old:
                require(old[0] == request_hash, "该操作标识已用于其他请求", "conflict")
                return json.loads(old[1])
            progress = {"op_id":op_id, "in_progress":True, "initial_exports":self._unfinished_exports(db,role)}
            db.execute("INSERT INTO operations VALUES (?,?,?,?,?)",
                       (role,op_id,"pending",request_hash,dump(progress)))
            return progress

    @staticmethod
    def _invalidate_hot(db, ctx, updated):
        role = _role(ctx)
        users = set()
        shared = False
        for (kind, key), (old, new) in updated.items():
            if kind == "profiles" and key == "current":
                shared |= set((old or {}).get("revoked_refs", ())) != set(new.get("revoked_refs", ()))
            if kind == "turns" and new.get("completed") and new.get("origin", "main") == "main":
                # A correction can commit before its source turn becomes a completed
                # public witness. Rebuild a provisional empty snapshot at that boundary.
                ref = new.get("user_event_ref")
                if ref and db.execute("SELECT 1 FROM active_terms WHERE role=? AND field='source' AND term=? LIMIT 1",
                                      (role, ref)).fetchone():
                    users.add(new.get("user_id", "local-user"))
            if kind == "feedback" or kind == "memories" or kind == "evidence" and old is not None:
                for row in filter(None, (old, new)):
                    user = row.get("user_id") or row.get("source_user") or (row.get("source") or {}).get("user_id")
                    users.add(user or ctx.get("user_id", "local-user"))
                    shared |= kind != "feedback" and user is None
        if shared:
            db.execute("UPDATE hot_memory_snapshots SET source_epoch=-1,top_memories_json='[]' WHERE role=? AND snapshot_version>0", (role,))
        for user in users:
            db.execute("UPDATE hot_memory_snapshots SET source_epoch=-1,top_memories_json='[]' "
                       "WHERE role=? AND user_id=? AND snapshot_version>0", (role, user))

    @staticmethod
    def _sequence_key(role, collection, session):
        return hashlib.sha256(dump([role, collection, session]).encode()).hexdigest()

    def _next_turn_number(self, db, role, collection, session_id):
        key = self._sequence_key(role, collection, session_id)
        stored = self._current(db, role, "_turn_sequence", key)
        high = stored if type(stored) is int and stored > 0 else 0
        if not high and db.execute(
                "SELECT 1 FROM operations WHERE role=? AND json_extract(receipt,'$.erased')=1 LIMIT 1",
                (role,)).fetchone():
            # Legacy erasure can destroy even the session identity. Reserve a
            # conservative gap once. The erased maximum is unknowable.
            high = self._epoch(db, role)
        for raw, in db.execute("SELECT value FROM versions WHERE role=? AND collection=? "
                               "AND json_extract(value,'$.session_id')=?", (role, collection, session_id)):
            row = json.loads(raw)
            for name in ("turn", "turn_seq"):
                n = row.get(name)
                if type(n) is int and n > high:
                    high = n
        return high + 1

    def next_turn_number(self, ctx, collection):
        require(collection in ("turns", "egg_turns"), "invalid turn collection")
        with self._transaction() as db:
            return self._next_turn_number(db, _role(ctx), collection, string(ctx.get("session_id"), "session_id"))

    def _reserve_turn(self, db, role, collection, key, item, epoch):
        value = item["value"]
        session = string(value.get("session_id"), "session_id")
        n = self._next_turn_number(db, role, collection, session)
        require(all(type(value.get(k)) is int and value[k] == n for k in ("turn", "turn_seq")),
                "turn sequence changed", "conflict")
        require(not db.execute("SELECT 1 FROM heads WHERE role=? AND collection=? AND key=?",
                               (role, collection, key)).fetchone() and not db.execute(
                "SELECT 1 FROM versions WHERE role=? AND collection=? AND key=? LIMIT 1",
                (role, collection, key)).fetchone(), "turn already exists", "conflict")
        scope = self._sequence_key(role, collection, session)
        db.execute("INSERT INTO heads VALUES (?, '_turn_sequence', ?, 1, 0) "
                   "ON CONFLICT(role,collection,key) DO UPDATE SET revision=revision+1", (role, scope))
        db.execute("INSERT INTO versions SELECT role,collection,key,revision,?,? FROM heads "
                   "WHERE role=? AND collection='_turn_sequence' AND key=?", (epoch, dump(n), role, scope))

    def commit(self, ctx, changeset):
        role = _role(ctx)
        require(isinstance(changeset, dict), "无效事务")
        op = string(changeset.get("op_id"), "op_id")
        fingerprint = hashlib.sha256(dump(changeset).encode("utf-8")).hexdigest()
        with self._transaction(True) as db:
            cached = db.execute("SELECT digest,receipt,request_hash FROM operations WHERE role=? AND op_id=?",
                                (role, op)).fetchone()
            reserved = cached and cached[0] == "pending"
            if reserved:
                require(cached[2] == changeset.get("request_hash"), "该操作标识已用于其他请求", "conflict")
            elif cached:
                require(cached[0] == fingerprint, "操作标识复用但内容不同", "conflict")
                return json.loads(cached[1])
            epoch = self._epoch(db, role)
            expected = changeset.get("expected_epoch")
            require(type(expected) is int and expected >= 0, "缺少合法角色版本")
            require(epoch == expected, "角色版本已变化", "conflict")
            for item in changeset.get("preconditions", []):
                collection, key = _collection(item.get("collection")), string(item.get("key"), "key")
                row = db.execute("SELECT revision FROM heads WHERE role=? AND collection=? AND key=?",
                                 (role, collection, key)).fetchone()
                require("revision" in item and (row[0] if row else None) == item["revision"],
                        "记录版本已变化", "conflict")
            changes = changeset.get("changes")
            require(isinstance(changes, list), "changes 须为数组")
            from .media_family import expand
            exports = list(changeset.get("export_keys", []))
            if request := changeset.get("annotation_request"):
                require(self.ledger_index.send_gate.owner==threading.get_ident(),"缺少写入授权","denied")
                from ..ledger.annotations import append_annotations_tx
                changes = [*changes,*append_annotations_tx(db,self,ctx,request)]
            changes = expand(self,db,ctx,changes,exports)
            from .utterance_privacy import cascade
            changes = cascade(self, db, role, changes, exports)
            updated, revisions = {}, {}
            for item in changes:
                collection, key = _collection(item.get("collection")), string(item.get("key"), "key")
                require((collection, key) not in updated, "事务中存在重复写键")
                previous = self._current(db, role, collection, key)
                if collection in ("turns", "egg_turns") and item.get("operation") == "upsert":
                    incoming = item.get("value") or {}
                    if item.get("create_turn") or (
                        previous is None and incoming.get("turn_ref") == key
                        and incoming.get("completed") is True and "turn_seq" in incoming
                    ):
                        self._reserve_turn(db, role, collection, key, item, epoch + 1)
                    elif (previous is not None and previous.get("completed") is True
                          and previous.get("turn_ref") == key and "turn_seq" in previous):
                        hidden, objects = self._restricted(db, role)
                        require(key not in hidden and (collection, key) not in objects,
                                "turn restricted by governance", "conflict")
                        require(
                            all(
                                k in incoming
                                and type(incoming[k]) is type(previous[k])
                                and incoming[k] == previous[k]
                                for k in ("turn", "turn_seq", "session_id")
                                if k in previous
                            )
                            and incoming.get("turn_ref") == key,
                            "turn identity changed", "conflict",
                        )
                value = self._write(db, ctx, collection, key, item, previous, epoch + 1, changeset)
                updated[collection, key] = (previous, value)
                if collection == "memories" and ("graylist" in value or previous and "graylist" in previous):
                    from persona_memory.app.telemetry import graylist_transition
                    graylist_transition(db, ctx, previous, value)
                revisions.setdefault(collection, {})[key] = value["revision"]
            if changeset.get("regression_case"):
                from persona_memory.app.regression_capture import persist
                persist(db, ctx, changeset["regression_case"])
            self._check_evidence(db, role, changeset.get("evidence_refs", []))
            self._sync_network(db,ctx,updated,changeset)
            self._invalidate_hot(db, ctx, updated)
            kinds = {collection for collection,key in updated}
            # Keep association updates and their exports in the same transaction as
            # corrections, merges, expiry and archival; failed/retried writes stay atomic.
            source_changed = any(kind=="evidence" and previous is not None
                                 for (kind,_),(previous,_) in updated.items())
            rebuild = "memories" in kinds or ("profiles","current") in updated or source_changed
            if rebuild or "turns" in kinds or (not changes and ctx.get("origin")=="worker"):
                self._index_associations(db,ctx,updated,exports,epoch+1,changeset,rebuild)
                self._refresh_worknotes(db,ctx,updated,exports,epoch+1,changeset)
            if changeset.get("correction_metric"):
                from persona_memory.app.telemetry import increment
                increment(db,ctx,changeset["correction_metric"])
            if changeset.get("validator_downgrades"):
                from persona_memory.app.telemetry import increment
                remaining=changeset["validator_downgrades"]
                require(type(remaining) is int and remaining>0,"invalid validator counter")
                while remaining:
                    delta=min(100,remaining)
                    increment(db,ctx,"validator_downgrades",delta)
                    remaining-=delta
            jobs = self._queue(db, role, exports, updated)
            epoch += bool(updated or changeset.get("network_links"))
            db.execute("INSERT INTO roles VALUES (?,?) ON CONFLICT(role) DO UPDATE SET epoch=excluded.epoch",
                       (role, epoch))
            receipt = {"op_id": op, "epoch": epoch, "revisions": revisions, "export_job_ids": jobs}
            if "rpc_result" in changeset:
                receipt["rpc_result"] = changeset["rpc_result"]
            if reserved:
                db.execute("UPDATE operations SET digest=?,receipt=? WHERE role=? AND op_id=?",
                           (fingerprint,dump(receipt),role,op))
            else:
                db.execute("INSERT INTO operations VALUES (?,?,?,?,?)",
                           (role, op, fingerprint, changeset.get("request_hash"), dump(receipt)))
            return receipt

    def _sync_network(self,db,ctx,updated,changeset):
        role=ctx["role_id"]
        cards={k for kind,k in updated if kind=="memories"}
        targets=set()
        for (kind,key),(old,new) in updated.items():
            if kind=="feedback":
                targets.update(row["target"] for row in (old,new) if row and row.get("target"))
            if (kind,key)==("profiles","current"):
                targets.update(set((old or {}).get("revoked_refs",())) ^ set(new.get("revoked_refs",())))
        links=changeset.get("network_links",[])
        if not (cards or targets or links):return
        cards.update(network.affected_ids(db,role,targets))
        blocked=set((self._current(db,role,"profiles","current") or {}).get("revoked_refs",()))
        muted_by_user={}
        for row in self._records(db,role,"feedback").values():
            if row.get("mute") or row.get("wrong"):
                muted_by_user.setdefault(row.get("user_id","local-user"),set()).add(row["target"])
        blocked=network.affected_ids(db,role,blocked)
        for owner,refs in muted_by_user.items():
            for mid in network.affected_ids(db,role,refs):
                mem=self._current(db,role,"memories",mid)
                if mem and (mem.get("source_user") or (mem.get("source") or {}).get("user_id","local-user"))==owner:
                    blocked.add(mid)
        for mid in sorted(cards):
            mem=self._current(db,role,"memories",mid)
            if mem:
                network.sync_node_visibility(db,role,mid,mem["storage"],mem["status"],blocked)
                if mem.get("user_record") and mem["status"] != "current":
                    network.disconnect_nodes(db, role, [mid])
        for link in links:
            require(ctx.get("origin")=="worker","只有后台整理可以提交关系","denied")
            network.upsert_link(db,role,at=ctx["at"],muted_ids=blocked,**link)

    def _check_evidence(self, db, role, refs):
        require(isinstance(refs, list), "evidence_refs 须为数组")
        hidden=self._restricted(db,role)[0] if refs else ()
        for ref in refs:
            string(ref, "evidence_ref")
            require(ref not in hidden, "证据授权已失效", "denied")
            row = db.execute("SELECT 1 FROM heads WHERE role=? AND collection IN ('turns','evidence') "
                             "AND key=? AND retired=0 LIMIT 1", (role, ref)).fetchone()
            require(row, "事务证据尚未登记", "conflict")

    @staticmethod
    def _user_graph_key(user):
        return "user-"+hashlib.sha256(user.encode("utf8")).hexdigest()[:24]

    def _association_catalogue(self, db, role):
        from persona_memory.associations import catalogue
        memories = [json.loads(raw) for (raw,) in db.execute("SELECT value FROM active_docs WHERE role=?", (role,))]
        current = self._current(db,role,"profiles","current") or {}
        from persona_memory.retrieval.inline_text import personal_evidence
        evidence=personal_evidence(self._records(db,role,"evidence"),self._records(db,role,"turns").values())
        return catalogue(role,(m for m in memories if not m.get("user_record") and m.get("attachment",{}).get("host_type")!="inline_text"),
                         evidence,current.get("revoked_refs",()))

    def _index_associations(self, db, ctx, updated, exports, epoch, changeset, rebuild):
        from persona_memory.associations import published_groups
        role = _role(ctx)
        existing = self._records(db,role,"associations")
        families = {}
        for raw, in db.execute("SELECT value FROM active_docs WHERE role=? AND json_type(value,'$.chunk_ids')='array'",(role,)):
            parent=json.loads(raw)
            if not parent.get("attachment_hidden"):
                families.setdefault(parent["attachment"]["source_user"],{})[parent["memory_id"]]=parent["chunk_ids"]
        if rebuild or not existing:
            if not existing and not db.execute("SELECT 1 FROM active_docs WHERE role=? LIMIT 1",(role,)).fetchone():
                return
            indexes = self._association_catalogue(db,role)
        else:
            indexes = {v["user_id"]:v["groups"] for v in existing.values()}
        for user in set(indexes) | set(families) | {v["user_id"] for v in existing.values()}:
            key = self._user_graph_key(user)
            groups = indexes.get(user,{})
            previous = existing.get(key)
            value = {"user_id":user, "groups":groups, "attachment_families":families.get(user,{}), "as_of":ctx.get("at")}
            old_public = published_groups(previous) if previous else {}
            new_public = published_groups(value)
            if previous and previous["groups"]==groups and previous.get("attachment_families",{})==families.get(user,{}) and old_public==new_public:
                continue
            item = {"operation":"upsert", "value":value}
            value = self._write(db,ctx,"associations",key,item,previous,epoch,changeset)
            updated["associations",key] = previous,value
            if old_public != new_public:
                exports.append({"object_kind":"association","object_id":key})

    def _refresh_worknotes(self, db, ctx, updated, exports, epoch, changeset):
        from persona_memory.app.worker_files import projected_entries
        role = _role(ctx)
        notes = self._records(db,role,"worknotes")
        if not notes or not ctx.get("at"):
            return
        evidence = self._records(db,role,"evidence")
        memories = {k:json.loads(v) for k,v in db.execute("SELECT key,value FROM active_docs WHERE role=?", (role,))}
        blocked = (self._current(db,role,"profiles","current") or {}).get("revoked_refs",())
        for key,previous in notes.items():
            if ("worknotes",key) in updated or previous.get("status")=="revoked":
                continue
            visible = projected_entries(previous,memories,evidence,ctx["at"],blocked)
            if visible == previous["visible"]:
                continue
            item = {"operation":"upsert","value":{**previous,"visible":visible}}
            value = self._write(db,ctx,"worknotes",key,item,previous,epoch,changeset)
            updated["worknotes",key] = previous,value
            exports.append({"object_kind":"worknote","object_id":key})

    def association_groups(self, ctx):
        from persona_memory.associations import live_groups
        role, user = _role(ctx), ctx["user_id"]
        with self._transaction() as db:
            value = self._current(db,role,"associations",self._user_graph_key(user))
            # Existing installations can consult prior memories even before their first write.
            groups = value["groups"] if value else self._association_catalogue(db,role).get(user,{})
            pool = self._candidate_pool(db, ctx, ctx["at"])
            return live_groups(groups, ctx, visible=pool.get)

    def _write(self, db, ctx, collection, key, item, previous, epoch, changeset):
        role, op = ctx["role_id"], item.get("operation")
        require(op in {"upsert", "retire"}, "无效变更操作")
        if ctx.get("origin") == "egg":
            require(collection in {"egg_turns", "bindings", "grants", "subconscious"},
                    "彩蛋台词不能写入主线记录", "denied")
            if collection=="subconscious":
                require(key not in {"will","mood","current"},"彩蛋不能修改角色或记忆模型的状态","denied")
        incoming = item.get("value", {})
        require(isinstance(incoming, dict), "value 须为对象")
        require(incoming.get("role_id", role) == role, "跨角色写入", "denied")
        revision = previous["revision"] + 1 if previous else 1
        if op == "retire":
            require(previous is not None, "无法停用不存在的记录", "not_found")
            value = {**previous, **incoming, "status": "revoked"}
        else:
            value = dict(incoming)
        value.update(role_id=role, revision=revision)
        if collection == "turns":
            require(value.get("origin", "main") == "main" and value.get("completed", True) is True,
                    "回合只能来自已完成的主线", "denied")
        if collection == "evidence":
            origin, speaker = value.get("origin", "main"), value.get("speaker", "user")
            main = origin == "main" and speaker == "user" and value.get("completed", True) is True
            handwritten = origin == "initial" and speaker == "user" and value.get("source_hash")
            reflection = origin == "worker" and speaker == "worker" and value.get("confirmed") is True
            require(main or (ctx.get("origin") == "worker" and (handwritten or reflection)),
                    "证据来源不符合业务范围", "denied")
            if previous:
                for field in ("origin", "text", "quote", "speaker", "session_id", "turn_id", "user_event_ref", "project_id"):
                    if field in previous:
                        require(previous[field] == value.get(field), "事件原话不可覆盖", "conflict")
        if collection == "egg_turns":
            require(value.get("origin", "egg") == "egg", "彩蛋来源不符", "denied")
        if collection in ("turns", "egg_turns") and value.get("completed") is True:
            identifiers = {field: value[name] for field, name in (("turn_id", "turn_id"), ("event_ref", "user_event_ref"))
                           if value.get(name)}
            if identifiers:
                origin = value.get("origin", "egg" if collection == "egg_turns" else "main")
                user = value.get("user_id") or ctx.get("user_id") or "local-user"
                db.execute("""UPDATE host_events SET state='finished',delivery_status='completed',completed_at=?,
                                  user_id=coalesce(user_id,?),user_text=coalesce(user_text,?),received_at=coalesce(received_at,?)
                              WHERE role=? AND session=? AND origin=? AND (user_id IS NULL OR user_id=?) AND """
                           + " AND ".join(f"{field}=?" for field in identifiers),
                           (value.get("completed_at") or ctx.get("at"), user, value.get("user_text"),
                            value.get("received_at") or value.get("user_spoken_at") or value.get("at") or ctx.get("at"),
                            role, value.get("session_id"), origin, user, *identifiers.values()))
        if collection == "turns":
            if previous:
                # Use the previous composite key; a host can replace or remove its message ID.
                db.execute("""DELETE FROM reply_basis_index WHERE role=? AND user_id=? AND session_id=?
                              AND assistant_message_id=? AND turn_key=?""",
                           (role, previous.get("user_id"), previous.get("session_id"),
                            previous.get("assistant_message_id"), key))
                db.execute("DELETE FROM assistant_speech_drawer WHERE role=? AND turn_key=?", (role, key))
            if (op != "retire" and value.get("status") != "revoked" and value.get("origin") == "main"
                    and value.get("completed") is True):
                self._index_public_reply(db, role, key, value, ctx.get("at"))
        if collection == "memories":
            require(value.get("memory_id", key) == key, "稳定 ID 不匹配")
            value["memory_id"] = key
            if previous and previous.get("attachment") and value.get("body")!=previous["body"]:
                require(ctx.get("origin")=="main" and changeset["op_id"]==key+"-annotate"
                        and value.get("attachment",{}).get("sha256")==previous["attachment"]["sha256"],
                        "附件批注只能来自该附件的识别或摘录","denied")
            value.setdefault("status", "current")
            value.setdefault("storage", "active")
            require(value["status"] in {"current", "superseded", "revoked", "expired"} and
                    value["storage"] in {"active", "archived"}, "无效的记忆状态或归属")
            require(value.get("kind") in {"event", "fact", "preference", "agreement"}, "无效记忆类型")
            require(isinstance(value.get("body"), str), "正文应为文本")
            from persona_memory.policy.api import SUMMARY, TOKENIZER, summary_token_count
            summary_version = value.get("summary_version", SUMMARY)
            summary = value["body"] if summary_version == SUMMARY else value.get("summary")
            require(isinstance(summary, str), "须附上对应版本的摘要")
            value.update(summary_version=summary_version, tokenizer_version=TOKENIZER,
                         summary_token_count=summary_token_count(summary, TOKENIZER))
            source = value.get("source") or {}
            require(not isinstance(source, dict) or source.get("origin", "main") == "main",
                    "彩蛋和后台台词不构成主线经历", "denied")
            n = value.get("confirmations_after_creation", 0)
            require(type(n) is int and n >= 0, "无效确认次数")
            old_n = (previous or {}).get("confirmations_after_creation", 0)
            if previous and n > old_n:
                refs = changeset.get("evidence_refs") or []
                source_ref = value.get("last_confirmation_ref") or (refs[-1] if refs else None)
                require(n == old_n + 1 and source_ref in refs, "确认增量需要对应的用户证据")
                try:
                    db.execute("INSERT INTO confirmations VALUES (?,?,?)", (role, key, source_ref))
                except sqlite3.IntegrityError as exc:
                    raise StoreError("conflict", "此记忆已经使用过该回合的确认") from exc
            current_policy = self._current(db, role, "policies", "current") or {}
            catalog = ctx.get("topic_catalog") or current_policy.get("topic_catalog") or current_policy.get("topic_table")
            write_index(db, role, key, value, previous, catalog)
            index_speech_refs(db, role, value)
            self._write_lineage(db, role, key, value)
        if collection == "policies" and key == "current":
            self._update_topics(db, role, previous or {}, value)
        db.execute("INSERT INTO versions VALUES (?,?,?,?,?,?)",
                   (role, collection, key, revision, epoch, dump(value)))
        db.execute("INSERT INTO heads VALUES (?,?,?,?,?) ON CONFLICT(role,collection,key) DO UPDATE SET "
                   "revision=excluded.revision,retired=excluded.retired",
                   (role, collection, key, revision, int(op == "retire" or value.get("status") == "revoked")))
        return value

    @staticmethod
    def _update_topics(db, role, previous, current):
        old = previous.get("topic_catalog") or previous.get("topic_table")
        new = current.get("topic_catalog") or current.get("topic_table")
        if new == old:
            return
        for area in ("active", "archive"):
            for doc in db.execute(f"SELECT key,value FROM {area}_docs WHERE role=?", (role,)):
                key, value = doc[0], json.loads(doc[1])
                target = {term for field, term in memory_terms(value, new) if field == "topic"}
                stored = {r[0] for r in db.execute(f"SELECT term FROM {area}_terms WHERE "
                                                    "role=? AND field='topic' AND key=?", (role, key))}
                db.executemany(f"DELETE FROM {area}_terms WHERE role=? AND field='topic' AND key=? AND term=?",
                               ((role, key, term) for term in stored-target))
                db.executemany(f"INSERT INTO {area}_terms VALUES (?,'topic',?,?)",
                               ((role, term, key) for term in target-stored))

    @staticmethod
    def _queue(db, role, requested, updated):
        result = []
        for ref in requested:
            require(isinstance(ref, dict), "导出键须为对象")
            kind, object_id = ref.get("object_kind"), string(ref.get("object_id"), "object_id")
            collection = EXPORT_COLLECTION.get(kind)
            require((collection, object_id) in updated, "导出须引用同一事务写入的业务对象")
            _, value = updated[collection, object_id]
            from persona_memory.workspaces.layout import relative_path
            prior = db.execute("SELECT new_path FROM exports WHERE role=? AND collection=? AND object_id=? "
                               "ORDER BY revision DESC LIMIT 1", (role,collection,object_id)).fetchone()
            old_path = prior[0] if prior else None
            new_path = relative_path(kind, object_id, value)
            if new_path:
                owner = db.execute("SELECT 1 FROM exports WHERE role=? AND new_path=? COLLATE NOCASE "
                                   "AND (collection<>? OR object_id<>?) LIMIT 1",
                                   (role, new_path, collection, object_id)).fetchone()
                require(not owner, "export path already owned", "conflict")
            job_id = "x-" + uuid.uuid4().hex
            db.execute("INSERT INTO exports(job_id,role,kind,object_id,collection,revision,old_path,new_path)"
                       " VALUES (?,?,?,?,?,?,?,?)",
                       (job_id, role, kind, object_id, collection, value["revision"], old_path, new_path))
            result.append(job_id)
        return result

    def _archive_targets(self, db, ctx, at):
        """Validate against persisted scope before the first reference to an archive table."""
        role = _role(ctx)
        access = ctx.get("access") or {}
        scope = access.get("scope")
        require(scope in {"archive_scoped", "worker_dedup"}, "无读取授权", "denied")
        for field in ("role_id", "session_id", "turn_id", "origin"):
            require(ctx.get(field) and access.get(field) == ctx[field], "无读取授权", "denied")
        require(ctx.get("instance_id") == access.get("instance_id"), "无读取授权", "denied")
        if scope == "worker_dedup":
            binding = self._current(db, role, "grants", access.get("job_id"))
        else:
            binding = self._current(db, role, "bindings", access.get("main_session_id", ctx["session_id"]))
        require(binding and binding.get("status") != "revoked", "无读取授权", "denied")
        target = access.get("target_event_id")
        require(target and binding.get("target_event_id") == target, "无读取授权", "denied")
        if binding.get("grant_id"):
            require(access.get("grant_id") == binding["grant_id"], "无读取授权", "denied")
        from persona_memory.sessions.api import authorize
        request = {**access, "purpose": "worker_dedup" if scope == "worker_dedup" else "deep_reply"}
        require(authorize(binding, request, at).get("allowed") is True, "无读取授权", "denied")
        rows = db.execute("SELECT key FROM archive_terms WHERE role=? AND field='source' AND term=?",
                          (role, target))
        return {row[0] for row in rows}

    def get_records(self, ctx, ids):
        role = _role(ctx)
        require(isinstance(ids, (list, tuple)), "ids 须为列表")
        with self._transaction() as db:
            scope = (ctx.get("access") or {}).get("scope", "active")
            targets = (self._archive_targets(db, ctx, ctx.get("at")) if scope != "active" else set())
            result = []
            for key in dict.fromkeys(ids):
                string(key, "memory_id")
                area = "archive" if key in targets else "active"
                row = db.execute(f"SELECT value FROM {area}_docs WHERE role=? AND key=?",
                                 (role, key)).fetchone()
                if row:
                    value = json.loads(row[0])
                    if self._enumerable(db, ctx, value) and (not ctx.get("at") or apply_validity(value, ctx["at"])):
                        result.append(value)
            return result

    def for_restore(self, ctx, source_ref):
        """Controller supplies this capability only after resolving a direct user's restore request."""
        role, access = _role(ctx), ctx.get("access") or {}
        require(ctx.get("origin") == "main" and access.get("scope") == "manual_restore"
                and isinstance(source_ref, str) and source_ref and access.get("target_event_id") == source_ref,
                "无恢复授权", "denied")
        for field in ("role_id", "session_id", "turn_id"):
            require(ctx.get(field) and ctx[field] == access.get(field), "无恢复授权", "denied")
        with self._transaction() as db:
            rows = db.execute("SELECT d.value FROM archive_terms t JOIN archive_docs d USING(role,key) "
                              "WHERE t.role=? AND t.field='source' AND t.term=? ORDER BY t.key", (role, source_ref))
            return [json.loads(row[0]) for row in rows]

    def for_rescore(self, ctx, pending_version):
        """Internal rule-publishing worker. The pending policy must already be committed."""
        role = _role(ctx)
        require(ctx.get("origin") == "worker" and isinstance(pending_version, str) and pending_version,
                "规则重算未获授权", "denied")
        with self._transaction() as db:
            policy = self._current(db, role, "policies", "pending")
            require(policy and policy.get("policy_version") == pending_version and
                    policy.get("status") == "pending" and not policy.get("retired"),
                    "规则重算未获授权", "denied")
            at = ctx.get("at")
            timestamp(at)
            rows = db.execute("SELECT value FROM archive_docs WHERE role=? AND status='current' ORDER BY key",
                              (role,))
            return [value for row in rows if apply_validity(value := json.loads(row[0]), at)]

    def _policy(self, db, ctx):
        if ctx.get("policy"):
            return ctx["policy"]
        index = self._records(db, _role(ctx), "policies")
        head = index.get("current")
        if head and head.get("status", "current") in {"current", "active", "published"}:
            return head
        policies = list(index.values())
        return next((p for p in reversed(policies)
                     if p.get("status", "current") in {"current", "active", "published"}), None)

    @staticmethod
    def _card_owner_role(db, role, memory):
        owner = memory.get("owner_role")
        if owner is None:
            row = db.execute("SELECT owner_role FROM memory_lineage WHERE role=? AND memory_id=?",
                             (role, memory["memory_id"])).fetchone()
            owner = row[0] if row else None
        return owner

    @staticmethod
    def _named_owner(memory, query):
        name = (memory.get("owner_name") or "").strip()
        bare = name.removeprefix("我的") if name.startswith("我的") else name.removeprefix("我")
        return bool(name and (name in query or len(bare.strip()) >= 2 and bare.strip() in query))

    def _speaker_projection(self, db, ctx, query_text=""):
        """Resolve unlabelled historical rows from their registered events, without republishing them."""
        from persona_memory.consolidation.grounding import direct_statement
        witnesses = {}
        def witness(ref):
            if ref not in witnesses:
                witnesses[ref] = self._mood_witness(db, ctx, ref) or {}
            return witnesses[ref]

        def legacy_speaker(memory, source):
            refs = memory.get("evidence_refs") or []
            assistant = source.get("assistant_event_ref")
            user = source.get("user_event_ref")
            ref = source.get("ref")
            if source.get("user_id", ctx["user_id"]) != ctx["user_id"] or source.get("origin", "main") != "main":
                return "unknown"
            legacy_ref = None
            if source.get("session_id") and source.get("user_event_seq") is not None:
                legacy_ref = f"{source['session_id']}/{source['user_event_seq']}"
                if not refs:
                    refs = [legacy_ref]
            if assistant and (not user or ref == assistant):
                turn_keys = [source.get("turn_ref"), *refs]
                if not source.get("turn_ref") and source.get("session_id"):
                    # Legacy rows may have kept only the event ID. Require a unique match in its original chat.
                    candidates = db.execute("""SELECT h.key FROM heads h JOIN versions v
                        USING(role,collection,key,revision) WHERE h.role=? AND h.collection='turns'
                        AND json_extract(v.value,'$.session_id')=? AND json_extract(v.value,'$.assistant_event_ref')=?
                        LIMIT 2""", (ctx["role_id"], source["session_id"], assistant)).fetchall()
                    if len(candidates) == 1:
                        turn_keys.append(candidates[0][0])
                for key in dict.fromkeys(turn_keys):
                    if not key:
                        continue
                    turn = self._current(db, ctx["role_id"], "turns", key) or {}
                    if (turn.get("completed") and turn.get("origin") == "main"
                            and turn.get("status", "current") == "current"
                            and turn.get("assistant_event_ref") == assistant
                            and turn.get("user_id") == ctx["user_id"]
                            and source.get("session_id", turn["session_id"]) == turn["session_id"]
                            and turn.get("completed_at") and timestamp(turn["completed_at"]) <= timestamp(ctx["at"])
                            and ref in (None, assistant) and witness(turn["user_event_ref"]).get("text")
                            and (key in refs or direct_statement(turn.get("assistant_text", ""), memory["body"]))):
                        return "assistant"
                return "unknown"
            if not refs and user and ref in (None, user):
                hit = witness(user)
                atoms = [a.get("value") for a in memory.get("attributes", ()) if a.get("evidence") == user]
                if (hit.get("text") and source.get("session_id", hit["session_id"]) == hit["session_id"]
                        and any(isinstance(v, str) and direct_statement(hit["text"], v)
                                for v in [memory.get("body"), *atoms])):
                    return "user"
            if (assistant and ref != user or not refs or user and user not in refs
                    or ref and ref not in refs):
                return "unknown"
            for key in refs:
                hit = witness(key)
                # Restrictions on quoting the whole turn (e.g. a retired
                # sibling) do not change the author of this eligible memory.
                if (not hit.get("text")
                        or not any(m["memory_id"] == memory["memory_id"] for m, _ in hit["memories"])):
                    # Pre-host-event SQLite libraries used session/sequence and a
                    # public evidence head instead of persisting a whole turn.
                    ev = self._current(db, ctx["role_id"], "evidence", key) or {}
                    atoms = [a.get("value") for a in memory.get("attributes", ()) if a.get("evidence") == key]
                    if (key != legacy_ref or ev.get("ref") != key or ev.get("speaker") != "user"
                            or ev.get("role_id") != ctx["role_id"] or ev.get("origin", "main") != "main"
                            or ev.get("user_id", "local-user") != ctx["user_id"] or ev.get("session_id") or ev.get("turn_id")
                            or ev.get("status", "current") != "current" or ev.get("completed") is False
                            or not ev.get("at") or timestamp(ev["at"]) > timestamp(ctx["at"])
                            or not ev.get("text") or not any(isinstance(v, str) and direct_statement(ev["text"], v)
                                                            for v in [memory.get("body"), *atoms])):
                        return "unknown"
            return "user"

        def project(memory):
            from .utterance_privacy import visible
            if ctx.get("origin") == "worker" and memory.get("assistant_record"):
                return None
            if memory.get("user_record") and not visible(self, db, ctx, memory):
                return None
            if memory.get("assistant_record"):
                source = memory["source"]
                turn = self._current(db, ctx["role_id"], "turns", source["turn_ref"], live_only=True) or {}
                if (turn.get("status", "current") != "current" or not turn.get("completed")
                        or turn.get("assistant_event_ref") != source["ref"]):
                    return None
                # A documented card for the same assistant event owns its lifecycle.
                # A raw transcript must not resurrect that card after mute or withdrawal.
                curated = db.execute("""SELECT 1 FROM memory_source_keys k JOIN heads h
                    ON h.role=k.role AND h.collection='memories' AND h.key=k.key
                    JOIN versions v ON v.role=h.role AND v.collection=h.collection AND v.key=h.key AND v.revision=h.revision
                    WHERE k.role=? AND k.ref=? AND coalesce(json_extract(v.value,'$.assistant_record'),0)=0
                    AND json_extract(v.value,'$.source.speaker')='assistant' LIMIT 1""",
                    (ctx["role_id"],source["ref"])).fetchone()
                if curated:
                    return None
            if memory.get("entry_role") == "plan" or query_text and memory.get("kind") == "event":
                owner = self._card_owner_role(db, ctx["role_id"], memory)
                if owner == "third_party" and not memory.get("owner_name") and query_text:
                    row = db.execute("SELECT owner_name FROM memory_lineage WHERE role=? AND memory_id=?",
                                     (ctx["role_id"], memory["memory_id"])).fetchone()
                    if row and row[0]:
                        memory = {**memory, "owner_name":row[0], "owner_role":owner}
                if owner == "uncertain" or owner == "third_party" and not self._named_owner(memory, query_text):
                    return None
            if memory.get("attachment"):
                return {**memory,"speaker":"unknown"}
            source = memory.get("source")
            source = source if isinstance(source, dict) else {}
            labels = {label for label in (memory.get("speaker"), source.get("speaker")) if label}
            if labels:
                author = next(iter(labels)) if len(labels) == 1 and labels <= {"user", "assistant"} else "unknown"
            else:
                author = legacy_speaker(memory, source)
            return {**memory, "speaker": author, "source": {**source, "speaker": author}}
        return project

    def _hidden_targets(self, db, role, user):
        from ..app.runtime_authority import generation
        from .source_governance import version
        epoch = self._epoch(db, role), version(db,role), generation()
        cached = self._visibility_cache.get((role, user))
        if not self._writing and cached is not None and cached[0] == epoch:
            return cached[1]
        targets = {r["target"] for r in self._records(db, role, "feedback").values()
                   if r.get("user_id", "local-user") == user and (r.get("mute") or r.get("wrong"))}
        targets.update((self._current(db, role, "profiles", "current") or {}).get("revoked_refs", ()))
        hidden = frozenset(network.affected_ids(db, role, targets)) | self._restricted(db,role)[0]
        # Never publish uncommitted data under the preceding epoch.
        if not self._writing:
            self._visibility_cache[role, user] = (epoch, hidden)
        return hidden

    def hidden_targets(self, ctx):
        with self._transaction() as db:
            return self._hidden_targets(db, _role(ctx), ctx.get("user_id", "local-user"))

    def _candidate_pool(self, db, ctx, at, area="active", *, query_text=""):
        role = _role(ctx)
        access = {**ctx, "at": at, "user_id": ctx.get("user_id", "local-user")}
        muted = self._hidden_targets(db, role, access["user_id"])
        project = (self._speaker_projection(db, access, query_text) if area == "active" else
                   lambda row: row if self._enumerable(db, access, row) else None)
        from persona_memory.provenance import project_fields
        project_id = project_fields(ctx.get("project_id")).get("project_id")
        return CandidatePool(db, area, role, at, muted, project, access["user_id"], project_id=project_id)

    def _network_owner(self,db,ctx,memory):
        user=ctx.get("user_id","local-user")
        owner=memory.get("source_user") or (memory.get("source") or {}).get("user_id")
        if owner is not None and owner!=user:return False
        refs=memory.get("evidence_refs",())
        sources=[self._current(db,_role(ctx),"evidence",ref) for ref in refs]
        return all(ev is None or ev.get("user_id","local-user")==user and ev.get("origin","main")=="main"
                   and ev.get("status","current")=="current" for ev in sources) and (owner==user or bool(sources) and all(sources))

    def dialogue_turn_order(self, ctx, sessions):
        """Keep hidden positions in the timeline. Return only usable positions and their immediate successor."""
        if not sessions:
            return {}
        user = ctx.get("user_id") or "local-user"
        args = (_role(ctx), user, dump(sorted(sessions)))
        now = timestamp(ctx["at"])
        times, public = {}, set()
        with self._transaction() as db:
            for sid, tid, at in db.execute("""SELECT session, turn_id, received_at FROM host_events
                    WHERE role=? AND user_id=? AND origin='main' AND session IN (SELECT value FROM json_each(?))
                    AND received_at IS NOT NULL""", args):
                times[sid, tid] = timestamp(at)
            rows = db.execute("""SELECT json_extract(v.value,'$.session_id'),json_extract(v.value,'$.turn_id'),
                    json_extract(v.value,'$.at'), (h.retired=0 AND coalesce(json_extract(v.value,'$.status'),'current')='current'
                    AND json_extract(v.value,'$.completed')=1 AND coalesce(json_extract(v.value,'$.public'),1)=1
                    AND coalesce(json_extract(v.value,'$.user_record_public'),1)=1
                    AND coalesce(json_extract(v.value,'$.private'),0)=0 AND coalesce(json_extract(v.value,'$.local_only'),0)=0
                    AND coalesce(json_extract(v.value,'$.sensitive'),0)=0 AND coalesce(json_extract(v.value,'$.care_source'),0)=0
                    AND (nullif(json_extract(v.value,'$.project_id'),'') IS NULL OR json_extract(v.value,'$.project_id')=?))
                    FROM heads h JOIN versions v USING(role,collection,key,revision)
                    WHERE h.role=? AND h.collection='turns' AND json_extract(v.value,'$.origin')='main'
                    AND json_extract(v.value,'$.user_id')=? AND json_extract(v.value,'$.session_id') IN (SELECT value FROM json_each(?))""",
                    (ctx.get("project_id"), *args))
            for sid, tid, at, visible in rows:
                if at:
                    times[sid, tid] = timestamp(at)
                    if visible:
                        public.add((sid, tid))
        by_session = {}
        for (sid, tid), at in times.items():
            if at <= now:
                by_session.setdefault(sid, []).append((at, tid))
        order = {}
        for sid, timeline in by_session.items():
            positions = [(sid, tid) for _, tid in sorted(timeline)]
            for current, after in zip(positions, [*positions[1:], None]):
                if current in public:
                    order[current] = after if after in public else None
        return order

    def active_plans(self,ctx,at,limit=6):
        from datetime import datetime,timedelta
        now=timestamp(at)
        result=[]
        with self._transaction() as db:
            pool=self._candidate_pool(db,ctx,at)
            ids=db.execute("SELECT key FROM active_terms WHERE role=? AND field='plan_state' AND term='active'",(_role(ctx),))
            for mid, in ids:
                m=pool.get(mid)
                if not m or not self._network_owner(db,ctx,m) or m.get("attachment") or m.get("entry_role")!="plan" or m.get("plan_state")!="active":continue
                if self._card_owner_role(db, _role(ctx), m) in ("third_party", "uncertain"):
                    continue
                when=m.get("event_time") or m.get("event_date")
                t=datetime.fromisoformat(when) if when else None
                if t and not t.tzinfo:t=t.replace(tzinfo=now.tzinfo)
                if t and (t.date()<now.astimezone(t.tzinfo).date() or t>now+timedelta(days=31)):continue
                result.append((abs((t-now).total_seconds()) if t else float("inf"),mid,m))
        return [m for _,_,m in sorted(result)[:max(0,min(6,limit))]]

    def visible_neighbors(self, ctx, ids, limit=3, *, max_hops=1, support_only=False):
        with self._transaction() as db:
            pool = self._candidate_pool(db, ctx, ctx["at"])
            def visible(mid):
                m = pool.get(mid)
                if not m or m.get("attachment") or not self._network_owner(db, ctx, m):
                    return None
                return m
            return network.neighbors(db, _role(ctx), ids, at=ctx["at"], visible=visible,
                                     limit=limit, max_hops=max_hops, support_only=support_only)

    def previous_plan_times(self, ctx, current_id):
        """An explicitly requested schedule history discloses only the witnessed previous minute."""
        from persona_memory.consolidation.grounding import direct_statement
        from persona_memory.provenance import project_visible
        role = _role(ctx)
        with self._transaction() as db:
            pool = self._candidate_pool(db, ctx, ctx["at"])
            current = pool.get(current_id)
            if not current or current.get("entry_role") != "plan" or not self._network_owner(db, ctx, current):
                return []
            result = []
            for edge in network.neighbors_1hop(db, role, [current_id], limit=6):
                if edge["relation"] != network.edge_label_zh(network.SUPERSEDES):
                    continue
                old_id = edge["memory_id"]
                old = self._current(db, role, "memories", old_id) or {}
                ref = (old.get("source") or {}).get("ref")
                if (old.get("status") != "superseded" or old.get("storage") != "active"
                        or old.get("entry_role") != "plan" or not old.get("event_time")
                        or not project_visible(old, pool.project_id)
                        or old_id in pool.muted or not pool.muted.isdisjoint(old.get("evidence_refs", []))
                        or not ref or not self._network_owner(db, ctx, old)):
                    continue
                source = self._mood_witness(db, ctx, ref) or {}
                # The entire turn can include another retired sibling. Expose only the old
                # card's own immutable, continuous clause, never the whole turn.
                literal = old.get("body", "")
                if not literal or not direct_statement(source.get("text", ""), literal):
                    continue
                result.append({"target":old_id,"ref":ref,"source_card":current_id,"literal":literal,
                               "time":old["event_time"],"at":source["at"],"project":source["project"],
                               "session_id":source["session_id"]})
            return result

    def active_candidates(self, ctx, spec, at, limit_per_tier=12):
        if spec.get("named_fact"):
            return self.named_fact_candidates(ctx, spec, at, limit_per_tier)[0]
        role = _role(ctx)
        with self._transaction() as db:
            access = {**ctx, "at": at, "user_id": ctx.get("user_id", "local-user")}
            pool = self._candidate_pool(db, access, at, query_text=spec.get("query_text", ""))
            if spec.get("quoted_utterance"):
                from .quote_recall import quote_candidates
                passages = quote_candidates(self, db, access, spec, pool)
                rows = candidate_rows(db, "active", role, spec, at, limit_per_tier, self._policy(db, ctx),
                                      permitted=passages, context=ctx, pool=pool)
                for row in rows:
                    hit = passages[row["memory"]["memory_id"]]
                    row["matched_fields"] = ["verified_quoted_utterance"]
                    row["quote_ref"] = hit["ref"]
                    row["memory"] = {**row["memory"], "body": hit["text"], "speaker": hit["speaker"],
                                     "quote_author": hit["author"]}
                return rows
            if spec.get("user_statement"):
                from .statement_recall import statement_candidates
                passages = statement_candidates(db, access, spec["user_statement"], pool, self._mood_witness)
                rows = candidate_rows(db, "active", role, spec, at, limit_per_tier, self._policy(db, ctx),
                                      permitted=passages, context=ctx, pool=pool)
                for row in rows:
                    row["matched_fields"] = ["verified_user_statement"]
                    row["memory"] = {**row["memory"], "body": passages[row["memory"]["memory_id"]]}
                return rows
            from persona_memory.consolidation.atomic import independent_plan_witness
            own_agenda = spec.get("working_plan_query")
            agenda_slices = set()
            witnesses = {}
            def user_witness(memory):
                source = memory.get("source") or {}
                if (memory.get("speaker", "user") != "user" or not isinstance(source, dict)
                        or source.get("speaker", "user") != "user" or source.get("origin", "main") != "main"
                        or source.get("user_id", access["user_id"]) != access["user_id"]
                        or memory.get("evidence_mode") in {"reported", "hypothetical", "inferred"}):
                    return False
                refs = memory.get("evidence_refs", ())
                for ref in refs:
                    if ref not in witnesses:
                        witnesses[ref] = self._mood_witness(db, access, ref) or {}
                    hit = witnesses[ref]
                    if memory.get("user_record"):
                        if not hit.get("text") or memory["body"] not in hit["text"]:
                            return False
                        if own_agenda:
                            from persona_memory.retrieval.agenda_utterance import agenda_witness
                            if (hit.get("restricted") or not self._enumerable(db,ctx,memory)
                                    or not agenda_witness(spec,memory,hit["text"])):
                                return False
                            agenda_slices.add(memory["memory_id"])
                        return True
                    if (not hit.get("text")
                            or not any(m["memory_id"] == memory["memory_id"] for m, _ in hit["memories"])):
                        return False
                    if hit.get("restricted") and not hit.get("only_hidden_slice") and not (own_agenda and independent_plan_witness(memory, ref, hit)):
                        return False
                if own_agenda:
                    owner = self._card_owner_role(db, role, memory)
                    if owner == "uncertain":
                        return False
                    if owner == "third_party" and not self._named_owner(memory, spec.get("query_text", "")):
                        return False
                return bool(refs)
            rows = candidate_rows(db, "active", role, spec, at, limit_per_tier, self._policy(db, ctx),
                                  context=ctx, pool=pool,
                                  user_witness=user_witness if spec.get("requires_user_witness") or own_agenda else None)
            if own_agenda:
                for row in rows:
                    if row["memory"]["memory_id"] in agenda_slices:
                        row["matched_fields"].append("witnessed_agenda_utterance")
                named = [r for r in rows if self._card_owner_role(db, role, r["memory"]) == "third_party"
                         and self._named_owner(r["memory"], spec.get("query_text", ""))]
                if named:
                    return named
            return rows

    def quote_witness(self, ctx, key, ref, literal):
        from .quote_recall import quote_basis
        with self._transaction() as db:
            pool = self._candidate_pool(db, ctx, ctx["at"])
            return quote_basis(self, db, ctx, pool.get(key), literal, ref, pool)

    def _witnessed_names(self, db, access, spec, pool, sources, limit):
        from persona_memory.retrieval.material import source_speaker
        from persona_memory.retrieval.named_fact import extract_witnessed_names, name_statement_quote
        owner, field = spec["named_fact"]
        modifier = spec.get("owner_modifier", "")
        role = access["role_id"]
        matches = {}
        # A one-character subject has no trigram posting. SQLite prefilters body text,
        # while the transaction's visibility projection authorizes every resulting row.
        keys = db.execute("""SELECT key FROM active_docs WHERE role=? AND status='current'
                             AND instr(lower(json_extract(value,'$.body')),?)>0 ORDER BY key""", (role, owner))
        for key, in keys:
            memory = pool.get(key)
            if (not memory or source_speaker(memory) != "user" or memory.get("attachment")
                    or memory.get("evidence_mode") in {"reported", "hypothetical", "inferred"}
                    or not self._enumerable(db, access, memory)):
                continue
            body = memory["body"]
            for ref in memory.get("evidence_refs") or ():
                if ref not in sources:
                    sources[ref] = self._mood_witness(db, access, ref) or {}
                source = sources[ref]
                witness = source.get("text")
                if not witness or source.get("restricted"):
                    continue
                if memory.get("user_record"):
                    if body not in witness:
                        continue
                elif not any(m["memory_id"] == key for m, _ in source.get("memories", ())):
                    continue
                for value in extract_witnessed_names(witness, owner, modifier):
                    if value not in body:
                        continue
                    pair = (ref, value)
                    quote = name_statement_quote(witness, owner, value, modifier)
                    if not quote or memory.get("user_record") and quote not in body:
                        continue
                    old = matches.get(pair)
                    if old is None or old[0].get("user_record") and not memory.get("user_record"):
                        matches[pair] = (memory, quote)
        values = {value for ref, value in matches}
        if len(values) != 1:
            return [], [owner] if values else []
        resolved = {}
        for (ref, value), (memory, quote) in matches.items():
            key = memory["memory_id"]
            attr = {"subject": owner, "key": field, "value": value, "polarity": "affirmed", "evidence": ref}
            # This CandidatePool is private to this read transaction. Never rewrite the stored card.
            pool.documents[key] = {**memory, "attributes": [attr], "entities": [owner]}
            resolved[key] = {**spec, "asked_subject": owner, "asked_key": field, "entities": [owner],
                             "reference_unresolved": False, "witnessed_name": value, "name_quote": quote}
        rows = candidate_rows(db, "active", role, spec, access["at"], limit, self._policy(db, access),
                              context=access, named=resolved, pool=pool)
        return rows, []

    def named_fact_candidates(self, ctx, spec, at, limit_per_tier=12):
        from persona_memory.retrieval.material import source_speaker
        from persona_memory.retrieval.named_fact import has_name_field, matching_owners, name_in_statement, occasion_matches, resolve_named_fact
        role = _role(ctx)
        owner, field = spec["named_fact"]
        access = {**ctx, "at": at, "user_id": ctx.get("user_id", "local-user")}
        with self._transaction() as db:
            candidates, owners, sources = {}, {}, {}
            explicit_name_field = False
            pool = self._candidate_pool(db, access, at)
            for key in collect_matches(db, "active", role, spec, pool=pool):
                memory = pool.get(key)
                if (memory.get("user_record") or memory.get("attachment") or
                        (spec.get("requires_user_witness") or spec.get("name_question")) and source_speaker(memory) != "user"):
                    continue
                witnesses = {}
                for ref in memory.get("evidence_refs") or ():
                    if ref not in sources:
                        sources[ref] = self._mood_witness(db, access, ref) or {}
                    source = sources[ref]
                    if not source.get("restricted") and any(
                            m["memory_id"] == key for m, _ in source.get("memories", ())):
                        witnesses[ref] = source["text"]
                names = matching_owners(memory, owner, witnesses)
                if spec.get("name_question") and has_name_field(memory, owner, names):
                    explicit_name_field = True
                modifier = spec.get("owner_modifier")
                if modifier and names:
                    prefix = modifier + "的"
                    names = {n: weight for n, weight in names.items()
                             if any((n if n.startswith(prefix) else prefix + n) in witness
                                    for witness in witnesses.values())}
                if names:
                    candidates[key] = (memory, names, witnesses)
                    for name, strength in names.items():
                        owners[name] = max(owners.get(name, 0), strength)
            best = max(owners.values(), default=0)
            winners = sorted(name for name, strength in owners.items() if strength == best)
            can_read_names = spec.get("name_question") and not explicit_name_field and not (
                spec.get("occasion") or spec.get("source_requested"))
            if not winners and can_read_names and not spec.get("confirmed_name"):
                return self._witnessed_names(db, access, spec, pool, sources, limit_per_tier)
            if len(winners) != 1:
                return [], winners
            canonical, = winners
            if spec.get("confirmed_name") and canonical != spec["confirmed_name"]:
                return [], []
            resolved, naming_values = {}, set()
            for key, (memory, names, witnesses) in candidates.items():
                if canonical not in names:
                    continue
                fact = resolve_named_fact({**spec, "named_fact": (canonical.casefold(), field)}, memory, exact_owner=True)
                if not fact:
                    continue
                attrs = [a for a in memory["attributes"] if a.get("subject") == fact["asked_subject"]
                         and a.get("key") == fact["asked_key"] and a.get("polarity") == "affirmed"]
                if not attrs or any(a["evidence"] not in witnesses for a in attrs):
                    continue
                if spec.get("name_question"):
                    if not all(name_in_statement(witnesses[a["evidence"]], a["subject"], a["value"],
                                                 spec.get("owner_modifier", "")) for a in attrs):
                        continue
                    naming_values.update(str(a["value"]) for a in attrs)
                if spec.get("occasion") and not all(occasion_matches(spec["occasion"], a["value"],
                        witnesses[a["evidence"]], canonical, field) for a in attrs):
                    continue
                resolved[key] = {**fact, "named_fact": (canonical, field)}
            if not resolved and can_read_names:
                return self._witnessed_names(db, access, {**spec, "named_fact": (canonical, field)},
                                             pool, sources, limit_per_tier)
            if len(naming_values) > 1:
                # Multiple individuals can share one description, even across tiers or projects.
                return [], [canonical]
            return candidate_rows(db, "active", role, spec, at, limit_per_tier, self._policy(db, ctx),
                                  context=ctx, named=resolved, pool=pool), []

    def public_speech_events(self, ctx, start, end, *, exclude_ref, same_project, topic=""):
        require(ctx.get("origin") == "main", "仅限主线", "denied")
        with self._transaction() as db:
            return speech_events(db, ctx, start, end, exclude_ref=exclude_ref, same_project=same_project, topic=topic,
                                 muted=self._hidden_targets(db, _role(ctx), ctx["user_id"]))

    def backfill_projects(self, ctx, bindings):
        from .project_upgrade import plan
        role = _role(ctx)
        require(ctx.get("origin") == "worker", "来源升级需由宿主调度", "denied")
        with self._transaction() as db:
            epoch = self._epoch(db, role)
            missing, changes, exports = plan(db, role, bindings)
        if changes:
            digest = hashlib.sha256(dump([role,epoch,bindings]).encode("utf-8")).hexdigest()
            self.commit(ctx, {"op_id":"project-backfill-"+digest, "expected_epoch":epoch,
                              "changes":changes, "export_keys":exports})
        return {"missing_sessions":missing,"updated":len(changes)}

    def archive_candidates(self, ctx, spec, at, limit=12):
        role = _role(ctx)
        with self._transaction() as db:
            targets = self._archive_targets(db, ctx, at)
            pool = self._candidate_pool(db, ctx, at, "archive")
            return candidate_rows(db, "archive", role, spec, at, limit, self._policy(db, ctx), targets,
                                  context=ctx, pool=pool)

    def scan_active(self, ctx, cursor=None, limit=100):
        role = _role(ctx)
        require(type(limit) is int and limit > 0, "分页大小必须为正整数")
        require(cursor is None or isinstance(cursor, str), "无效游标")
        with self._transaction() as db:
            rows = db.execute("SELECT key,value FROM active_docs WHERE role=? AND key>? ORDER BY key LIMIT ?",
                              (role, cursor or "", limit+1)).fetchall()
            result = [value for row in rows[:limit] if self._enumerable(db, ctx, value := json.loads(row[1]))]
            entities = set()
            for value in result:
                entities.update(texts(value.get("entities", [])))
            counts = {}
            for term in entities:
                counts[term] = db.execute("SELECT count(*) FROM active_terms WHERE role=? AND field='trusted_entity' "
                                          "AND term=?", (role, term)).fetchone()[0]
            for value in result:
                value["active_entity_source_counts"] = {term: counts[term] for term in texts(value.get("entities"))}
            return {"rows": result, "next_cursor": rows[limit-1][0] if len(rows) > limit else None}

    def lease_exports(self, role_id, limit=20):
        string(role_id, "role_id")
        require(type(limit) is int and limit >= 0, "租约数无效")
        now, result = time.time(), []
        with self._transaction(True) as db:
            owners = db.execute("SELECT DISTINCT lease_owner FROM exports WHERE role=? AND state='leased' "
                                "AND lease_until>?", (role_id, now)).fetchall()
            for owner, in owners:
                if dead_owner(owner):
                    db.execute("UPDATE exports SET lease_until=0 WHERE role=? AND state='leased' AND lease_owner=?",
                               (role_id, owner))
            rows = db.execute("SELECT * FROM exports WHERE role=? AND "
                              "(state='pending' OR (state='leased' AND lease_until<=?)) ORDER BY seq LIMIT ?",
                              (role_id, now, limit)).fetchall()
            for row in rows:
                token = uuid.uuid4().hex
                db.execute("UPDATE exports SET state='leased',lease_owner=?,lease_token=?,lease_until=? "
                           "WHERE seq=?", (self._owner, token, now+self.lease_seconds, row["seq"]))
                result.append({"job_id": row["job_id"], "role_id": role_id, "object_kind": row["kind"],
                               "object_id": row["object_id"], "revision": row["revision"],
                               "old_relative_path": row["old_path"], "new_relative_path": row["new_path"],
                               "lease_token": token})
        return result

    def snapshot_for_export(self, job):
        with self._transaction() as db:
            row = db.execute("SELECT * FROM exports WHERE job_id=?", (job.get("job_id"),)).fetchone()
            require(row and row["role"] == job.get("role_id") and row["revision"] == job.get("revision")
                    and row["kind"] == job.get("object_kind") and row["object_id"] == job.get("object_id"),
                    "任务与登记版本不一致", "conflict")
            identity = (row["role"], row["collection"], row["object_id"])
            if identity[1:] in self._restricted(db,identity[0])[1]:
                return {"value":None,"revision":row["revision"],"current_revision":None,"obsolete":True}
            version = db.execute("SELECT value FROM versions WHERE role=? AND collection=? AND key=? "
                                 "AND revision=?", (*identity, row["revision"])).fetchone()
            current = db.execute("SELECT revision FROM heads WHERE role=? AND collection=? AND key=?",
                                 identity).fetchone()[0]
            previous = db.execute("SELECT old_path,new_path FROM exports WHERE role=? AND collection=? "
                                  "AND object_id=? AND revision<? ORDER BY revision",
                                  (*identity, row["revision"]))
            paths = list(dict.fromkeys(path for pair in previous for path in pair if path))
            return {"value": json.loads(version[0]), "revision": row["revision"],
                    "current_revision": current, "obsolete": current != row["revision"], "previous_paths": paths}

    def ack_export(self, receipt):
        require(isinstance(receipt, dict) and receipt.get("result") in {"written", "obsolete", "conflict"},
                "无效发布回执")
        with self._transaction(True) as db:
            row = db.execute("SELECT * FROM exports WHERE job_id=?", (receipt.get("job_id"),)).fetchone()
            require(row and row["revision"] == receipt.get("revision"), "任务版本已变化", "conflict")
            if row["receipt"]:
                old = json.loads(row["receipt"])
                require(old["result"] == receipt["result"] and old.get("relative_path") == receipt.get("relative_path"),
                        "发布回执不一致", "conflict")
                return old
            # Older callers may omit a token only for a lease owned by this open handle.
            owner = (receipt["lease_token"] == row["lease_token"] if receipt.get("lease_token") else
                     row["lease_owner"] == self._owner)
            require(row["state"] == "leased" and owner, "任务租约已失效", "conflict")
            db.execute("UPDATE exports SET state=?,lease_until=0,receipt=? WHERE job_id=?",
                       (receipt["result"], dump(receipt), row["job_id"]))
            return receipt
