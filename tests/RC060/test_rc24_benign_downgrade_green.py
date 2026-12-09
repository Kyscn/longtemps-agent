"""Exercise the downgrade boundary through real worker commits and lifecycle transitions."""
from datetime import timedelta
import unittest

from persona_memory.app.common import change, stable_id
from persona_memory.app.demo import creation
from persona_memory.app.jobs import apply_graylist
from persona_memory.consolidation import graylist
from persona_memory.retrieval.selection import _effective
import test_rc22_graylist_and_regression as rc22


class DowngradeBoundary(unittest.TestCase):
    def setUp(self):
        self.case = rc22.C2Tests()
        self.addCleanup(self.case.doCleanups)
        self.case.setUp()
        self.story = self.case.s

    def commit(self, words, *, kind="fact", attrs=(), session="origin", action="create",
               target=None, edge=None, **fields):
        ref, _ = self.case.speak(words, session=session)
        row = creation(ref, words, kind, words, attrs, **fields)
        if action != "create":
            row.update(action=action, target_id=target["memory_id"], expected_revision=target["revision"])
        if edge:
            row["links"] = [dict(edge_type=edge, target_id=target["memory_id"], target_revision=target["revision"])]
        job = self.story.job("extract", source_session_id=session)
        before = self.case.metric("validator_downgrades")
        result = self.story.complete(job, {"proposals":[row]})
        self.assertEqual(result["rejected_proposals"], 0)
        audit = self.case.store.records(self.case.ctx(), "batches")["audit-" + job["job_id"]]["validated"]
        accepted, = audit["proposals"]
        notes = [(d["field"], d["reason"]) for d in audit.get("downgrades", ())]
        self.assertEqual(result["validator_downgrades"], len(notes))
        self.assertEqual(self.case.metric("validator_downgrades"), before + len(notes))
        mid = (stable_id("m", self.case.ctx()["role_id"], accepted["proposal_id"])
               if accepted["action"] == "create" else accepted["target_id"])
        return self.case.fetch(mid), notes

    def advance(self, days):
        self.story.at += timedelta(days=days)
        self.story.rpc("maintenance.run", self.story.worker, {"reason":"manual"})

    def assert_stays_green(self, card):
        for when in (0, 60):
            if when:
                self.advance(when)
            current = self.case.fetch(card["memory_id"])
            self.assertEqual(graylist.state(current), "green")
            self.assertNotIn("graylist", current)
            self.assertTrue(_effective(current, self.story.at))
        self.assertEqual(self.case.metric("graylist_ttl_expired"), 0)

    def test_stripped_clock_survives_sixty_days(self):
        card, notes = self.commit("我把布袋放在抽屉里", event_time=self.story.at.isoformat())
        self.assertEqual(notes, [("event_time","non_plan_event_time_dropped")])
        self.assertIsNone(card.get("event_time"))
        self.assert_stays_green(card)

    def test_unspecified_clock_and_unwitnessed_date(self):
        words = "我对花生油严重过敏"
        card, notes = self.commit(words, entry_role="plan", plan_state="active", canonical_text=words,
                                  event_date="2026-12-11", importance=1)
        self.assertEqual(notes, [("plan","unspecified_clock"), ("plan_or_date","time_not_established")])
        self.assertEqual(graylist.consequence(card), "high")
        self.assertIn(card["memory_id"], self.case.hot())
        self.assert_stays_green(card)

    def test_polarity_still_medium_and_expires(self):
        card, notes = self.commit("我不喜欢条纹布", attrs=[("user","preference","条纹布")])
        self.assertEqual(notes, [("attributes","polarity_not_established")])
        g = card["graylist"]
        self.assertEqual((g["state"],g["reason"],g["consequence_tier"]),
                         ("yellow","validator_downgrade:attributes","medium"))
        self.assertNotIn(card["memory_id"], self.case.hot())
        self.advance(15)
        self.assertEqual(graylist.state(self.case.fetch(card["memory_id"])), "expired")
        self.assertEqual(self.case.metric("graylist_ttl_expired"), 1)

    def test_mixed_downgrades_pick_polarity_and_keep_order_in_audit(self):
        card, notes = self.commit("我不喜欢条纹布", attrs=[("user","preference","条纹布")],
                                  event_time=self.story.at.isoformat())
        self.assertEqual(notes, [("event_time","non_plan_event_time_dropped"), ("attributes","polarity_not_established")])
        g = card["graylist"]
        self.assertEqual((g["state"],g["reason"],g["consequence_tier"]),
                         ("yellow","validator_downgrade:attributes","medium"))
        self.assertNotIn(card["memory_id"], self.case.hot())

    def test_retained_target_and_links(self):
        old, _ = self.commit("我把布袋放在抽屉里")
        for words, action, edge, field in [
            ("我把布袋放进手提箱", "merge", None, "target"),
            ("我把布袋挂在椅背上", "create", "ELABORATES", "links"),
        ]:
            with self.subTest(field=field):
                card, notes = self.commit(words, action=action, target=old, edge=edge, event_date="2026-12-11")
                self.assertIn((field,"retained_as_independent_create"), notes)
                self.assertEqual(card["graylist"]["reason"], "validator_downgrade:"+field)
                self.assertEqual(graylist.state(card), "yellow")
                self.assertNotIn(card["memory_id"], self.case.hot())

    def test_unsupported_supersedes(self):
        old, _ = self.commit("我把陶碗放在橱柜里")
        card, notes = self.commit("阳台上晾着棉被", target=old, edge="SUPERSEDES")
        self.assertIn(("links.SUPERSEDES","target_or_change_unproven"), notes)
        self.assertEqual(card["graylist"]["reason"], "validator_downgrade:links.SUPERSEDES")
        self.assertEqual(graylist.state(card), "yellow")
        self.assertNotIn(card["memory_id"], self.case.hot())

    def test_unknown_pairs_fail_closed(self):
        c = self.case.ctx()
        mid = stable_id("m", c["role_id"], "test")
        for field, reason in [("future_field","new_rule"), ("event_time","new_rule"),
                              ("future_field","non_plan_event_time_dropped")]:
            with self.subTest(field=field, reason=reason):
                card = {"memory_id":mid, "status":"current", "kind":"fact"}
                item = dict(action="create", proposal_id="test", evidence_refs=["ref"],
                            downgrades=[dict(field=field,reason=reason)])
                snap = {"memories":{}, "evidence":{"ref":{"session_id":"origin"}}}
                changes = [change("memories", mid, card)]
                apply_graylist(c, snap, [item], changes, [])
                self.assertEqual(graylist.state(card), "yellow")
                self.assertEqual(card["graylist"]["reason"], "validator_downgrade:"+field)

    def test_independent_merges_with_cleaned_clock_promote(self):
        words = "我把卷尺挂在衣柜侧面"
        card, _ = self.commit(words, kind_status="provisional", kind_candidates=["fact","event"])
        for i in range(3):
            prior = card["graylist"]["log_odds"]
            card, notes = self.commit(words, action="merge", target=card, session=f"visit-{i}",
                                      kind_status="resolved", event_time=self.story.at.isoformat())
            self.assertEqual(notes, [("event_time","non_plan_event_time_dropped")])
            self.assertGreater(card["graylist"]["log_odds"], prior)
        self.assertEqual(graylist.state(card), "green")
        self.assertIn(card["memory_id"], self.case.hot())

    def test_cleaned_clock_preserves_provisional_and_conflict(self):
        card, _ = self.commit("我把丝线放在壁架上", kind_status="provisional", kind_candidates=["fact","event"],
                              event_time=self.story.at.isoformat())
        self.assertEqual((graylist.state(card),card["graylist"]["reason"]), ("yellow","provisional"))
        old, _ = self.commit("我偏好蓝色书皮", kind="preference", attrs=[("user","cover_preference","蓝色")])
        card, notes = self.commit("我偏好绿色书皮", kind="preference", attrs=[("user","cover_preference","绿色")],
                                  event_time=self.story.at.isoformat())
        self.assertEqual(notes, [("event_time","non_plan_event_time_dropped")])
        self.assertEqual((graylist.state(card),card["graylist"]["reason"]), ("yellow","slot_conflict"))
        self.assertIn(old["memory_id"], card["graylist"]["conflict_targets"])
