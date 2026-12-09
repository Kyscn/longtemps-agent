import tempfile
import unittest
from pathlib import Path

from persona_memory.app.common import change
from persona_memory.app.demo import Story, context, creation
from persona_memory.retrieval.api import build_query
from persona_memory.retrieval.named_fact import named_fact_query


class CandidateVisibilityTests(unittest.TestCase):
    def setUp(self):
        tmp = self.enterContext(tempfile.TemporaryDirectory())
        self.story = Story(Path(tmp))
        self.service = self.story.service
        self.addCleanup(self.service.close)
        self.ctx = self.service.context(context("request"), "turn.prepare")
        self.at = self.ctx["at"]

    def edit(self, changes):
        worker = self.service.context(self.story.worker, "maintenance.run")
        worker["request_hash"] = "candidate-regression"
        snap = self.service.snapshot(worker)
        self.service.commit(worker, "edit-" + str(snap["epoch"]), snap, changes)

    def learn(self, text, owner, field, value, session):
        self.story.append(context(session), session + "/1", text, "好。")
        self.story.extract(session, [creation(session + "/1", text, "fact", text,
                                   [(owner, field, value)], entities=[owner], topics=["饮食"])])
        return next(m for m in self.service.store.records(self.ctx, "memories").values()
                    if m["body"] == text)

    def test_muted_equal_score_competitors_never_reach_store_rank_or_public_items(self):
        owner = "榉溪饭店"
        source = self.learn("在榉溪饭店选了清汤面。", owner, "主食", "清汤面", "seed")
        spec = build_query(owner + "，还记得吗？", {"entities": [owner]})
        expected, = self.service.store.active_candidates(self.ctx, spec, self.at)
        changes = []
        for i in range(16):
            key = f"early-{i:02}"
            ref = f"mute-event/{i}"
            decoy = {**source, "memory_id": key, "body": f"在榉溪饭店点了干扰餐{i}。",
                     "source": {**source["source"], "ref": ref}}
            changes.extend([change("memories", key, decoy), change("feedback", key, {
                "user_id": self.ctx["user_id"], "mute": True, "target": key if i % 2 else ref})])
        for label, fields in [("expired", {"valid_to": self.at}), ("future", {"valid_from": "2100-01-01"}),
                              ("old", {"status": "superseded"})]:
            changes.append(change("memories", label, {**source, **fields, "memory_id": label}))
        changes.append(change("feedback", "another-user", {
            "user_id": "other", "target": source["memory_id"], "mute": True}))
        self.edit(changes)
        self.assertEqual([expected], self.service.store.active_candidates(self.ctx, spec, self.at))
        prepared = self.story.prepare(self.ctx, "ask", owner + "，还记得吗？")
        reply = self.story.rpc("memory.query", self.ctx, {"user_event_ref": "ask", "query": {"entities": [owner]}})
        self.assertEqual([source["memory_id"]], [m["memory_id"] for m in self.service.last_trace["candidates"]])
        item, = [*prepared["public_items"], *reply["public_items"]]
        self.assertIn("清汤面", item["text"])
        self.assertNotIn("干扰餐", str(reply))

    def test_muted_source_excluded_before_named_owner_disambiguation(self):
        valid = self.learn("紫藤书房这次的取书码是七三。", "紫藤书房", "取书码", "七三", "first")
        muted = self.learn("秋桐书房这次的取书码是九一。", "秋桐书房", "取书码", "九一", "second")
        key = muted["memory_id"]
        muted["source"]["ref"] = "secondary-source"
        spec = named_fact_query(build_query("书房这次的取书码是什么？"))
        self.edit([change("memories", key, muted)])
        self.assertEqual(2, len(self.service.store.named_fact_candidates(self.ctx, spec, self.at)[1]))
        self.edit([change("feedback", "mute-secondary", {"user_id": "local-user", "mute": True,
                                                        "target": "secondary-source"})])
        rows, alternatives = self.service.store.named_fact_candidates(self.ctx, spec, self.at)
        self.assertFalse(alternatives)
        self.assertEqual([valid["memory_id"]], [r["memory"]["memory_id"] for r in rows])

    def test_legacy_speaker_needs_a_linked_event_and_conflicting_metadata_is_unknown(self):
        row = self.learn("在绢松茶馆点了蜜柚茶。", "绢松茶馆", "饮料", "蜜柚茶", "origin")
        legacy = {**row, "memory_id": "no-author", "source": {}}
        legacy.pop("speaker", None)
        self.edit([change("memories", legacy["memory_id"], legacy),
                   change("memories", "unknown", {**legacy, "memory_id": "unknown", "evidence_refs": [],
                                                  "attributes": []}),
                   change("memories", "conflict", {**row, "memory_id": "conflict", "speaker": "assistant",
                                                   "source": {**row["source"], "speaker": "user"}})])
        spec = build_query("绢松茶馆，还记得吗？", {"entities": ["绢松茶馆"]})
        eligible=self.service.store.active_candidates(self.ctx, spec, self.at)
        self.assertNotIn("unknown",[r["memory"]["memory_id"] for r in eligible])
        # The legacy entity projection can expose the explicit unknown speaker.
        # Such an unreferenced row never enters the hybrid scoring corpus.
        spec.pop("natural_recall")
        rows = self.service.store.active_candidates(self.ctx, spec, self.at)
        authors = {r["memory"]["memory_id"]: r["memory"]["source"]["speaker"] for r in rows}
        self.assertEqual(("user", "unknown", "unknown"), (authors["no-author"], authors["unknown"], authors["conflict"]))
        self.assertNotIn("speaker", self.service.store.records(self.ctx, "memories")["no-author"])

    def test_legacy_event_only_source_resolves_its_own_side_of_a_completed_turn(self):
        name = "岩泉茶馆"
        original, reply = "我在岩泉茶馆预留了长桌。", "我可以帮忙列个清单。"
        self.story.append(context("visit"), "visit/u", original, reply)
        template = self.learn("岩泉茶馆这次的桌号是夏竹。", name, "桌号", "夏竹", "shop")
        records = []
        for key, text, reference in (
                ("old-user", original, {"user_event_ref": "visit/u"}),
                ("old-assistant", reply, {"assistant_event_ref": "visit/u-reply"}),
                ("bad-event", original, {"assistant_event_ref": "visit/u-reply"})):
            row = {**template, "memory_id": key, "body": text, "source": {"session_id":"visit", **reference},
                   "evidence_refs": [], "attributes": []}
            row.pop("speaker", None)
            records.append(change("memories", key, row))
        self.edit(records)
        spec = build_query("岩泉茶馆，还记得吗？", {"entities": [name]})
        rows = self.service.store.active_candidates(self.ctx, spec, self.at)
        authors = {r["memory"]["memory_id"]: r["memory"]["source"]["speaker"] for r in rows}
        self.assertEqual(["user", "assistant", "unknown"], [authors[k] for k in ("old-user", "old-assistant", "bad-event")])
