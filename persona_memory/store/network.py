"""Transactional memory graph. Only translated relationship names cross the model boundary."""
from .common import require

VIS_DISABLED, VIS_ACTIVE, VIS_SHADOW, VIS_SHADOW_RECALL, VIS_ARCHIVE_INTERNAL = range(5)
SUPERSEDES, ELABORATES, SAME_EPISODE, CAUSES, RELATES_TO, CONFLICTS = range(1,7)
TYPES=dict(zip(("SUPERSEDES","ELABORATES","SAME_EPISODE","CAUSES","RELATES_TO","CONFLICTS"),range(1,7)))
LABELS=(("更新自","被更新为"),("补充细化","得到补充"),("同次安排","同次安排"),
        ("引发","起因"),("相关","相关"),("冲突待澄清","冲突待澄清"))

def pack_edge_code(edge_type,boundary=0,flags=0):
    require(type(edge_type) is int and 1<=edge_type<=6 and type(boundary) is int and 0<=boundary<=7
            and type(flags) is int and 0<=flags<2**56,"无效的关系编码")
    return edge_type | boundary<<4 | flags<<7

def unpack_edge_code(code):
    require(type(code) is int and code>=0 and 1<=code&15<=6,"无效的关系编码")
    return code&15,(code>>4)&7,code>>7

def edge_label_zh(edge_code,*,reverse=False):
    return LABELS[unpack_edge_code(edge_code)[0]-1][int(reverse)]

def ensure_node(db,role,memory_id,storage,status):
    db.execute("INSERT INTO memory_nodes(role_id,memory_id,net_zone,status) VALUES (?,?,?,?) "
               "ON CONFLICT(role_id,memory_id) DO UPDATE SET net_zone=excluded.net_zone,status=excluded.status",
               (role,memory_id,2 if storage=="archived" else 1,status))
    return db.execute("SELECT node_id FROM memory_nodes WHERE role_id=? AND memory_id=?",(role,memory_id)).fetchone()[0]

def affected_ids(db,role,targets):
    from .utterance_privacy import related_slices
    ids=set(targets) | related_slices(db, role, targets)
    for target in targets:
        for area in ("active","archive"):
            ids.update(k for k, in db.execute(f"SELECT key FROM {area}_terms WHERE role=? AND field='source' AND term=?",(role,target)))
        # Superseded cards no longer have search postings. Keep their provenance muteable.
        ids.update(k for k, in db.execute("SELECT n.memory_id FROM memory_nodes n JOIN heads h ON h.role=n.role_id "
            "AND h.collection='memories' AND h.key=n.memory_id JOIN versions v USING(role,collection,key,revision) "
            "WHERE n.role_id=? AND n.status='superseded' AND (json_extract(v.value,'$.source.ref')=? OR EXISTS "
            "(SELECT 1 FROM json_each(v.value,'$.evidence_refs') WHERE value=?))",(role,target,target)))
    return ids

def disconnect_nodes(db,role,memory_ids):
    for mid in set(memory_ids):
        node=db.execute("SELECT node_id FROM memory_nodes WHERE role_id=? AND memory_id=?",(role,mid)).fetchone()
        if node:
            db.execute("UPDATE memory_links SET vis_code=0 WHERE src_id=? OR dst_id=?",(node[0],node[0]))

def _visibility(a,b,edge,muted):
    if a[1] in muted or b[1] in muted:return VIS_DISABLED
    historical=edge==SUPERSEDES
    if any(n[3]!="current" and not (historical and n[3]=="superseded") for n in (a,b)):return VIS_DISABLED
    if a[2]==b[2]==2:return VIS_ARCHIVE_INTERNAL
    return VIS_SHADOW if 2 in (a[2],b[2]) else VIS_ACTIVE

def _node(db,role,mid):
    return db.execute("SELECT node_id,memory_id,net_zone,status FROM memory_nodes WHERE role_id=? AND memory_id=?",(role,mid)).fetchone()

def upsert_link(db,role,src_mid,dst_mid,edge_type,*,at,weight=.8,evidence_ref=None,boundary=0,flags=0,
                muted_ids=(),valid_from=None,valid_to=None):
    a,b=_node(db,role,src_mid),_node(db,role,dst_mid)
    require(a and b and src_mid!=dst_mid and 0<=weight<=1,"关系端点或权重无效")
    code=pack_edge_code(edge_type,boundary,flags)
    for old, in db.execute("SELECT edge_code FROM memory_links WHERE src_id=? AND dst_id=?",(a[0],b[0])).fetchall():
        if old!=code and unpack_edge_code(old)[0]==edge_type:
            db.execute("UPDATE memory_links SET edge_code=? WHERE src_id=? AND dst_id=? AND edge_code=?",(code,a[0],b[0],old))
    vis=_visibility(a,b,edge_type,muted_ids)
    db.execute("INSERT INTO memory_links VALUES (?,?,?,?,?,?,?,?,?,?) ON CONFLICT(src_id,dst_id,edge_code) "
               "DO UPDATE SET vis_code=excluded.vis_code,weight=excluded.weight,valid_from=excluded.valid_from,"
               "valid_to=excluded.valid_to,evidence_ref=excluded.evidence_ref,updated_at=excluded.updated_at",
               (a[0],b[0],vis,code,weight,valid_from,valid_to,evidence_ref,at,at))

def sync_node_visibility(db,role,memory_id,storage,status,muted_ids):
    node=ensure_node(db,role,memory_id,storage,status)
    if status in ("revoked","expired") or memory_id in muted_ids:
        disconnect_nodes(db,role,[memory_id]);return
    for src,dst,code in db.execute("SELECT src_id,dst_id,edge_code FROM memory_links WHERE src_id=? OR dst_id=?",(node,node)).fetchall():
        a,b=(db.execute("SELECT node_id,memory_id,net_zone,status FROM memory_nodes WHERE node_id=? AND role_id=?",(n,role)).fetchone() for n in (src,dst))
        db.execute("UPDATE memory_links SET vis_code=? WHERE src_id=? AND dst_id=? AND edge_code=?",
                   (_visibility(a,b,unpack_edge_code(code)[0],muted_ids),src,dst,code))

def neighbors_1hop(db,role,memory_ids,*,vis_codes=(1,),limit=6):
    if not vis_codes or limit<=0:return []
    require(all(type(v) is int and v in range(5) for v in vis_codes),"无效关系范围")
    marks=",".join("?" for _ in vis_codes)
    found=[]
    for mid in dict.fromkeys(memory_ids):
        node=_node(db,role,mid)
        if not node:continue
        for reverse,side,other in ((False,"src","dst"),(True,"dst","src")):
            rows=db.execute(f"SELECT n.memory_id,l.edge_code,l.weight FROM memory_links l JOIN memory_nodes n "
                f"ON n.node_id=l.{other}_id AND n.role_id=? WHERE l.{side}_id=? AND l.vis_code IN ({marks}) "
                f"ORDER BY l.weight DESC,l.{other}_id,l.edge_code LIMIT ?",(role,node[0],*vis_codes,limit))
            found.extend({"seed":mid,"memory_id":key,"relation":edge_label_zh(code,reverse=reverse),"weight":weight}
                         for key,code,weight in rows)
    return sorted(found,key=lambda r:(-r["weight"],r["memory_id"],r["seed"],r["relation"]))[:limit]


def muted_adjacent_ids(db, role, muted):
    """Keep historical edges for deciding which zero-hit rows lost their only route."""
    import json
    if not muted:
        return set()
    return {mid for mid, in db.execute("""
        WITH muted_nodes AS (
            SELECT n.node_id FROM json_each(?) t JOIN memory_nodes n
              ON n.role_id=? AND n.memory_id=t.value
        ), adjacent(id) AS (
            SELECT l.dst_id FROM muted_nodes m JOIN memory_links l ON l.src_id=m.node_id
            UNION SELECT l.src_id FROM muted_nodes m JOIN memory_links l ON l.dst_id=m.node_id
        )
        SELECT n.memory_id FROM adjacent a JOIN memory_nodes n ON n.node_id=a.id AND n.role_id=?
        """, (json.dumps(sorted(muted)),role,role)) if mid not in muted}


def active_edges(db, role, node_id, at, side, other):
    return db.execute(f"SELECT n.memory_id,l.edge_code,l.weight FROM memory_links l JOIN memory_nodes n "
                      f"ON n.node_id=l.{other}_id AND n.role_id=? AND n.net_zone=1 AND n.status='current' "
                      f"WHERE l.{side}_id=? AND l.vis_code=? "
                      "AND (l.valid_from IS NULL OR julianday(l.valid_from)<=julianday(?)) "
                      "AND (l.valid_to IS NULL OR julianday(l.valid_to)>julianday(?)) "
                      f"ORDER BY l.weight DESC,l.{other}_id,l.edge_code", (role,node_id,VIS_ACTIVE,at,at))


def reaches_lexical_anchor(pool, start, anchors):
    # Graph traversal is bidirectional. Start at the few muted-adjacent candidates
    # and stop as soon as one of the query's authorized lexical anchors is reached.
    frontier, seen = {start}, {start}
    for _ in range(2):
        following = set()
        for mid in frontier:
            node = _node(pool.db,pool.role,mid)
            if not node or node[2]!=1 or node[3]!="current":
                continue
            for side, other in (("src","dst"),("dst","src")):
                for key, _relation, _weight in active_edges(pool.db,pool.role,node[0],pool.at,side,other):
                    if key in seen or not pool.get(key):
                        continue
                    if key in anchors:
                        return True
                    seen.add(key)
                    following.add(key)
        frontier = following
    return False


def neighbors(db, role, seeds, *, at, visible, limit, max_hops, support_only=False):
    """Expand only authorized current vertices, in one consistent read transaction."""
    require(max_hops in (1, 2), "无效关系跳数")
    limit = max(0, min(6, limit))
    if not limit:
        return []
    seeds = set(seeds)
    frontier = [(mid, mid, 1.0) for mid in sorted(seeds) if visible(mid)]
    found = {}
    def order(hit):
        return (-hit["weight"], hit["hop"], hit["memory_id"], hit["seed"], hit["relation"])
    for hop in range(1, max_hops + 1):
        layer = {}
        for seed, mid, previous in frontier:
            node = _node(db, role, mid)
            if not node or node[2] != 1 or node[3] != "current":
                continue
            for reverse, side, other in ((False, "src", "dst"), (True, "dst", "src")):
                rows = active_edges(db, role, node[0], at, side, other)
                accepted = set()
                for key, code, weight in rows:
                    if support_only and unpack_edge_code(code)[0] == CONFLICTS:
                        continue
                    if key in seeds or key in accepted or not (memory := visible(key)):
                        continue
                    accepted.add(key)
                    hit = dict(seed=seed, memory_id=key, memory=memory, hop=hop,
                               weight=previous*weight*(.7 if hop == 2 else 1),
                               relation=edge_label_zh(code, reverse=reverse))
                    if key not in layer or order(hit) < order(layer[key]):
                        layer[key] = hit
                    if len(accepted) >= limit:
                        break
        strongest = sorted(layer.values(), key=order)[:limit]
        for hit in strongest:
            key = hit["memory_id"]
            if key not in found or order(hit) < order(found[key]):
                found[key] = hit
        frontier = [(hit["seed"],hit["memory_id"],hit["weight"]) for hit in strongest]
    return sorted(found.values(), key=order)[:limit]
