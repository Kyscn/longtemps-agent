"""100% synthetic demo dataset and trace simulator for the Memory Graph Widget.

No real user memory data is stored here or sent to any external API.
"""

from __future__ import annotations

import json
import re

EDGE_LEGEND = [
    {"code": "SUPERSEDES", "label": "更新自", "reverse": "被更新为", "desc": "新记忆覆盖了旧事实"},
    {"code": "ELABORATES", "label": "补充细化", "reverse": "得到补充", "desc": "为同一件事补充细节"},
    {"code": "SAME_EPISODE", "label": "同次安排", "reverse": "同次安排", "desc": "同一事件或行程的关联项"},
    {"code": "CAUSES", "label": "引发", "reverse": "起因", "desc": "前因后果关系"},
    {"code": "RELATES_TO", "label": "相关", "reverse": "相关", "desc": "主题或对象相关联"},
    {"code": "CONFLICTS", "label": "冲突待澄清", "reverse": "冲突待澄清", "desc": "两条记录存在矛盾"},
]

PRESET_QUERIES = [
    {
        "query": "明天有什么安排？",
        "project_id": "daily",
        "tag": "跨日历 + 替代链",
        "hint": "看旧改期如何被跳过，新安排顺着「同次安排」点亮场馆",
    },
    {
        "query": "家用封套怎么编号？",
        "project_id": "daily",
        "tag": "跨项目隔离墙",
        "hint": "看工作项目的 WP-6000 如何被隔离墙精准挡住",
    },
    {
        "query": "上次那家面馆怎么样？",
        "project_id": "daily",
        "tag": "两跳扩散 + 静音墙",
        "hint": "看两跳关联如何生效，同时静音节点及其后端链路被红线拦截",
    },
    {
        "query": "我平时喝什么咖啡？",
        "project_id": "daily",
        "tag": "偏好更新链",
        "hint": "看旧偏好「美式」已被「燕麦拿铁」更新自替代",
    },
]

DEMO_PROJECTS = [
    {"id": "daily", "name": "日常生活"},
    {"id": "work-studio", "name": "装帧工坊"},
]

DEMO_NODES = [
    {
        "id": "m_plan_old",
        "title": "原定周六看展",
        "body": "原计划明天上午十点去南岸美术馆看版画展。",
        "kind": "plan",
        "zone": "active",
        "status": "superseded",
        "tier": "P1",
        "score": 52,
        "project_id": "daily",
        "project_name": "日常生活",
        "speaker": "user",
        "created_at": "2026-12-03T19:10:00+08:00",
        "event_date": "2026-12-06",
        "entities": ["南岸美术馆", "版画展"],
        "topics": ["日程", "展览"],
        "keywords": ["明天", "安排", "看展", "美术馆", "周六"],
    },
    {
        "id": "m_plan_new",
        "title": "改期周日下午看展",
        "body": "南岸美术馆版画展改到明天下午两点半，和林同学在东门汇合。",
        "kind": "plan",
        "zone": "active",
        "status": "current",
        "tier": "P0",
        "score": 94,
        "project_id": "daily",
        "project_name": "日常生活",
        "speaker": "user",
        "created_at": "2026-12-05T10:15:00+08:00",
        "event_date": "2026-12-06",
        "entities": ["南岸美术馆", "版画展", "林同学"],
        "topics": ["日程", "展览"],
        "keywords": ["明天", "安排", "看展", "美术馆", "下午", "日程"],
    },
    {
        "id": "m_venue_ticket",
        "title": "美术馆东门预约码",
        "body": "南岸美术馆东门需提前出示电子预约码，馆内可寄包。",
        "kind": "fact",
        "zone": "active",
        "status": "current",
        "tier": "P1",
        "score": 81,
        "project_id": "daily",
        "project_name": "日常生活",
        "speaker": "user",
        "created_at": "2026-12-05T10:18:00+08:00",
        "event_date": "2026-12-06",
        "entities": ["南岸美术馆", "预约码"],
        "topics": ["日程", "展览"],
        "keywords": ["美术馆", "东门", "预约码", "看展"],
    },
    {
        "id": "m_cafe_near",
        "title": "展后去河畔书咖",
        "body": "看完版画展打算顺路去美术馆旁边的河畔书咖坐一会儿。",
        "kind": "plan",
        "zone": "active",
        "status": "current",
        "tier": "P1",
        "score": 76,
        "project_id": "daily",
        "project_name": "日常生活",
        "speaker": "user",
        "created_at": "2026-12-05T10:25:00+08:00",
        "event_date": "2026-12-06",
        "entities": ["河畔书咖", "南岸美术馆"],
        "topics": ["日程", "咖啡"],
        "keywords": ["明天", "书咖", "咖啡", "看展"],
    },
    {
        "id": "m_coffee_old",
        "title": "以前常喝冰美式",
        "body": "之前早上习惯点冰美式，不太加糖。",
        "kind": "preference",
        "zone": "archive",
        "status": "superseded",
        "tier": "P2",
        "score": 45,
        "project_id": "daily",
        "project_name": "日常生活",
        "speaker": "user",
        "created_at": "2026-10-12T09:00:00+08:00",
        "event_date": None,
        "entities": ["冰美式"],
        "topics": ["饮食", "咖啡"],
        "keywords": ["咖啡", "美式", "喝"],
    },
    {
        "id": "m_coffee_new",
        "title": "现在偏爱热燕麦拿铁",
        "body": "最近换胃口了，平时喝咖啡基本只点少冰或热燕麦拿铁，不加糖浆。",
        "kind": "preference",
        "zone": "active",
        "status": "current",
        "tier": "P0",
        "score": 91,
        "project_id": "daily",
        "project_name": "日常生活",
        "speaker": "user",
        "created_at": "2026-11-28T08:40:00+08:00",
        "event_date": None,
        "entities": ["燕麦拿铁"],
        "topics": ["饮食", "咖啡"],
        "keywords": ["咖啡", "燕麦", "拿铁", "平时", "喝"],
    },
    {
        "id": "m_stomach_note",
        "title": "空腹喝黑咖胃不舒服",
        "body": "上个月空腹喝黑咖啡胃有点不舒服，所以改喝温和的燕麦拿铁。",
        "kind": "fact",
        "zone": "active",
        "status": "current",
        "tier": "P1",
        "score": 78,
        "project_id": "daily",
        "project_name": "日常生活",
        "speaker": "user",
        "created_at": "2026-11-28T08:42:00+08:00",
        "event_date": None,
        "entities": ["燕麦拿铁", "黑咖啡"],
        "topics": ["饮食", "健康"],
        "keywords": ["咖啡", "胃", "燕麦拿铁"],
    },
    {
        "id": "m_noodle_shop",
        "title": "松桥面馆清汤面",
        "body": "上次去松桥面馆点了招牌清汤面，汤底清甜不腻，门口有一排木椅。",
        "kind": "event",
        "zone": "active",
        "status": "current",
        "tier": "P0",
        "score": 88,
        "project_id": "daily",
        "project_name": "日常生活",
        "speaker": "user",
        "created_at": "2026-11-22T12:30:00+08:00",
        "event_date": "2026-11-22",
        "entities": ["松桥面馆", "清汤面"],
        "topics": ["饮食"],
        "keywords": ["面馆", "松桥", "清汤面", "上次", "怎么样"],
    },
    {
        "id": "m_noodle_hours",
        "title": "松桥面馆营业时间",
        "body": "松桥面馆中午十一点开门，下午两点半午休，周末最好十二点前去。",
        "kind": "fact",
        "zone": "active",
        "status": "current",
        "tier": "P1",
        "score": 80,
        "project_id": "daily",
        "project_name": "日常生活",
        "speaker": "user",
        "created_at": "2026-11-22T12:35:00+08:00",
        "event_date": None,
        "entities": ["松桥面馆"],
        "topics": ["饮食"],
        "keywords": ["面馆", "开门", "营业时间"],
    },
    {
        "id": "m_noodle_muted_bridge",
        "title": "面馆偶遇前同事（已静音）",
        "body": "那天在松桥面馆碰见了前同事阿周，聊了些不想再提的旧事。",
        "kind": "event",
        "zone": "active",
        "status": "muted",
        "tier": "P1",
        "score": 70,
        "project_id": "daily",
        "project_name": "日常生活",
        "speaker": "user",
        "created_at": "2026-11-22T13:10:00+08:00",
        "event_date": "2026-11-22",
        "entities": ["松桥面馆", "阿周"],
        "topics": ["人际"],
        "keywords": ["面馆", "阿周", "前同事"],
    },
    {
        "id": "m_muted_tail",
        "title": "阿周的新住址（受静音墙保护）",
        "body": "阿周搬去了西溪园区附近，说以后有机会再约。",
        "kind": "fact",
        "zone": "active",
        "status": "current",
        "tier": "P2",
        "score": 61,
        "project_id": "daily",
        "project_name": "日常生活",
        "speaker": "user",
        "created_at": "2026-11-22T13:12:00+08:00",
        "event_date": None,
        "entities": ["阿周", "西溪园区"],
        "topics": ["人际"],
        "keywords": ["西溪", "住址", "阿周"],
    },
    {
        "id": "m_daily_sleeve",
        "title": "家用相册封套收纳",
        "body": "家里相册的透明封套按年份贴小标签，放在书柜第二层防潮盒里。",
        "kind": "fact",
        "zone": "active",
        "status": "current",
        "tier": "P1",
        "score": 83,
        "project_id": "daily",
        "project_name": "日常生活",
        "speaker": "user",
        "created_at": "2026-11-30T21:00:00+08:00",
        "event_date": None,
        "entities": ["家用封套", "相册"],
        "topics": ["收纳"],
        "keywords": ["家用", "封套", "编号", "标签", "相册"],
    },
    {
        "id": "m_work_code",
        "title": "工作批号 WP-6000",
        "body": "装帧工坊客户的精装封套打样编号统一记为 WP-6000，封面压纹用灰卡。",
        "kind": "fact",
        "zone": "active",
        "status": "current",
        "tier": "P0",
        "score": 95,
        "project_id": "work-studio",
        "project_name": "装帧工坊",
        "speaker": "user",
        "created_at": "2026-12-01T15:20:00+08:00",
        "event_date": None,
        "entities": ["WP-6000", "精装封套"],
        "topics": ["工坊", "编号"],
        "keywords": ["封套", "编号", "WP-6000", "打样", "灰卡"],
    },
    {
        "id": "m_work_paper",
        "title": "工坊封边选材规范",
        "body": "装帧工坊冬季批次封边统一选用 180g 亚麻布纹纸，避免翘边。",
        "kind": "fact",
        "zone": "active",
        "status": "current",
        "tier": "P1",
        "score": 84,
        "project_id": "work-studio",
        "project_name": "装帧工坊",
        "speaker": "user",
        "created_at": "2026-12-01T15:30:00+08:00",
        "event_date": None,
        "entities": ["亚麻布纹纸", "装帧工坊"],
        "topics": ["工坊", "选材"],
        "keywords": ["封边", "选材", "亚麻", "封套"],
    },
    {
        "id": "m_work_deadline",
        "title": "工坊周五交样",
        "body": "WP-6000 精装封套样品需要在下周五下午五点前寄给出版社确认。",
        "kind": "plan",
        "zone": "active",
        "status": "current",
        "tier": "P0",
        "score": 89,
        "project_id": "work-studio",
        "project_name": "装帧工坊",
        "speaker": "user",
        "created_at": "2026-12-02T11:00:00+08:00",
        "event_date": "2026-12-11",
        "entities": ["WP-6000", "出版社"],
        "topics": ["工坊", "日程"],
        "keywords": ["交样", "WP-6000", "封套", "周五"],
    },
    {
        "id": "m_cat_food",
        "title": "橘猫小核桃爱吃鸡肉罐",
        "body": "家里的橘猫小核桃偏爱白肉鸡肉罐头，对鱼味罐头兴致一般。",
        "kind": "preference",
        "zone": "archive",
        "status": "current",
        "tier": "P2",
        "score": 66,
        "project_id": "daily",
        "project_name": "日常生活",
        "speaker": "user",
        "created_at": "2026-10-20T20:10:00+08:00",
        "event_date": None,
        "entities": ["小核桃", "鸡肉罐头"],
        "topics": ["宠物"],
        "keywords": ["猫", "小核桃", "罐头"],
    },
    {
        "id": "m_agree_concise",
        "title": "约定：先说结论再展开",
        "body": "以后聊计划或方案时，先用两句话说清结论，再按需要展开细节。",
        "kind": "agreement",
        "zone": "active",
        "status": "current",
        "tier": "P0",
        "score": 92,
        "project_id": "daily",
        "project_name": "日常生活",
        "speaker": "user",
        "created_at": "2026-11-15T22:00:00+08:00",
        "event_date": None,
        "entities": ["表达偏好"],
        "topics": ["约定"],
        "keywords": ["约定", "结论", "简洁"],
    },
    {
        "id": "m_conflict_time",
        "title": "周日是否约晚饭（待澄清）",
        "body": "林同学问周日看完展要不要顺便吃晚饭，但还没最终定下来。",
        "kind": "event",
        "zone": "archive",
        "status": "current",
        "tier": "P2",
        "score": 58,
        "project_id": "daily",
        "project_name": "日常生活",
        "speaker": "assistant",
        "created_at": "2026-12-04T21:10:00+08:00",
        "event_date": "2026-12-06",
        "entities": ["林同学", "晚饭"],
        "topics": ["日程"],
        "keywords": ["晚饭", "周日", "林同学"],
    },
]

DEMO_EDGES = [
    {"id": "e1", "source": "m_plan_new", "target": "m_plan_old", "code": "SUPERSEDES", "label": "更新自", "vis": "active", "weight": 0.96},
    {"id": "e2", "source": "m_plan_new", "target": "m_venue_ticket", "code": "SAME_EPISODE", "label": "同次安排", "vis": "active", "weight": 0.91},
    {"id": "e3", "source": "m_plan_new", "target": "m_cafe_near", "code": "SAME_EPISODE", "label": "同次安排", "vis": "active", "weight": 0.85},
    {"id": "e4", "source": "m_cafe_near", "target": "m_coffee_new", "code": "RELATES_TO", "label": "相关", "vis": "active", "weight": 0.72},
    {"id": "e5", "source": "m_plan_new", "target": "m_conflict_time", "code": "CONFLICTS", "label": "冲突待澄清", "vis": "shadow", "weight": 0.64},
    {"id": "e6", "source": "m_coffee_new", "target": "m_coffee_old", "code": "SUPERSEDES", "label": "更新自", "vis": "shadow", "weight": 0.94},
    {"id": "e7", "source": "m_stomach_note", "target": "m_coffee_new", "code": "CAUSES", "label": "引发", "vis": "active", "weight": 0.89},
    {"id": "e8", "source": "m_noodle_shop", "target": "m_noodle_hours", "code": "ELABORATES", "label": "补充细化", "vis": "active", "weight": 0.92},
    {"id": "e9", "source": "m_noodle_shop", "target": "m_noodle_muted_bridge", "code": "SAME_EPISODE", "label": "同次安排", "vis": "disabled", "weight": 0.84},
    {"id": "e10", "source": "m_noodle_muted_bridge", "target": "m_muted_tail", "code": "ELABORATES", "label": "补充细化", "vis": "disabled", "weight": 0.80},
    {"id": "e11", "source": "m_work_code", "target": "m_work_paper", "code": "ELABORATES", "label": "补充细化", "vis": "active", "weight": 0.90},
    {"id": "e12", "source": "m_work_code", "target": "m_work_deadline", "code": "SAME_EPISODE", "label": "同次安排", "vis": "active", "weight": 0.93},
    {"id": "e13", "source": "m_daily_sleeve", "target": "m_cat_food", "code": "RELATES_TO", "label": "相关", "vis": "shadow", "weight": 0.55},
    {"id": "e14", "source": "m_agree_concise", "target": "m_plan_new", "code": "RELATES_TO", "label": "相关", "vis": "active", "weight": 0.62},
]


def get_demo_graph() -> dict:
    active = sum(1 for n in DEMO_NODES if n["zone"] == "active" and n["status"] == "current")
    archive = sum(1 for n in DEMO_NODES if n["zone"] == "archive")
    muted = sum(1 for n in DEMO_NODES if n["status"] == "muted")
    superseded = sum(1 for n in DEMO_NODES if n["status"] == "superseded")
    edges_active = sum(1 for e in DEMO_EDGES if e["vis"] == "active")
    edges_blocked = sum(1 for e in DEMO_EDGES if e["vis"] == "disabled")
    enriched_nodes = []
    for n in DEMO_NODES:
        st = n["status"]
        zn = n["zone"]
        if st in ("muted", "revoked"):
            cs, gs = "red", "red"
        elif st == "superseded":
            cs, gs = "superseded", "green"
        elif zn == "archive":
            cs, gs = "archive", "green"
        else:
            cs, gs = "green", "green"
        enriched_nodes.append({
            **n,
            "layer": "memory",
            "is_raw_index": False,
            "agreement_mode": "standing" if n["kind"] == "agreement" else None,
            "graylist_state": gs,
            "graylist_reason": "",
            "graylist_ttl": "",
            "color_state": cs,
            "in_active_regression": False,
        })
    green_c = sum(1 for n in enriched_nodes if n["color_state"] == "green")
    yellow_c = sum(1 for n in enriched_nodes if n["color_state"] == "yellow")
    red_c = sum(1 for n in enriched_nodes if n["color_state"] == "red")
    agr_c = sum(1 for n in enriched_nodes if n["kind"] == "agreement" and n["status"] == "current")
    return {
        "source": "demo",
        "engine_version": "0.6.0-rc.27",
        "role_id": "shanshan_demo",
        "role_name": "珊珊（演示记忆网）",
        "roles": [{"id": "shanshan_demo", "name": "珊珊（演示记忆网）"}],
        "projects": DEMO_PROJECTS,
        "stats": {
            "total": len(enriched_nodes),
            "core_memories": len(enriched_nodes),
            "raw_fragments": 0,
            "active": active,
            "archive": archive,
            "muted": muted,
            "superseded": superseded,
            "green": green_c,
            "yellow": yellow_c,
            "red": red_c,
            "agreements": agr_c,
            "edges_total": len(DEMO_EDGES),
            "edges_active": edges_active,
            "edges_blocked": edges_blocked,
            "regressions_total": 0,
            "regressions_active": 0,
            "regressions_retracted": 0,
        },
        "regressions": [],
        "nodes": enriched_nodes,
        "edges": DEMO_EDGES,
    }


def _tokenize_zh(text: str) -> set[str]:
    cleaned = re.sub(r"[^\w\u4e00-\u9fff]+", " ", text.lower()).strip()
    tokens = set(cleaned.split())
    cjk = re.findall(r"[\u4e00-\u9fff]+", cleaned)
    for chunk in cjk:
        if len(chunk) <= 2:
            tokens.add(chunk)
        else:
            for i in range(len(chunk) - 1):
                tokens.add(chunk[i : i + 2])
    return {t for t in tokens if len(t) >= 2 or t.isalnum()}


def simulate_demo_trace(query: str, project_id: str = "daily") -> dict:
    q = (query or "").strip()
    if not q:
        q = PRESET_QUERIES[0]["query"]
    q_tokens = _tokenize_zh(q)
    node_map = {n["id"]: n for n in DEMO_NODES}

    scored_same_project = []
    cross_project_blocked = []
    superseded_skipped = []

    for node in DEMO_NODES:
        hay = " ".join([node["title"], node["body"], *node.get("entities", []), *node.get("keywords", [])]).lower()
        overlap = sum(1 for kw in node.get("keywords", []) if kw.lower() in q.lower())
        tok_hits = sum(1 for tok in q_tokens if tok in hay)
        relevance = overlap * 3 + tok_hits
        if relevance <= 0:
            continue
        if project_id and node["project_id"] != project_id:
            cross_project_blocked.append((relevance, node["id"]))
            continue
        if node["status"] == "superseded":
            superseded_skipped.append(node["id"])
            continue
        if node["status"] == "muted":
            continue
        if node["zone"] != "active":
            continue
        scored_same_project.append((relevance, node["score"], node["id"]))

    scored_same_project.sort(key=lambda x: (-x[0], -x[1], x[2]))
    stage1_ids = [nid for _, _, nid in scored_same_project[:3]]
    stage1_set = set(stage1_ids)

    stage2_ids = []
    stage2_edges = []
    blocked_nodes = []
    blocked_edges = []

    # 1-hop & 2-hop graph expansion + mute wall detection
    frontier = list(stage1_ids)
    visited = set(stage1_ids)
    for hop in (1, 2):
        next_frontier = []
        for cur in frontier:
            for edge in DEMO_EDGES:
                if edge["source"] == cur:
                    other = edge["target"]
                elif edge["target"] == cur:
                    other = edge["source"]
                else:
                    continue
                target_node = node_map[other]
                if edge["vis"] == "disabled" or target_node["status"] == "muted":
                    if edge["id"] not in blocked_edges:
                        blocked_edges.append(edge["id"])
                    if other not in blocked_nodes and other not in stage1_set:
                        blocked_nodes.append(other)
                    # Also flag muted node's downstream 2nd-hop tail as protected
                    for e2 in DEMO_EDGES:
                        if e2["vis"] == "disabled" and (e2["source"] == other or e2["target"] == other):
                            tail = e2["target"] if e2["source"] == other else e2["source"]
                            if e2["id"] not in blocked_edges:
                                blocked_edges.append(e2["id"])
                            if tail not in blocked_nodes and tail not in visited:
                                blocked_nodes.append(tail)
                    continue
                if edge["vis"] != "active":
                    continue
                if target_node["status"] != "current" or target_node["zone"] != "active":
                    continue
                if project_id and target_node["project_id"] != project_id:
                    continue
                if other not in visited:
                    visited.add(other)
                    stage2_ids.append(other)
                    stage2_edges.append(edge["id"])
                    if hop == 1:
                        next_frontier.append(other)
        frontier = next_frontier

    # 600-byte UTF-8 budget packing (max 4 items)
    budget_bytes = 600
    used_bytes = 0
    selected_ids = []
    dropped_ids = []
    packed_cards = []
    ordered_candidates = stage1_ids + [nid for nid in stage2_ids if nid not in stage1_set]

    for nid in ordered_candidates:
        node = node_map[nid]
        item = {"text": node["body"]}
        cost = len((json.dumps(item, ensure_ascii=False, separators=(",", ":")) + "\n").encode("utf-8"))
        if len(selected_ids) < 4 and used_bytes + cost <= budget_bytes:
            selected_ids.append(nid)
            used_bytes += cost
            packed_cards.append({
                "id": nid,
                "title": node["title"],
                "text": node["body"],
                "bytes": cost,
                "via": "直接命中" if nid in stage1_set else "图谱关联",
            })
        else:
            dropped_ids.append(nid)

    cross_ids = [nid for _, nid in sorted(cross_project_blocked, reverse=True)]
    intent = "schedule" if any(k in q for k in ("明天", "安排", "日程", "周")) else "exact"

    summary_parts = [f"直接命中 {len(stage1_ids)} 张活跃卡"]
    if stage2_ids:
        summary_parts.append(f"顺着关系网牵出 {len(stage2_ids)} 张关联卡")
    if blocked_nodes:
        summary_parts.append(f"静音墙拦截 {len(blocked_nodes)} 个节点")
    if cross_ids:
        summary_parts.append(f"跨项目隔离挡住 {len(cross_ids)} 张外项目卡")
    if superseded_skipped:
        summary_parts.append(f"跳过 {len(superseded_skipped)} 张已覆盖旧卡")
    summary_parts.append(f"最终打包 {len(selected_ids)} 张（{used_bytes}/{budget_bytes} 字节）交付前台")

    return {
        "source": "demo",
        "query": q,
        "project_id": project_id,
        "intent": intent,
        "steps": [
            {
                "step": 1,
                "key": "lexical_vector",
                "label": "第一跳 · 直接命中",
                "node_ids": stage1_ids,
                "edge_ids": [],
                "note": f"在当前项目活跃区直接搜中 {len(stage1_ids)} 张高相关卡片。" if stage1_ids else "本句未直接命中活跃记忆。",
            },
            {
                "step": 2,
                "key": "graph_expand",
                "label": "第二跳 · 图谱扩散",
                "node_ids": stage2_ids,
                "edge_ids": stage2_edges,
                "note": f"沿有效语义连线补充拉回 {len(stage2_ids)} 张关联上下文。" if stage2_ids else "无额外有效两跳扩散节点。",
            },
            {
                "step": 3,
                "key": "guards",
                "label": "安全防线 · 静音与隔离",
                "blocked_node_ids": blocked_nodes,
                "blocked_edge_ids": blocked_edges,
                "cross_project_ids": cross_ids,
                "superseded_ids": superseded_skipped,
                "note": (
                    f"静音墙拦下 {len(blocked_nodes)} 个节点，跨项目隔离挡住 {len(cross_ids)} 张外项目卡，跳过 {len(superseded_skipped)} 张旧版本。"
                    if (blocked_nodes or cross_ids or superseded_skipped)
                    else "本轮未触发静音墙或跨项目拦截。"
                ),
            },
            {
                "step": 4,
                "key": "budget_pack",
                "label": "600B 打包交付",
                "selected_ids": selected_ids,
                "dropped_ids": dropped_ids,
                "used_bytes": used_bytes,
                "budget_bytes": budget_bytes,
                "packed_cards": packed_cards,
                "note": f"按优先级装入 {len(selected_ids)} 张小纸条，共占用 {used_bytes}/{budget_bytes} 字节 UTF-8。",
            },
        ],
        "summary_zh": "；".join(summary_parts) + "。",
    }
