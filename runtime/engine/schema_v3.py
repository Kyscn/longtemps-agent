import sqlite3 as sql

TABLES = {
 'meta':'generation', 'nodes':'closure', 'cue_metadata':'cascade',
 'cue_trigger_anchors':'cascade', 'artifact_dependencies':'closure',
 'artifact_exposures':'closure', 'speech_map':'cascade', 'receipts':'invalidate',
 'plan':'recovery','operations':'invalidate','deliveries':'scrub','events':'redact'
}
DDL = """
CREATE TABLE meta(format INTEGER DEFAULT 32, world_time INTEGER DEFAULT 0, world_revision INTEGER DEFAULT 0,
 world_state TEXT DEFAULT 'SETTLED', target INTEGER, index_revision INTEGER DEFAULT 0,
 index_state TEXT DEFAULT 'INDEX_DIRTY', data_revision INTEGER, auth_epoch INTEGER, cancellation_generation INTEGER,
 seq INTEGER, state TEXT, generation INTEGER, policy TEXT);
CREATE TABLE nodes(id TEXT PRIMARY KEY, seq INTEGER UNIQUE, owner TEXT, role TEXT, branch TEXT,
 type TEXT, kind TEXT, body TEXT, status TEXT DEFAULT 'active', until_world_ts INTEGER, created_world_ts INTEGER NOT NULL,
 deleted INTEGER DEFAULT 0, forbid_use INTEGER DEFAULT 0, forbid_mention INTEGER DEFAULT 0,
 forbid_external_send INTEGER DEFAULT 0, reason TEXT, self_report INTEGER DEFAULT 0, slot TEXT);
CREATE TRIGGER immutable BEFORE UPDATE ON nodes
 WHEN NEW.id IS NOT OLD.id OR NEW.seq IS NOT OLD.seq OR NEW.slot IS NOT OLD.slot
 OR NEW.type IS NOT OLD.type OR NEW.kind IS NOT OLD.kind OR NEW.owner IS NOT OLD.owner
 OR NEW.role IS NOT OLD.role OR NEW.branch IS NOT OLD.branch
 OR NEW.self_report IS NOT OLD.self_report OR NEW.until_world_ts IS NOT OLD.until_world_ts OR NEW.created_world_ts IS NOT OLD.created_world_ts
 OR (NEW.body IS NOT OLD.body AND NEW.status IS NOT 'DELETED_GAP')
 OR (OLD.status IS 'DELETED_GAP' AND NEW.status IS NOT 'DELETED_GAP')
 OR (NEW.status IS 'DELETED_GAP' AND (OLD.type IS NOT 'reply'
     OR NEW.body IS NOT NULL OR NEW.reason IS NOT NULL OR NEW.deleted IS NOT OLD.deleted
     OR NEW.forbid_use IS NOT OLD.forbid_use OR NEW.forbid_mention IS NOT OLD.forbid_mention
     OR NEW.forbid_external_send IS NOT OLD.forbid_external_send))
 BEGIN SELECT RAISE(ABORT,'immutable'); END;
CREATE TABLE cue_metadata(cue_id TEXT PRIMARY KEY REFERENCES nodes ON DELETE CASCADE,status TEXT);
CREATE TABLE cue_trigger_anchors(cue_id TEXT REFERENCES cue_metadata ON DELETE CASCADE,
 ordinal INTEGER CHECK(ordinal BETWEEN 0 AND 3), anchor_text TEXT NOT NULL CHECK(length(anchor_text) BETWEEN 1 AND 12),
 PRIMARY KEY(cue_id,ordinal), UNIQUE(cue_id,anchor_text));
CREATE TABLE artifact_dependencies(child_id TEXT REFERENCES nodes ON DELETE CASCADE,
 parent_id TEXT REFERENCES nodes ON DELETE CASCADE, claimed INTEGER,
 PRIMARY KEY(child_id,parent_id),CHECK(child_id<>parent_id));
CREATE TRIGGER isolate BEFORE INSERT ON artifact_dependencies
 WHEN (SELECT type FROM nodes WHERE id=NEW.parent_id) NOT IN ('raw','decision')
 BEGIN SELECT RAISE(ABORT,'parent'); END;
CREATE TABLE artifact_exposures(child_id TEXT REFERENCES nodes ON DELETE CASCADE,
 exposed_node_id TEXT REFERENCES nodes ON DELETE CASCADE,
 PRIMARY KEY(child_id,exposed_node_id),CHECK(child_id<>exposed_node_id));
CREATE TABLE speech_map(reply TEXT REFERENCES nodes ON DELETE CASCADE,
 start INTEGER, end INTEGER, ref TEXT REFERENCES nodes ON DELETE CASCADE,
 PRIMARY KEY(reply,start,end,ref));
CREATE TABLE receipts(key_hash TEXT PRIMARY KEY, signature TEXT, ids TEXT);
CREATE TABLE operations(op TEXT PRIMARY KEY,method TEXT,signature TEXT,result TEXT, subject TEXT);
CREATE INDEX op_subject ON operations(subject);
CREATE TABLE deliveries(id TEXT PRIMARY KEY,node TEXT UNIQUE REFERENCES nodes ON DELETE CASCADE,state TEXT);
CREATE TABLE events(event_seq INTEGER PRIMARY KEY, id TEXT UNIQUE, ts INTEGER, priority INTEGER, action TEXT,
 owner TEXT,role TEXT,branch TEXT,subject TEXT, payload TEXT, settled INTEGER UNIQUE);
CREATE INDEX due ON events(settled,ts,priority,event_seq);
CREATE INDEX scope_seq ON nodes(owner,role,branch,seq);
CREATE INDEX quota ON nodes(owner,role,branch,type,kind,status);
CREATE INDEX ttl ON nodes(status,until_world_ts);
CREATE INDEX parents ON artifact_dependencies(parent_id,child_id);
CREATE INDEX exposed ON artifact_exposures(exposed_node_id,child_id);
CREATE INDEX speech ON speech_map(ref,reply);
CREATE TABLE plan(target TEXT, mode TEXT, category TEXT);
"""
WRITES = {
 'admit':{'nodes','cue_metadata','cue_trigger_anchors','artifact_dependencies','artifact_exposures','receipts','meta'},
 'deliver':{'nodes','speech_map','artifact_dependencies','artifact_exposures','meta'},
 'host':{'nodes','cue_metadata','meta','artifact_dependencies','artifact_exposures','plan'},
 'purge':set(TABLES), 'read':set()
}

for mode in ('host','deliver','admit'):
    WRITES[mode].add('operations')
WRITES['deliver'].add('deliveries')
WRITES['host'].add('events')
WRITES['admit'].add('events')

def guard(mode):
    def check(op,table,col,db,trigger):
        if op in (sql.SQLITE_SELECT,sql.SQLITE_READ,sql.SQLITE_TRANSACTION,sql.SQLITE_RECURSIVE):
            return sql.SQLITE_OK
        if mode=='purge' and op==sql.SQLITE_PRAGMA and table in ('foreign_key_check','integrity_check') and col is None:
            return sql.SQLITE_OK
        if op==sql.SQLITE_FUNCTION and col in ('count','length','max','min','coalesce','sum','instr'):
            return sql.SQLITE_OK
        if db=='main' and table in WRITES[mode]:
            if op==sql.SQLITE_INSERT or (op==sql.SQLITE_DELETE and mode=='purge'):
                return sql.SQLITE_OK
            if op==sql.SQLITE_UPDATE and (mode=='purge' or table in ('meta','deliveries','events') or
                table in ('nodes','cue_metadata') and (col=='status' or mode=='host' and
                col in ('deleted','forbid_use','forbid_mention','forbid_external_send','reason'))):
                return sql.SQLITE_OK
        return sql.SQLITE_DENY
    return check

def registered(db):
    actual={r[0] for r in db.execute("SELECT name FROM sqlite_master WHERE type='table'")}
    if actual!=TABLES.keys():
        raise ValueError('unmanaged schema')
