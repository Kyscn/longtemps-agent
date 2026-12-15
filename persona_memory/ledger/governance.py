"""Role-local append-only decisions. Resolve revocations by identity, not by the target's text."""
import json
from dataclasses import dataclass


INTERNAL_PRIVACY = ("turn_privacy", "paragraph_boundary")


def rule(value):
    if isinstance(value,dict):return value
    try:
        obj=json.loads(value or "null")
    except (ValueError,TypeError):return {}
    return obj if isinstance(obj,dict) else {}


def encoded(value):
    return json.dumps(value,ensure_ascii=False,sort_keys=True,separators=(",",":")) if isinstance(value,dict) else value


def decisions(db,role,at=None):
    sql="SELECT * FROM v2_sovereignty_log WHERE role=?"
    args=[role]
    if at is not None:
        sql+=" AND (created_at<=? OR action_type='TOMBSTONE_DELETE')";args.append(at)
    rows=db.execute(sql+" ORDER BY permission_version DESC",args)
    cancelled=set();active=[]
    for raw in rows:
        d=dict(raw);cfg=rule(d["scope_rule"]);ident=d["decision_id"]
        if ident in cancelled:continue
        if cfg.get("v")==2 and cfg.get("op")=="revoke":
            cancelled.add(cfg["decision"]);continue
        if d["action_type"]=="CORRECTION" and "source_turn_id" in cfg:
            if not db.execute("SELECT 1 FROM v2_raw_spans WHERE role=? AND turn_id=?",(role,cfg["source_turn_id"])).fetchone():continue
        active.append(d)
    return active


def targeting(d,turn,eid):
    return d["target_turn_id"]==turn and d["target_event_id"] in (None,eid)


def audience_rule(cfg):
    return cfg.get("audience_context") or cfg.get("audience") or ("bystander_present" if cfg.get("bystander_present") is True else None)


def silent_matches(d,e,valid_at,session_id,self_query=False,audience_context=None):
    if d["action_type"]!="SILENT_SCOPE":return False
    cfg=rule(d["scope_rule"])
    from .audience_privacy import normalize_audience
    if cfg.get("op") in (*INTERNAL_PRIVACY,"audience_unseal"):return False
    audience_context=normalize_audience(audience_context)
    audience=audience_rule(cfg)
    if audience and audience!=audience_context:return False
    if cfg.get("op")=="entity_block":return False
    if cfg.get("op")=="entity_turn" or cfg.get("v")!=2:return d["target_turn_id"]==e["turn_id"]
    if cfg.get("op")=="detach_cue":return False
    if cfg.get("expires_at") is not None and valid_at>=cfg["expires_at"]:return False
    if cfg.get("session_id") and cfg["session_id"]!=session_id:return False
    if audience and targeting(d,e["turn_id"],e.get("event_id")):return True
    if self_query and not audience and cfg.get("allow_self_query") is True:return False
    if not any(cfg.get(k) for k in ("slot_key","predicate_class","entity_key","target_topic")):
        return (targeting(d,e["turn_id"],e.get("event_id")) or
                any(word and word in e.get("quote","") for word in cfg.get("forbidden_terms", ())))
    if cfg.get("entity_key") and cfg["entity_key"]!=e["entity_key"]:return False
    if cfg.get("slot_key") and cfg["slot_key"]!=e["slot_key"]:return False
    if cfg.get("predicate_class") and cfg["predicate_class"]!=e["predicate_class"]:return False
    if cfg.get("target_topic"):
        topic=cfg["target_topic"]
        return topic in (e["predicate"],e["entity_key"],e["slot_key"],e["predicate_class"])
    return True


def active_silent_scopes(db,role,valid_at,recorded_at,*,session_id=None,audit_mode=False,audience_context=None):
    from .audience_privacy import normalize_audience
    audience_context=normalize_audience(audience_context)
    rows=applicable(db,role,recorded_at,audit_mode)
    result=[]
    for d in rows:
        if d["action_type"]!="SILENT_SCOPE":continue
        cfg=rule(d["scope_rule"])
        if audience_rule(cfg) not in (None,audience_context):continue
        if cfg.get("op") in ("detach_cue","entity_turn","entity_block"):continue
        if cfg.get("expires_at") is not None and valid_at>=cfg["expires_at"]:continue
        if cfg.get("session_id") not in (None,session_id):continue
        result.append(d)
    return tuple(result)


def applicable(db,role,at,audit):
    def restrictions(rows):
        return [d for d in rows if d["action_type"] != "SILENT_SCOPE" or
                rule(d["scope_rule"]).get("op") not in (*INTERNAL_PRIVACY, "audience_unseal")]
    old=restrictions(decisions(db,role,at))
    if audit:return old
    by_id={d["decision_id"]:d for d in old}
    for d in restrictions(decisions(db,role)):
        if d["action_type"] in ("DISABLE","SILENT_SCOPE"):by_id[d["decision_id"]]=d
    return list(by_id.values())


def next_clock(db,role,requested):
    row=db.execute("SELECT last_recorded FROM v2_watermarks WHERE role=?",(role,)).fetchone()
    previous=row[0] if row else None
    if previous is None:
        previous=db.execute("SELECT max(created_at) FROM v2_sovereignty_log WHERE role=?",(role,)).fetchone()[0]
    at=requested if previous is None else max(requested,previous+1)
    db.execute("""INSERT INTO v2_watermarks(role,committed_seq,updated_at,last_recorded) VALUES(?,0,?,?)
                  ON CONFLICT(role) DO UPDATE SET last_recorded=excluded.last_recorded""",(role,at,at))
    return at
