"""Owner-managed character selection. DSH transcripts are never modified here."""
import os
import shutil
import uuid
import unicodedata
from datetime import datetime
from pathlib import Path

from .common import require, safe_component


def _inside(root, path):
    require(path.absolute().is_relative_to(root.absolute()) and path.absolute() != root.absolute(),
            "目标不在角色目录内", "denied")
    current = path
    while current != root:
        require(not current.is_symlink() and not getattr(current, "is_junction", lambda: False)(),
                "角色路径包含链接，请先检查本地目录", "denied")
        current = current.parent
    require(path.resolve().is_relative_to(root.resolve()), "角色路径越界", "denied")
    return path


def _check_tree(root, path):
    _inside(root, path)
    if path.exists():
        require(path.is_dir(), "角色目录无效")
        for folder, dirs, files in os.walk(path, followlinks=False):
            for name in dirs + files:
                _inside(root, Path(folder) / name)


def _role_tables(db):
    # Include new role-indexed features automatically, including both FTS tables.
    return [r["name"] for r in db.execute("PRAGMA table_list")
            if r["type"] in ("table", "virtual") and r["schema"] == "main"
            and any(c["name"] == "role" for c in db.execute('PRAGMA table_info("' + r["name"].replace('"', '""') + '")'))]


def _has_table(db, name):
    return db.execute("SELECT 1 FROM pragma_table_list WHERE schema='main' AND type='table' AND name=?",
                      (name,)).fetchone() is not None


FOUNDATION_TABLES = ("memory_lineage", "reply_basis_index", "hot_memory_snapshots", "care_records",
                     "persona_ledger", "assistant_speech_drawer", "runtime_telemetry", "private_regression_cases")


def _fence_role_inserts(db, table):
    db.execute(f"""CREATE TRIGGER IF NOT EXISTS pm_fence_{table} BEFORE INSERT ON {table}
                   WHEN EXISTS(SELECT 1 FROM pm_characters WHERE id=NEW.role AND state!='live')
                   BEGIN SELECT RAISE(ABORT,'role retired'); END""")


def _fence_network_links(db):
    db.execute("""CREATE TRIGGER IF NOT EXISTS pm_fence_memory_links BEFORE INSERT ON memory_links
                              WHEN EXISTS(SELECT 1 FROM memory_nodes n JOIN pm_characters c ON c.id=n.role_id
                                          WHERE n.node_id IN (NEW.src_id,NEW.dst_id) AND c.state!='live')
                              BEGIN SELECT RAISE(ABORT,'role retired'); END""")


def _clear_partition(db, role):
    if _has_table(db, "memory_nodes"):
        if _has_table(db, "memory_links"):
            db.execute("""DELETE FROM memory_links
                          WHERE src_id IN (SELECT node_id FROM memory_nodes WHERE role_id=?)
                             OR dst_id IN (SELECT node_id FROM memory_nodes WHERE role_id=?)""", (role,role))
        db.execute("DELETE FROM memory_nodes WHERE role_id=?", (role,))
    for table in _role_tables(db):
        db.execute('DELETE FROM "' + table.replace('"', '""') + '" WHERE role=?', (role,))


class RoleCatalog:
    def __init__(self, service, initial):
        self.service, self.initial = service, initial
        self.data = service.workspace.absolute().parent
        self.folders = service.workspace.absolute() / "角色资料"
        with service.store._transaction(True) as db:
            db.execute("CREATE TABLE IF NOT EXISTS pm_characters(id TEXT PRIMARY KEY,name TEXT NOT NULL,state TEXT NOT NULL)")
            db.execute("CREATE TABLE IF NOT EXISTS pm_role_selection(singleton INTEGER PRIMARY KEY,active TEXT,legacy TEXT,revision INTEGER)")
            db.execute("CREATE TABLE IF NOT EXISTS pm_chat_owners(session TEXT PRIMARY KEY,owner_id TEXT NOT NULL)")
            db.execute("CREATE TABLE IF NOT EXISTS pm_role_challenges(token TEXT PRIMARY KEY,id TEXT NOT NULL,revision INTEGER NOT NULL)")
            db.execute("CREATE TABLE IF NOT EXISTS pm_role_deleted(token TEXT PRIMARY KEY)")
            if not db.execute("SELECT 1 FROM pm_role_selection").fetchone():
                db.execute("INSERT INTO pm_role_selection VALUES(1,?,?,1)", (initial,initial))
                db.execute("INSERT INTO pm_characters VALUES(?,?,'live')", (initial,"原有角色"))
                for row in db.execute("SELECT role FROM roles WHERE role<>?", (initial,)).fetchall():
                    if safe_component(row["role"]):
                        db.execute("INSERT OR IGNORE INTO pm_characters VALUES(?,?,'live')", (row["role"],row["role"]))
                db.execute("INSERT OR IGNORE INTO pm_chat_owners SELECT session,role FROM host_events ORDER BY sequence")
            self.initial = db.execute("SELECT legacy FROM pm_role_selection").fetchone()[0]
            # A worker in another service process may have passed its initial check before deletion.
            for table in ("roles","operations","versions","host_events", *FOUNDATION_TABLES):
                if _has_table(db, table):
                    _fence_role_inserts(db, table)
            if _has_table(db, "memory_nodes"):
                db.execute("""CREATE TRIGGER IF NOT EXISTS pm_fence_memory_nodes BEFORE INSERT ON memory_nodes
                              WHEN EXISTS(SELECT 1 FROM pm_characters WHERE id=NEW.role_id AND state!='live')
                              BEGIN SELECT RAISE(ABORT,'role retired'); END""")
            if _has_table(db, "memory_links"):
                _fence_network_links(db)

    def folder(self, role):
        require(safe_component(role), "角色标识无效")
        return _inside(self.data, self.folders / role)

    def check_live(self, role):
        with self.service.store._transaction() as db:
            row = db.execute("SELECT state FROM pm_characters WHERE id=?", (role,)).fetchone()
            require(row and row[0]=="live", "角色已删除", "denied")

    def snapshot(self, db):
        state = db.execute("SELECT active,revision FROM pm_role_selection").fetchone()
        return {**dict(state),"roles":[{"id":r["id"],"name":r["name"],"deleting":r["state"]=="deleting",
                "path":str(self.folders / r["id"])} for r in db.execute("SELECT * FROM pm_characters WHERE state!='deleted' ORDER BY rowid")]}

    def call(self, p):
        action, role = p["action"], p.get("id")
        if action == "delete":
            return self.delete(p)
        with self.service.store._transaction(action != "list") as db:
            state = self.snapshot(db)
            if action == "list":
                return state
            if action == "bind":
                sid = p["session"]
                require(safe_component(sid), "会话标识无效")
                require(role == state["active"], "角色已切换", "conflict")
                bound = db.execute("SELECT owner_id FROM pm_chat_owners WHERE session=?", (sid,)).fetchone()
                actual = bound[0] if bound else (self.initial if p.get("has_history") is True else role)
                db.execute("INSERT OR IGNORE INTO pm_chat_owners VALUES(?,?)",(sid,actual))
                return {"allowed":actual==role}
            require(p.get("revision")==state["revision"],"角色列表已经更新","conflict")
            if action == "create":
                name = p.get("name")
                require(isinstance(name,str) and 1<=len(name.strip())<=60,"角色名需为 1–60 字")
                require(not any(unicodedata.category(ch).startswith("C") for ch in name),"角色名包含控制符")
                require(not any(r["name"].casefold()==name.strip().casefold() for r in state["roles"]),"已有同名角色")
                role = "role-"+uuid.uuid4().hex
                db.execute("INSERT INTO pm_characters VALUES(?,?,'live')",(role,name.strip()))
                self.folder(role).mkdir(parents=True,exist_ok=True)
            else:
                entry = next((r for r in state["roles"] if r["id"]==role), None)
                require(entry is not None,"找不到角色","not_found")
                if action == "warn" and not entry["deleting"]:
                    token=uuid.uuid4().hex
                    db.execute("INSERT INTO pm_role_challenges VALUES(?,?,?)",(token,role,state["revision"]))
                    return {"token":token,**entry}
                if action == "warn" and entry["deleting"]:
                    token = db.execute("SELECT token FROM pm_role_challenges WHERE id=? LIMIT 1",(role,)).fetchone()
                    require(token,"缺少删除凭据","conflict")
                    return {"token":token[0],**entry}
                require(not entry["deleting"],"角色正在删除","conflict")
                if action == "folder":
                    self.folder(role).mkdir(parents=True,exist_ok=True)
                    return entry
                if action == "backup":
                    return self.backup(db, role)
                require(action == "switch","未知角色操作")
            db.execute("UPDATE pm_role_selection SET active=?,revision=revision+1",(role,))
            return self.snapshot(db)

    def backup(self, db, role):
        # Take a consistent, role-only portable snapshot; never copy another role's records.
        folder=self.folder(role)
        _check_tree(self.data,folder)
        base=_inside(self.data,self.data/"角色备份")
        final=_inside(self.data,base/(role+"-"+datetime.now().strftime("%Y%m%d-%H%M%S")+"-"+uuid.uuid4().hex[:8]))
        dest=_inside(self.data,base/("."+final.name+".备份中"))
        dest.mkdir(parents=True,exist_ok=False)
        try:
            if folder.exists():
                shutil.copytree(folder,dest/"roles"/"角色资料"/role)
            settings=_inside(self.data,self.data/"plugin-settings"/(role+".json"))
            if settings.is_file():
                (dest/"plugin-settings").mkdir()
                shutil.copy2(settings,dest/"plugin-settings"/settings.name)
            from persona_memory.store.api import open_store
            with open_store(str(dest/"memory.sqlite3")) as target, target._transaction(True) as copy:
                def copy_rows(ident, rows):
                    marks = ",".join("?" for _ in rows.description)
                    copy.executemany(f"INSERT INTO {ident} VALUES({marks})", rows)

                for table in _role_tables(db):
                    ident='"'+table.replace('"','""')+'"'
                    copy_rows(ident, db.execute(f"SELECT * FROM {ident} WHERE role=?", (role,)))
                if _has_table(db, "memory_nodes"):
                    # Copy node_id with the other columns so every link retains its endpoints.
                    copy_rows("memory_nodes", db.execute("SELECT * FROM memory_nodes WHERE role_id=? ORDER BY node_id", (role,)))
                    if _has_table(db, "memory_links"):
                        copy_rows("memory_links", db.execute("""SELECT l.* FROM memory_links l
                                  JOIN memory_nodes a ON a.node_id=l.src_id
                                  JOIN memory_nodes b ON b.node_id=l.dst_id
                                  WHERE a.role_id=? AND b.role_id=?""", (role,role)))
                for (ddl,) in db.execute("SELECT sql FROM sqlite_master WHERE type='table' AND name LIKE 'pm_role_%' "
                                          "OR type='table' AND name IN ('pm_characters','pm_chat_owners')"):
                    copy.execute(ddl)
                name=db.execute("SELECT name FROM pm_characters WHERE id=?",(role,)).fetchone()[0]
                copy.execute("INSERT INTO pm_characters VALUES(?,?,'live')",(role,name))
                copy.execute("INSERT INTO pm_role_selection VALUES(1,?,?,1)",(role,role))
                copy.executemany("INSERT INTO pm_chat_owners VALUES(?,?)",
                                 db.execute("SELECT session,owner_id FROM pm_chat_owners WHERE owner_id=?",(role,)))
                require(copy.execute("PRAGMA integrity_check").fetchone()[0]=="ok","备份校验失败")
                require(not copy.execute("PRAGMA foreign_key_check").fetchall(), "备份外键校验失败")
            _check_tree(self.data,dest)
            _inside(self.data,final)
            dest.rename(final)
        except Exception:
            _check_tree(self.data,dest)
            shutil.rmtree(dest)
            raise
        return {"path":str(final)}

    def delete(self,p):
        role,token=p.get("id"),p.get("token")
        require(isinstance(token,str) and safe_component(role),"缺少删除确认")
        with self.service.store._transaction(True) as db:
            if db.execute("SELECT 1 FROM pm_role_deleted WHERE token=?",(token,)).fetchone():
                return self.snapshot(db)
            row=db.execute("SELECT c.name,c.state,t.revision,s.active,s.revision AS current_revision FROM pm_role_challenges t "
                           "JOIN pm_characters c ON t.id=c.id JOIN pm_role_selection s ON s.singleton=1 "
                           "WHERE t.token=? AND t.id=?",(token,role)).fetchone()
            require(row and p.get("name")==row["name"],"请核对角色名并再次确认","denied")
            folder=self.folder(role)
            settings=_inside(self.data,self.data/"plugin-settings"/(role+".json"))
            _check_tree(self.data,folder)
            if row["state"]=="live":
                require(row["revision"]==row["current_revision"],"角色列表已经更新","conflict")
                db.execute("UPDATE pm_characters SET state='deleting' WHERE id=?",(role,))
                active=row["active"]
                if role==active:
                    other=db.execute("SELECT id FROM pm_characters WHERE state='live' ORDER BY rowid LIMIT 1").fetchone()
                    active=other[0] if other else "role-"+uuid.uuid4().hex
                    if not other:
                        db.execute("INSERT INTO pm_characters VALUES(?,'新角色','live')",(active,))
                db.execute("UPDATE pm_role_selection SET active=?,revision=revision+1",(active,))
        # Tombstone first: on sharing violations / interrupted operations the owner can retry.
        with self.service.store._transaction(True) as db:
            if folder.exists():
                _check_tree(self.data,folder)
                shutil.rmtree(folder)
            settings.unlink(missing_ok=True)
            _clear_partition(db,role)
            db.execute("UPDATE pm_characters SET name='',state='deleted' WHERE id=?",(role,))
            db.execute("INSERT OR IGNORE INTO pm_role_deleted SELECT token FROM pm_role_challenges WHERE id=?",(role,))
            db.execute("DELETE FROM pm_role_challenges WHERE id=?",(role,))
            return self.snapshot(db)
