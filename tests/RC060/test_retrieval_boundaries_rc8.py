"""Check the store boundary, public projections and natural questions using independent records."""
import unittest
from unittest.mock import patch

import test_fast_route_and_hot_memory as fast
import test_network_retrieval_rc5 as network_fixture
from persona_memory.app import hot_memory
from persona_memory.retrieval.lexical import terms
from persona_memory.retrieval.query import build_query
from persona_memory.retrieval.relevance import blend_neighbors, fuse
from persona_memory.retrieval.named_fact import named_fact_query
from persona_memory.store import network


class StoreBoundaries(unittest.TestCase):
    setUp = network_fixture.PublicRetrieval.setUp
    open_service = fast.FastMemoryTests.open_service
    rpc = fast.FastMemoryTests.rpc
    prepare = fast.FastMemoryTests.prepare
    finish = fast.FastMemoryTests.finish
    memory = network_fixture.PublicRetrieval.memory
    write = network_fixture.PublicRetrieval.write
    flag = network_fixture.PublicRetrieval.flag

    def candidates(self, text, ctx=None):
        spec = dict(natural_recall=True, keywords=terms(text), query_text=text)
        rows = self.fg.store.active_candidates(ctx or self.ctx, spec, self.now)
        return {r["memory"]["memory_id"]: r["bm25"] for r in rows}

    def link(self, *pairs):
        self.write([], [dict(src_mid=a, dst_mid=b, edge_type=network.RELATES_TO, weight=.9)
                        for a, b in pairs])

    def test_project_scope_requires_one_matching_source_and_personal_stays_portable(self):
        self.memory("scoped", "绒布档案的封套是淡紫色。", scope="project",
                    owner={"project_id": r"D:\Note\Repair"},
                    source_contexts=[{"session_id":"backup-session", "project_id":"study-room"}])
        self.memory("general", "我总把钢笔放在衬衣口袋。")
        for project, expected in (("d:/NOTE/repair", True), ("study-room", True), ("STUDY-ROOM", False),
                                  ("other", False), (None, False)):
            with self.subTest(project=project):
                ctx = {**self.ctx, "project_id":project}
                ids = self.candidates("绒布档案", ctx)
                self.assertEqual("scoped" in ids, expected)
                self.assertIn("general", ids)

    def test_reused_hot_snapshot_and_graph_check_the_readers_project(self):
        self.memory("secret", "染色工艺样品必须冷藏。", scope="project", importance=1)
        self.memory("portable", "我喜欢吃黑莓。", scope="global")
        self.link(("portable", "secret"))
        hot_memory.refresh_snapshot(self.bg, self.worker)
        def hot_ids(ctx):
            return [r["memory_id"] for r in hot_memory.read_snapshot(self.fg, ctx)["top_memories"]]
        self.assertIn("secret", hot_ids(self.ctx))
        for other in ("visitor", None):
            ctx = {**self.ctx, "project_id":other}
            self.assertNotIn("secret", hot_ids(ctx))
            self.assertIn("portable", hot_ids(ctx))
            self.assertFalse(self.fg.store.visible_neighbors(ctx, ["portable"], limit=6, max_hops=2))

    def test_named_field_association_and_plan_respect_scope(self):
        name, value = "河西织坊", "春蚕十一"
        self.memory("work-note", f"{name}的编号是{value}。", scope="project", entities=[name],
                    attributes=[dict(subject=name, key="编号", value=value, polarity="affirmed",
                                     evidence="source-work-note")])
        self.memory("work-plan", "我明天下午去验布。", scope="project", kind="event",
                    event_date="2026-12-05", owner_role="user", entry_role="plan", plan_state="active")
        spec = named_fact_query(build_query(name+"的编号是什么？", {"at":self.now}))
        self.assertTrue(spec["named_fact"])
        def projections(ctx):
            store = self.fg.store
            rows, _ = store.named_fact_candidates(ctx, spec, self.now)
            return ({r["memory"]["memory_id"] for r in rows}, set(store.association_groups(ctx)),
                    {r["memory_id"] for r in store.active_plans(ctx, self.now)})
        ids, names, plans = projections(self.ctx)
        self.assertIn("work-note", ids)
        self.assertIn(name, names)
        self.assertIn("work-plan", plans)
        self.assertEqual(projections({**self.ctx, "project_id":"personal"}), (set(),set(),set()))

    def test_muted_historical_edge_blocks_only_a_disconnected_zero_hit(self):
        for key, body in (("seed","珐琅徽章"), ("muted","铜绿隔板"), ("tail","绸布围巾"),
                          ("bridge","琥珀印台"), ("free","沙漏底座")):
            self.memory(key, body)
        self.link(("muted","seed"), ("tail","muted"))
        with patch.object(network, "muted_adjacent_ids", side_effect=AssertionError("unneeded graph scan")):
            self.assertEqual(self.candidates("珐琅徽章")["tail"], 0)
        self.write([self.flag("muted", mute=True)])
        blocked = self.candidates("珐琅徽章")
        self.assertGreater(blocked["seed"], 0)
        self.assertNotIn("tail", blocked)
        self.assertNotIn("muted", blocked)
        self.assertIn("free", blocked)
        self.assertGreater(self.candidates("绸布围巾")["tail"], 0)
        self.link(("seed","bridge"), ("bridge","tail"))
        self.assertEqual(self.candidates("珐琅徽章")["tail"], 0)
        self.write([self.flag("bridge", mute=True)])
        self.assertNotIn("tail", self.candidates("珐琅徽章"))

    def test_foreign_or_expired_bridge_cannot_restore_zero_hit(self):
        for key, body, extra in (("start","桂皮香囊",{}), ("quiet","蜂蜡印章",{}),
                                 ("end","磁石滚珠",{}), ("closed","磨砂戒指",{"expires_at":"2026-12-01"}),
                                 ("private","薄荷香片",{"scope":"project","owner":{"project_id":"remote"}})):
            self.memory(key, body, **extra)
        for bridge in ("quiet", "closed", "private"):
            self.link(("start",bridge), (bridge,"end"))
        self.write([self.flag("quiet", mute=True)])
        self.assertNotIn("end", self.candidates("桂皮香囊"))
        self.assertGreater(self.candidates("磁石滚珠")["end"], 0)


class NaturalQuestions(unittest.TestCase):
    def test_named_episode_can_supply_its_own_reference(self):
        for q in ("说到棉纱修复那次，后来还有什么记录？", "想回忆琉璃染色那回，后来怎么了？"):
            with self.subTest(q=q):
                spec = build_query(q, {"at":fast.NOW}, [])
                self.assertTrue(spec.get("natural_recall"))
                self.assertTrue(spec.get("entity_hints"))
                self.assertFalse(spec.get("reference_unresolved"))
        for q in ("那家呢？", "上次那个怎么样？"):
            spec = build_query(q, {"at":fast.NOW}, [])
            self.assertTrue(spec.get("reference_unresolved"))
            self.assertFalse(spec.get("natural_recall"))

    def test_agenda_paraphrases_preserve_day_and_named_person(self):
        for q in ("请列出我本周的待办，有哪几项？", "明天的计划里有哪几件要我亲自来？",
                  "我搭档明天几点出门？"):
            with self.subTest(q=q):
                spec = build_query(q, {"at":fast.NOW})
                self.assertTrue(spec.get("working_plan_query"))
                self.assertTrue(spec.get("natural_recall"))
                if "明天" in q:
                    self.assertEqual(spec["time_window"]["from_inclusive"][:10], "2026-12-05")

    def test_graph_only_hits_require_a_direct_seed_and_a_visible_strong_edge(self):
        row = network_fixture.DiverseMaterial.row
        rows = [row(self, k, text) for k,text in (("origin","彩绘搪瓷盘"), ("near","绒布盒"),
                ("far","杉木窗架"), ("weak","铜旋钮"), ("risk","芝麻严重过敏"))]
        for item in rows:
            item["bm25"] = 1 if item["memory"]["memory_id"] == "origin" else 0
        rows[-1]["memory"]["high_risk"] = True
        edges = [dict(seed="origin", memory_id=k, hop=hop, weight=weight) for k,hop,weight in
                 (("near",1,.9), ("far",2,.55), ("weak",1,.2), ("risk",1,.95))]
        spec = dict(natural_recall=True, intent="exact", query_text="搪瓷盘")
        hits = fuse(spec, rows, {}, "disabled")
        blend_neighbors(spec, rows, {}, "disabled", hits, edges, fast.NOW)
        self.assertEqual(set(hits), {"origin","near","far"})
        self.assertGreater(hits["origin"]["rrf"], hits["near"]["rrf"])
        self.assertGreater(hits["near"]["rrf"], hits["far"]["rrf"])
        for seed in ({}, {"origin":{"rrf":.5,"bm25":0,"vector_similarity":.2}}):
            blend_neighbors(spec, rows, {}, "disabled", seed, edges, fast.NOW)
            self.assertNotIn("far", seed)

