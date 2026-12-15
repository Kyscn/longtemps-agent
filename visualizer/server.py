"""Read-only local HTTP server for the Minimalist Memory Network Widget.

Safety invariants:
- Binds strictly to 127.0.0.1 (loopback only).
- NEVER writes to or modifies the desktop production database or plugin packages.
- When "real" mode is requested, creates a one-way SQLite online backup from a
  mode=ro URI into local .cache/readonly_snapshot.sqlite3 and operates strictly
  on that isolated copy.
"""

from __future__ import annotations

import argparse
import json
import os
import re
import shutil
import sqlite3
import sys
import tempfile
import threading
import time
from datetime import datetime, timezone, timedelta
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlparse

os.environ["PYTHONDONTWRITEBYTECODE"] = "1"
sys.dont_write_bytecode = True

ROOT_DIR = Path(__file__).resolve().parent
WEB_DIR = ROOT_DIR / "web"
CACHE_DIR = ROOT_DIR / ".cache"
REPO_ROOT = ROOT_DIR.parent
RC27_PROTO_ROOTS = [
    REPO_ROOT,
    ROOT_DIR / ".runtime_rc27" / "package",
]
_EXPLICIT_DB_PATH: Path | None = None

if str(ROOT_DIR) not in sys.path:
    sys.path.insert(0, str(ROOT_DIR))

from sample_data import EDGE_LEGEND, PRESET_QUERIES, get_demo_graph, simulate_demo_trace

VIS_NAME = {
    0: "disabled",
    1: "active",
    2: "shadow",
    3: "shadow",
    4: "archive",
}
EDGE_CODE_NAME = {
    1: ("SUPERSEDES", "更新自"),
    2: ("ELABORATES", "补充细化"),
    3: ("SAME_EPISODE", "同次安排"),
    4: ("CAUSES", "引发"),
    5: ("RELATES_TO", "相关"),
    6: ("CONFLICTS", "冲突待澄清"),
}

_SNAPSHOT_LOCK = threading.RLock()
_REAL_STATE: dict = {"ready": False, "path": None, "mtime": None, "error": None}


def _resolve_live_db() -> tuple[Path | None, str | None]:
    """Resolve the target SQLite DB without ever silently falling back on an explicit path error."""
    if _EXPLICIT_DB_PATH is not None:
        if _EXPLICIT_DB_PATH.is_file() and _EXPLICIT_DB_PATH.stat().st_size > 0:
            return _EXPLICIT_DB_PATH, None
        return None, f"指定的数据库文件不存在或为空：{_EXPLICIT_DB_PATH}"

    env_db = os.environ.get("LONGTEMPS_DB", "").strip()
    if env_db:
        p = Path(env_db).expanduser()
        if p.is_file() and p.stat().st_size > 0:
            return p, None
        return None, f"环境变量 LONGTEMPS_DB 指向的数据库不存在或为空：{p}"

    home = Path.home()
    for p in (
        home / ".persona-memory" / "memory.sqlite3",
        home / ".dsh" / "persona-memory" / "memory.sqlite3",
    ):
        if p.is_file() and p.stat().st_size > 0:
            return p, None
    return None, "未检测到本机默认记忆库（可使用 --db /path/to/memory.sqlite3 指定）"


def _find_live_db() -> Path | None:
    live, _ = _resolve_live_db()
    return live


def _sqlite_ro_uri(path: Path) -> str:
    """Build a properly percent-encoded SQLite read-only URI (handles '#', spaces, etc.)."""
    return f"{path.resolve().as_uri()}?mode=ro"


def _ensure_rc27_import() -> bool:
    for root in RC27_PROTO_ROOTS:
        if (root / "persona_memory").is_dir():
            s = str(root)
            if s not in sys.path:
                sys.path.insert(0, s)
            return True
    return False


def _live_db_fingerprint(live: Path) -> tuple:
    sig = []
    for suffix in ("", "-wal", "-shm"):
        p = live.parent / (live.name + suffix)
        if p.is_file():
            st = p.stat()
            sig.append((suffix, st.st_size, st.st_mtime_ns))
    return tuple(sig)


def _prepare_readonly_snapshot(force_refresh: bool = False) -> tuple[Path | None, str | None]:
    live, err = _resolve_live_db()
    if not live:
        return None, err or "未检测到本机记忆库"
    with _SNAPSHOT_LOCK:
        fp = _live_db_fingerprint(live)
        snap = CACHE_DIR / "readonly_snapshot.sqlite3"
        if not force_refresh and _REAL_STATE["ready"] and _REAL_STATE["mtime"] == fp and snap.is_file():
            return snap, None
        CACHE_DIR.mkdir(parents=True, exist_ok=True)
        stage_dir = Path(tempfile.mkdtemp(prefix="snap_stage_", dir=str(CACHE_DIR)))
        tmp = CACHE_DIR / f"snapshot_{int(time.time() * 1000)}.sqlite3"
        try:
            # Copy live db + optional WAL/SHM into an isolated temp stage (strictly read-only on live)
            for suffix in ("", "-wal", "-shm"):
                src_p = live.parent / (live.name + suffix)
                if src_p.is_file():
                    shutil.copy2(src_p, stage_dir / (live.name + suffix))
            staged_db = stage_dir / live.name
            src = sqlite3.connect(str(staged_db), timeout=10)
            dst = sqlite3.connect(str(tmp), timeout=10)
            try:
                try:
                    src.execute("PRAGMA wal_checkpoint(TRUNCATE)").fetchall()
                except sqlite3.Error:
                    pass
                src.backup(dst)
            finally:
                dst.close()
                src.close()
            # Run rc.27 read-compatible migration ONLY on the isolated temp copy
            if _ensure_rc27_import():
                from persona_memory.store.api import open_store

                st = open_store(str(tmp))
                st.close()
            if fp != _live_db_fingerprint(live):
                raise RuntimeError("来源在快照期间更新，请刷新后重试")
            tmp.replace(snap)
            _REAL_STATE.update(ready=True, path=snap, mtime=fp, error=None)
            return snap, None
        except Exception as exc:
            if tmp.exists():
                try:
                    tmp.unlink()
                except OSError:
                    pass
            _REAL_STATE.update(ready=False, error=str(exc))
            return None, f"快照准备失败：{exc}"
        finally:
            shutil.rmtree(stage_dir, ignore_errors=True)


_CHUNK_ID_RE = re.compile(r"^(media-[A-Za-z0-9_]+)-p(\d+)$")
_BOOK_TITLE_RE = re.compile(r"《([^》]{1,24})》")


def _short_title(body: str, entities: list, is_media: bool = False) -> str:
    clean = (body or "").strip().replace("\n", " ")
    if is_media:
        m = _BOOK_TITLE_RE.search(clean)
        if m:
            title = m.group(1).strip()
            if "图片" in clean[:16]:
                return f"图片 · {title[:10]}"
            return f"《{title}》"
    if len(clean) <= 14:
        return clean or "未命名记忆"
    if entities and isinstance(entities[0], str) and 2 <= len(entities[0]) <= 10:
        return f"{entities[0]} · {clean[:8]}…"
    return clean[:12] + "…"


def _load_real_graph(role_id: str | None = None, refresh: bool = False, user_id: str | None = None) -> dict:
    snap, err = _prepare_readonly_snapshot(force_refresh=refresh)
    if not snap:
        return {"error": err or "无法加载真实记忆库快照"}

    conn = sqlite3.connect(_sqlite_ro_uri(snap), uri=True, timeout=10)
    conn.row_factory = sqlite3.Row
    try:
        roles_rows = conn.execute(
            "SELECT DISTINCT role FROM heads WHERE collection='memories' ORDER BY role"
        ).fetchall()
        role_ids = [r["role"] for r in roles_rows]

        role_names = {}
        try:
            for r in conn.execute("SELECT id, name FROM pm_characters WHERE state='live'"):
                role_names[r["id"]] = r["name"] or r["id"]
                if r["id"] not in role_ids:
                    role_ids.append(r["id"])
        except sqlite3.OperationalError:
            try:
                for r in conn.execute("SELECT id, name FROM pm_characters"):
                    role_names[r["id"]] = r["name"] or r["id"]
                    if r["id"] not in role_ids:
                        role_ids.append(r["id"])
            except sqlite3.OperationalError:
                pass

        if not role_ids:
            role_ids = ["role-a"]
            role_names.setdefault("role-a", "原有角色")

        active_role = None
        try:
            sel = conn.execute("SELECT active FROM pm_role_selection LIMIT 1").fetchone()
            if sel and sel["active"]:
                active_role = sel["active"]
        except sqlite3.OperationalError:
            pass

        chosen = role_id if role_id in role_ids else (active_role if active_role in role_ids else role_ids[0])
        roles = [{"id": rid, "name": role_names.get(rid, rid)} for rid in role_ids]

        # Collect muted targets if present
        muted_ids = set()
        try:
            for (raw,) in conn.execute(
                """SELECT v.value FROM heads h JOIN versions v USING(role,collection,key,revision)
                   WHERE h.role=? AND h.collection='mutes' AND h.retired=0""",
                (chosen,),
            ):
                m = json.loads(raw)
                if m.get("active", True):
                    for tid in (m.get("target_id"), m.get("memory_id")):
                        if tid:
                            muted_ids.add(tid)
                    for tid in m.get("memory_ids") or ():
                        muted_ids.add(tid)
        except Exception:
            pass

        # Load private_regression_cases (rc.22+) if present
        regressions = []
        active_forbidden_ids: set[str] = set()
        try:
            reg_rows = conn.execute(
                """SELECT case_id, status, attribution, created_at, updated_at, payload_json
                   FROM private_regression_cases
                   WHERE role=?
                   ORDER BY updated_at DESC, created_at DESC
                   LIMIT 30""",
                (chosen,),
            ).fetchall()
            for rr in reg_rows:
                try:
                    pl = json.loads(rr["payload_json"] or "{}")
                except Exception:
                    pl = {}
                is_redacted = bool(pl.get("redacted"))
                forb = [str(x) for x in (pl.get("forbidden_card_ids") or []) if x]
                if rr["status"] == "active":
                    active_forbidden_ids.update(forb)
                q_prev = "已脱敏记录" if is_redacted else str(pl.get("query_text") or "").strip()[:40]
                regressions.append({
                    "case_id": rr["case_id"],
                    "status": rr["status"] or "active",
                    "attribution": rr["attribution"] or "unknown",
                    "query_preview": q_prev or "(空问句)",
                    "forbidden_card_ids": forb,
                    "basis_count": len(pl.get("memory_basis_snapshot") or []),
                    "created_at": rr["created_at"] or "",
                    "updated_at": rr["updated_at"] or "",
                    "redacted": is_redacted,
                })
        except sqlite3.OperationalError:
            pass

        # Load memories and discover users while preserving per-user isolation
        rows = conn.execute(
            """SELECT h.key, v.value FROM heads h JOIN versions v USING(role,collection,key,revision)
               WHERE h.role=? AND h.collection='memories' AND h.retired=0
               ORDER BY v.epoch DESC""",
            (chosen,),
        ).fetchall()

        parsed_rows: list[tuple[str, dict, str]] = []
        user_counts: dict[str, int] = {}
        for row in rows:
            mid = row["key"]
            mem = json.loads(row["value"])
            src = mem.get("source") if isinstance(mem.get("source"), dict) else {}
            uid = str(mem.get("user_id") or src.get("user_id") or "owner")
            user_counts[uid] = user_counts.get(uid, 0) + 1
            parsed_rows.append((mid, mem, uid))

        sorted_users = sorted(user_counts.items(), key=lambda kv: (-kv[1], kv[0]))
        requested_user = (user_id or "").strip() or None
        if requested_user is not None:
            chosen_user = requested_user
        elif sorted_users:
            chosen_user = sorted_users[0][0]
        else:
            chosen_user = "owner"
        users = [{"id": u, "count": cnt} for u, cnt in sorted_users] or [{"id": chosen_user, "count": 0}]

        nodes = []
        node_by_id = {}
        projects_map: dict[str, str] = {}
        for mid, mem, uid in parsed_rows:
            if uid != chosen_user:
                continue
            src = mem.get("source") if isinstance(mem.get("source"), dict) else {}
            pid = src.get("project_id") or "default"
            pname = src.get("project_name") or ("日常生活" if pid == "default" else pid)
            projects_map[pid] = pname

            status = mem.get("status") or "current"
            if mid in muted_ids:
                status = "muted"
            storage = mem.get("storage") or "active"
            zone = "archive" if storage == "archived" else "active"
            gray = mem.get("graylist") if isinstance(mem.get("graylist"), dict) else {}
            gray_state = str(gray.get("state") or "green").lower()
            if status in ("muted", "revoked") or gray_state == "red":
                color_state = "red"
            elif gray_state == "yellow":
                color_state = "yellow"
            elif status == "superseded":
                color_state = "superseded"
            elif zone == "archive":
                color_state = "archive"
            else:
                color_state = "green"

            if mid.startswith("media-"):
                layer = "media"
            elif mid.startswith("utter-"):
                layer = "utter"
            elif mid.startswith("reply-"):
                layer = "reply"
            else:
                layer = "memory"
            is_raw_index = layer in ("utter", "reply")

            entities = [str(e) for e in (mem.get("entities") or []) if e][:6]
            topics = [str(t) for t in (mem.get("topics") or []) if t][:6]
            body = str(mem.get("canonical_text") or mem.get("body") or "").strip()
            imp = mem.get("importance")
            score_val = int(round(float(imp) * 100)) if isinstance(imp, (int, float)) and imp <= 1 else 75
            chunk_m = _CHUNK_ID_RE.match(mid)
            parent_id = chunk_m.group(1) if chunk_m else (src.get("parent_id") or mem.get("parent_id") or None)
            chunk_index = int(chunk_m.group(2)) if chunk_m else None
            is_media = mid.startswith("media-")
            node = {
                "id": mid,
                "title": _short_title(body, entities, is_media=is_media),
                "body": body or "(空内容)",
                "kind": mem.get("kind") or "fact",
                "layer": layer,
                "is_raw_index": is_raw_index,
                "agreement_mode": mem.get("agreement_mode") or None,
                "zone": zone,
                "status": status,
                "graylist_state": gray_state,
                "graylist_reason": str(gray.get("reason") or ""),
                "graylist_ttl": str(gray.get("ttl_expires_at") or ""),
                "color_state": color_state,
                "in_active_regression": mid in active_forbidden_ids,
                "tier": mem.get("tier") or ("P0" if score_val >= 85 else ("P1" if score_val >= 65 else "P2")),
                "score": max(10, min(100, score_val)),
                "project_id": pid,
                "project_name": pname,
                "user_id": uid,
                "speaker": src.get("speaker") or mem.get("speaker") or "user",
                "created_at": mem.get("created_at") or mem.get("first_user_evidence_at") or "",
                "event_date": mem.get("event_date"),
                "entities": entities,
                "topics": topics,
                "parent_id": parent_id,
                "chunk_index": chunk_index,
                "is_media": is_media,
            }
            nodes.append(node)
            node_by_id[mid] = node

        # Link chunk counts back to media root nodes
        chunk_counts: dict[str, int] = {}
        for n in nodes:
            pid_parent = n.get("parent_id")
            if pid_parent and pid_parent in node_by_id:
                chunk_counts[pid_parent] = chunk_counts.get(pid_parent, 0) + 1
            else:
                n["parent_id"] = None
        for root_id, cnt in chunk_counts.items():
            node_by_id[root_id]["chunk_count"] = cnt
            node_by_id[root_id]["is_media_root"] = True

        # Load edges from memory_links + memory_nodes
        edges = []
        try:
            link_rows = conn.execute(
                """SELECT ns.memory_id AS src_mid, nd.memory_id AS dst_mid,
                          l.vis_code, l.edge_code, l.weight
                   FROM memory_links l
                   JOIN memory_nodes ns ON ns.node_id = l.src_id AND ns.role_id = ?
                   JOIN memory_nodes nd ON nd.node_id = l.dst_id AND nd.role_id = ?""",
                (chosen, chosen),
            ).fetchall()
            for idx, lr in enumerate(link_rows, 1):
                if lr["src_mid"] not in node_by_id or lr["dst_mid"] not in node_by_id:
                    continue
                etype = int(lr["edge_code"]) & 15
                code_str, label_zh = EDGE_CODE_NAME.get(etype, ("RELATES_TO", "相关"))
                vis_str = VIS_NAME.get(int(lr["vis_code"]), "active")
                edges.append({
                    "id": f"rl_{idx}",
                    "source": lr["src_mid"],
                    "target": lr["dst_mid"],
                    "code": code_str,
                    "label": label_zh,
                    "vis": vis_str,
                    "weight": round(float(lr["weight"] or 0.7), 2),
                })
        except sqlite3.OperationalError:
            pass

        # If a v6 migrated snapshot has few explicit edges, surface gentle structural + entity co-occurrence hints
        if len(edges) == 0 and len(nodes) > 1:
            seen_pairs = set()
            e_idx = 0
            # 1) Structural parent -> chunk links (shown only when chunks are expanded)
            for n in nodes:
                if n.get("parent_id") and n["parent_id"] in node_by_id:
                    e_idx += 1
                    edges.append({
                        "id": f"chunk_{e_idx}",
                        "source": n["parent_id"],
                        "target": n["id"],
                        "code": "ELABORATES",
                        "label": "长文段落",
                        "vis": "active",
                        "weight": 0.55,
                    })
                    seen_pairs.add((n["parent_id"], n["id"]))
            # 2) Entity co-occurrence hints (skip intra-book chunk-to-chunk hairballs and raw dialogue fragments)
            non_chunk_or_root = [n for n in nodes if not n.get("parent_id") and not n.get("is_raw_index")]
            co_count = 0
            for i in range(len(non_chunk_or_root)):
                ent_a = set(non_chunk_or_root[i]["entities"])
                if not ent_a:
                    continue
                for j in range(i + 1, len(non_chunk_or_root)):
                    if non_chunk_or_root[i]["project_id"] != non_chunk_or_root[j]["project_id"]:
                        continue
                    shared = ent_a.intersection(non_chunk_or_root[j]["entities"])
                    pair = (non_chunk_or_root[i]["id"], non_chunk_or_root[j]["id"])
                    if shared and pair not in seen_pairs:
                        seen_pairs.add(pair)
                        e_idx += 1
                        co_count += 1
                        edges.append({
                            "id": f"inferred_{e_idx}",
                            "source": pair[0],
                            "target": pair[1],
                            "code": "RELATES_TO",
                            "label": "相关",
                            "vis": "shadow" if "archive" in (non_chunk_or_root[i]["zone"], non_chunk_or_root[j]["zone"]) else "active",
                            "weight": 0.65,
                        })
                        if co_count >= 40:
                            break
                if co_count >= 40:
                    break

        core_nodes = [n for n in nodes if not n["is_raw_index"]]
        raw_nodes = [n for n in nodes if n["is_raw_index"]]
        active_c = sum(1 for n in core_nodes if n["zone"] == "active" and n["status"] == "current")
        archive_c = sum(1 for n in core_nodes if n["zone"] == "archive")
        muted_c = sum(1 for n in core_nodes if n["status"] in ("muted", "revoked") or n["color_state"] == "red")
        sup_c = sum(1 for n in core_nodes if n["status"] == "superseded")
        green_c = sum(1 for n in core_nodes if n["color_state"] == "green")
        yellow_c = sum(1 for n in core_nodes if n["color_state"] == "yellow")
        red_c = sum(1 for n in core_nodes if n["color_state"] == "red")
        agr_c = sum(1 for n in core_nodes if n["kind"] == "agreement" and n["status"] == "current")
        edges_active = sum(1 for e in edges if e["vis"] == "active")
        edges_blocked = sum(1 for e in edges if e["vis"] == "disabled")
        reg_active = sum(1 for r in regressions if r["status"] == "active")
        reg_retracted = sum(1 for r in regressions if r["status"] != "active")

        if not projects_map:
            projects_map["default"] = "日常生活"

        return {
            "source": "real",
            "engine_version": "0.6.0-rc.27",
            "role_id": chosen,
            "role_name": role_names.get(chosen, chosen),
            "roles": roles,
            "user_id": chosen_user,
            "users": users,
            "projects": [{"id": k, "name": v} for k, v in projects_map.items()],
            "empty_notice": (
                "当前记忆库暂无已写入的记忆卡片。"
                "写入新记忆后点击刷新，节点就会在这里长出来。"
                if len(nodes) == 0
                else ""
            ),
            "stats": {
                "total": len(nodes),
                "core_memories": len(core_nodes),
                "raw_fragments": len(raw_nodes),
                "active": active_c,
                "archive": archive_c,
                "muted": muted_c,
                "superseded": sup_c,
                "green": green_c,
                "yellow": yellow_c,
                "red": red_c,
                "agreements": agr_c,
                "edges_total": len(edges),
                "edges_active": edges_active,
                "edges_blocked": edges_blocked,
                "regressions_total": len(regressions),
                "regressions_active": reg_active,
                "regressions_retracted": reg_retracted,
            },
            "regressions": regressions,
            "nodes": nodes,
            "edges": edges,
        }
    finally:
        conn.close()


def _trace_real(query: str, project_id: str, role_id: str | None, user_id: str | None = None) -> dict:
    snap, err = _prepare_readonly_snapshot(force_refresh=False)
    if not snap or not _ensure_rc27_import():
        return {"error": err or "无法加载真实记忆库引擎"}

    from persona_memory.store.api import open_store
    from persona_memory.retrieval.api import build_query, select, serialize_public_item
    from persona_memory.retrieval.named_fact import named_fact_query
    from persona_memory.retrieval.relevance import fuse, blend_neighbors

    graph = _load_real_graph(role_id=role_id, refresh=False, user_id=user_id)
    if "error" in graph:
        return graph
    chosen_user = (user_id or "").strip() or graph.get("user_id") or "owner"
    if not graph.get("nodes"):
        return {
            "source": "real",
            "query": query,
            "project_id": project_id,
            "user_id": chosen_user,
            "intent": "open",
            "steps": [
                {"step": 1, "key": "lexical_vector", "label": "第一跳 · 直接命中", "node_ids": [], "edge_ids": [], "note": "当前库尚未写入长期记忆。"},
                {"step": 2, "key": "graph_expand", "label": "第二跳 · 图谱扩散", "node_ids": [], "edge_ids": [], "note": "尚无语义边可扩散。"},
                {"step": 3, "key": "guards", "label": "安全防线 · 静音与隔离", "blocked_node_ids": [], "blocked_edge_ids": [], "cross_project_ids": [], "superseded_ids": [], "note": "安全围栏就绪（0.6.0-rc.27）。"},
                {"step": 4, "key": "budget_pack", "label": "600B 打包交付", "selected_ids": [], "dropped_ids": [], "used_bytes": 0, "budget_bytes": 600, "packed_cards": [], "note": "当前 0/600 字节；写入记忆后即可在此回放检索轨迹。"},
            ],
            "summary_zh": "当前记忆库暂无可检索的长期记忆，写入新记忆并刷新即可体验真实检索回放。",
        }
    chosen_role = graph["role_id"]
    now_iso = datetime.now(timezone(timedelta(hours=8))).isoformat(timespec="seconds")

    st = open_store(str(snap))
    try:
        ctx = {
            "role_id": chosen_role,
            "session_id": "widget-readonly-preview",
            "turn_id": "trace-1",
            "user_id": chosen_user,
            "origin": "main",
            "project_id": "" if project_id in ("", "default") else project_id,
            "at": now_iso,
            "mode": "main",
            "scope": "active",
            "phase": "tool",
            "policy": {},
        }
        spec = build_query(query, {"at": now_iso}, [])
        spec["natural_recall"] = True
        candidates = st.active_candidates(ctx, spec, now_iso)
        hits = fuse(spec, candidates, {}, "disabled")
        ranked = sorted(hits, key=lambda mid: (-hits[mid]["rrf"], mid))
        seeds = [mid for mid in ranked if hits[mid]["bm25"] > 0][:3]
        neighbors = st.visible_neighbors(ctx, seeds, limit=6, max_hops=2) if seeds else []
        blend_neighbors(spec, candidates, {}, "disabled", hits, neighbors, now_iso)

        options = {**ctx, "allowed_tiers": ["P0", "P1", "P2"], "hybrid_hits": hits}
        standing = [r for r in candidates if r.get("memory", r).get("agreement_mode") == "standing"]
        result = select(spec, candidates, standing, [], {"max_items": 4, "max_tokens": 600}, options)

        trace_rows = result.get("trace", {}).get("candidates", [])
        cand_ids = [r["memory"]["memory_id"] for r in candidates]
        graph_ids = [n["memory_id"] for n in neighbors]
        direct_ids = seeds or [mid for mid in cand_ids if mid not in set(graph_ids)][:6]
        selected_ids = [r["memory_id"] for r in trace_rows if r.get("selected")]
        dropped_ids = [r["memory_id"] for r in trace_rows if not r.get("selected")][:8]

        node_map = {n["id"]: n for n in graph["nodes"]}
        packed_cards = []
        used_bytes = 0
        for mid, item in zip(selected_ids, result.get("public_items", [])):
            cost = len(serialize_public_item(item).encode("utf-8"))
            used_bytes += cost
            n = node_map.get(mid, {})
            packed_cards.append({
                "id": mid,
                "title": n.get("title", mid),
                "text": item.get("text", n.get("body", "")),
                "bytes": cost,
                "via": "图谱关联" if mid in set(graph_ids) else "直接命中",
            })

        # Match edges connecting direct -> graph_ids or selected
        edge_ids = []
        active_set = set(direct_ids) | set(graph_ids) | set(selected_ids)
        for e in graph["edges"]:
            if e["vis"] == "active" and e["source"] in active_set and e["target"] in active_set:
                edge_ids.append(e["id"])

        return {
            "source": "real",
            "query": query,
            "project_id": project_id,
            "user_id": chosen_user,
            "intent": spec.get("intent", "open"),
            "steps": [
                {
                    "step": 1,
                    "key": "lexical_vector",
                    "label": "第一跳 · 直接命中",
                    "node_ids": direct_ids,
                    "edge_ids": [],
                    "note": f"在只读隔离快照中直接召回 {len(direct_ids)} 张候选记忆。",
                },
                {
                    "step": 2,
                    "key": "graph_expand",
                    "label": "第二跳 · 图谱扩散",
                    "node_ids": graph_ids,
                    "edge_ids": edge_ids,
                    "note": f"通过活跃语义边牵出 {len(graph_ids)} 张关联记忆。",
                },
                {
                    "step": 3,
                    "key": "guards",
                    "label": "安全防线 · 静音与隔离",
                    "blocked_node_ids": [n["id"] for n in graph["nodes"] if n["status"] == "muted"],
                    "blocked_edge_ids": [e["id"] for e in graph["edges"] if e["vis"] == "disabled"],
                    "cross_project_ids": [
                        n["id"] for n in graph["nodes"] if project_id and n["project_id"] != project_id
                    ][:6],
                    "superseded_ids": [n["id"] for n in graph["nodes"] if n["status"] == "superseded"][:6],
                    "note": "静音节点与跨项目记忆在候选入口已被隔离。",
                },
                {
                    "step": 4,
                    "key": "budget_pack",
                    "label": "600B 打包交付",
                    "selected_ids": selected_ids,
                    "dropped_ids": dropped_ids,
                    "used_bytes": used_bytes or int(result.get("token_count", 0)),
                    "budget_bytes": 600,
                    "packed_cards": packed_cards,
                    "note": f"最终入选 {len(selected_ids)} 张卡片，共占 {used_bytes or result.get('token_count', 0)}/600 字节。",
                },
            ],
            "summary_zh": (
                f"真实隔离快照检索完成：进入候选 {len(cand_ids)} 张，最终打包 {len(selected_ids)} 张"
                f"（{used_bytes or result.get('token_count', 0)}/600 字节）。"
            ),
        }
    finally:
        st.close()


def _trusted_private():
    return os.environ.get("LONGTEMPS_VISUALIZER_AUDIENCE")=="private" and os.environ.get("LONGTEMPS_VISUALIZER_JUDGMENT","ok")=="ok"


def _v2_star_graph(qs):
    _ensure_rc27_import()
    from contextlib import closing, contextmanager
    from persona_memory.app.common import safe_component
    from persona_memory.ledger import LedgerStore, ClaimInput, RawSpanInput
    from persona_memory.ledger.rpc import graph_payload
    if set(qs)-{"source","role","seed","cap","refresh"} or any(len(v)!=1 for v in qs.values()):
        raise ValueError("无效查询参数")
    p={k:v[0] for k,v in qs.items()}
    source=p.get("source","real")
    if source not in ("real","demo") or p.get("refresh","0") not in ("0","1"):raise ValueError("无效来源或刷新参数")
    role=p.get("role")
    if role is not None and not safe_component(role):raise ValueError("角色无效")
    cap=int(p.get("cap",128))
    seeds=p["seed"].split(",") if "seed" in p else None
    if seeds and (len(seeds)>128 or any(not s.strip() or len(s)>256 for s in seeds)):raise ValueError("线索无效")
    now=int(time.time())
    def payload(ledger,roles):
        selected=role or next(iter(roles),"")
        data=graph_payload(ledger,selected,now,now,cap,seeds,audience_context="private" if _trusted_private() else None)
        nodes=data["nodes"];n=sum(node["kind"]=="event" for node in nodes)
        return dict(**data,source=source,mode="v2_star_graph",engine_version="2.0.0-m3a",role_id=selected,roles=roles,
                    stats=dict(nodes=len(nodes),links=len(data["links"]),event_nodes=n,hub_nodes=len(nodes)-n),
                    empty_notice="" if nodes else "目前没有可以展示的记忆。")
    if source=="demo":
        with LedgerStore(":memory:") as ledger:
            text="我去过社区书展。"
            event=ClaimInput(quote=text,modality="occurred",predicate_class="media_event",value_type="activity",
                value_text="社区书展",value_key="社区书展",entity_key="社区书展",claim_kind="user_assertion",
                polarity="affirm",epistemic="asserted",stance="literal")
            ledger.ingest_span("demo",RawSpanInput("demo.1","demo",text,1,"demo"),[event])
            return payload(ledger,["demo"])
    with _SNAPSHOT_LOCK:
        snap,error=_prepare_readonly_snapshot(p.get("refresh")=="1")
        if not snap:
            if error and "未检测" not in error:raise ValueError("快照不可用")
            with LedgerStore(":memory:") as ledger:return payload(ledger,[])
        with closing(sqlite3.connect(_sqlite_ro_uri(snap),uri=True)) as db:
            db.row_factory=sqlite3.Row
            db.execute("PRAGMA query_only=ON")
            db.execute("BEGIN")
            class Snapshot:
                @contextmanager
                def _transaction(self,write=False):
                    if write:raise ValueError("只读快照")
                    yield db
            tables={r[0] for r in db.execute("SELECT name FROM sqlite_master WHERE type='table'")}
            if "v2_watermarks" not in tables or db.execute("PRAGMA user_version").fetchone()[0]<13:
                with LedgerStore(":memory:") as ledger:return payload(ledger,[])
            roles=sorted({r[0] for r in db.execute("SELECT role FROM roles UNION SELECT role FROM v2_watermarks")})
            return payload(LedgerStore.from_store(Snapshot()),roles)


class WidgetHandler(BaseHTTPRequestHandler):
    def log_message(self, fmt: str, *args) -> None:
        return  # Keep terminal clean

    def _send_json(self, payload: dict, status: int = 200) -> None:
        raw = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Cache-Control", "no-store")
        self.send_header("Content-Length", str(len(raw)))
        self.end_headers()
        self.wfile.write(raw)

    def _send_file(self, path: Path, content_type: str) -> None:
        if not path.is_file():
            self._send_json({"error": "前端文件尚未生成"}, status=404)
            return
        raw = path.read_bytes()
        self.send_response(HTTPStatus.OK)
        self.send_header("Content-Type", content_type)
        self.send_header("Cache-Control", "no-store")
        self.send_header("Content-Length", str(len(raw)))
        self.end_headers()
        self.wfile.write(raw)

    def do_GET(self) -> None:
        parsed = urlparse(self.path)
        path = parsed.path
        qs = parse_qs(parsed.query)

        if path in ("/", "/index.html"):
            self._send_file(WEB_DIR / "index.html", "text/html; charset=utf-8")
            return
        if path=="/api/v2/star-graph" and not _trusted_private():
            self._send_json({"error":"未取得本机独处授权"},403)
            return
        if path == "/api/v2/star-graph":
            try:
                self._send_json(_v2_star_graph(parse_qs(parsed.query,keep_blank_values=True,strict_parsing=True)))
            except (ValueError,TypeError):
                self._send_json({"error":"星图查询无效"},400)
            return
        if path == "/api/meta":
            live = _find_live_db() if _trusted_private() else None
            self._send_json({
                "v2_star_graph_endpoint":"/api/v2/star-graph",
                "sources": [
                    {"id": "demo", "label": "演示记忆网（18 节点全机制）", "available": True},
                    {
                        "id": "real",
                        "label": "本机真实只读快照",
                        "available": live is not None,
                    },
                ],
                "presets": PRESET_QUERIES,
                "edge_legend": EDGE_LEGEND,
                "budget_bytes": 600,
                "readonly": True,
            })
            return
        if path == "/api/graph":
            source = (qs.get("source") or ["demo"])[0]
            role_id = (qs.get("role") or [None])[0]
            user_id = (qs.get("user") or [None])[0]
            refresh = (qs.get("refresh") or ["0"])[0] == "1"
            if source=="real" and not _trusted_private():
                self._send_json({"error":"未取得本机独处授权"},403)
                return
            if source == "real":
                data = _load_real_graph(role_id=role_id, refresh=refresh, user_id=user_id)
                status = 200 if "error" not in data else 400
                self._send_json(data, status=status)
            else:
                self._send_json(get_demo_graph())
            return

        self._send_json({"error": "未找到接口"}, status=404)

    def do_POST(self) -> None:
        parsed = urlparse(self.path)
        if parsed.path != "/api/trace":
            self._send_json({"error": "未找到接口"}, status=404)
            return
        length = int(self.headers.get("Content-Length") or 0)
        if length > 65536:
            self._send_json({"error": "请求过大"}, status=413)
            return
        try:
            body = json.loads(self.rfile.read(length).decode("utf-8")) if length else {}
        except Exception:
            self._send_json({"error": "JSON 格式错误"}, status=400)
            return

        source = str(body.get("source") or "demo")
        query = str(body.get("query") or "").strip()
        raw_project_id = body.get("project_id")
        role_id = body.get("role_id")
        user_id = body.get("user_id")

        if source=="real" and not _trusted_private():
            self._send_json({"error":"未取得本机独处授权"},403)
            return
        if source == "real":
            project_id = "" if raw_project_id in (None, "", "default") else str(raw_project_id)
            data = _trace_real(query, project_id, role_id, user_id=user_id)
            status = 200 if "error" not in data else 400
            self._send_json(data, status=status)
        else:
            project_id = str(raw_project_id or "daily")
            self._send_json(simulate_demo_trace(query, project_id))


def main() -> None:
    global _EXPLICIT_DB_PATH
    parser = argparse.ArgumentParser(description="Longtemps Read-Only Memory Network Visualizer")
    parser.add_argument("--host", choices=("127.0.0.1","localhost"), default="127.0.0.1")
    parser.add_argument("--port", type=int, default=18765)
    parser.add_argument(
        "--db",
        type=Path,
        default=None,
        help="Optional path to a local Longtemps SQLite memory.sqlite3 file (always read via an isolated read-only snapshot).",
    )
    args = parser.parse_args()
    if args.db is not None:
        _EXPLICIT_DB_PATH = args.db.expanduser().resolve()

    if _EXPLICIT_DB_PATH is not None or os.environ.get("LONGTEMPS_DB", "").strip():
        live, err = _resolve_live_db()
        if live is None:
            print(f"Error: {err}", file=sys.stderr, flush=True)
            raise SystemExit(2)

    server = ThreadingHTTPServer(("127.0.0.1", args.port), WidgetHandler)
    print(f"Longtemps Visualizer (READ-ONLY) listening on http://{args.host}:{args.port}", flush=True)
    if _EXPLICIT_DB_PATH is not None:
        print(f"Local DB target (read-only snapshot mode): {_EXPLICIT_DB_PATH}", flush=True)
    else:
        print("Running in zero-config Demo mode (pass --db /path/to/memory.sqlite3 to inspect a local DB).", flush=True)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()


if __name__ == "__main__":
    main()
