"""Synthetic management events. T02 owns commit; this fixture enforces its CAS contract."""
from copy import deepcopy
import json
import unittest

from persona_memory.persona.actions import plan_memory_action
from persona_memory.persona.growth import publish_profile
from persona_memory.persona.render import render_profile


CREATED = "2026-12-01T10:00:00+08:00"
NOW = "2027-01-15T10:00:00+08:00"
LATER = "2027-01-25T10:00:00+08:00"


class SnapshotStore:
    def __init__(self):
        self.snapshot = {
            "role_id": "role-fiction", "epoch": 3, "memories": {}, "profiles": {}, "policies": {},
            "evidence": {}, "migrations": {}, "clarifications": {},
            "topic_table": {"version": "v1", "topics": [{"key": "算法与数据结构", "aliases": []}]},
        }
        self.receipts = {}

    def user(self, text, ref="s7/201", at=NOW):
        ctx = {"role_id": "role-fiction", "session_id": ref.split("/")[0], "turn_id": ref,
               "origin": "main", "user_id": "reader"}
        self.snapshot["ctx"] = ctx
        self.snapshot["evidence"][ref] = dict(ctx, ref=ref, text=text, speaker="user", at=at)

    def commit(self, result):
        cs = result["changeset"]
        key = cs["op_id"]
        content = json.dumps(cs, sort_keys=True, ensure_ascii=False)
        if key in self.receipts:
            if content != self.receipts[key]:
                raise ValueError("operation changed")
            return
        if cs["expected_epoch"] != self.snapshot["epoch"]:
            raise ValueError("stale epoch")
        for cond in cs["preconditions"]:
            old = self.snapshot[cond["collection"]].get(cond["key"], {})
            if old.get("revision") != cond["revision"]:
                raise ValueError("stale revision")
        for change in cs["changes"]:
            self.snapshot[change["collection"]][change["key"]] = deepcopy(change["value"])
        self.receipts[key] = content
        self.snapshot["epoch"] += 1


class ActionTests(unittest.TestCase):
    def setUp(self):
        self.db = SnapshotStore()
        self.snap = self.db.snapshot
        self.db.user("我在松桥面馆吃饭，汤太咸。", "s0/111", CREATED)
        self.snap["memories"]["m"] = {
            "memory_id": "m", "role_id": "role-fiction", "revision": 1, "kind": "event",
            "status": "current", "storage": "archived", "source": {"session_id": "s0", "user_event_seq": 111},
            "attributes": [dict(subject="meal", key="venue_name", value="松桥面馆",
                                evidence="s0/111", polarity="affirmed"),
                           dict(subject="meal", key="taste", value="汤太咸", evidence="s0/111", polarity="affirmed")],
            "entities": ["松桥面馆"], "body": "用户在松桥面馆吃饭，觉得汤太咸。", "topics": ["饮食"],
            "first_user_evidence_at": CREATED, "last_reconfirmed_at": None, "last_manual_restore_at": None,
            "confirmations_after_creation": 0, "pinned": False,
        }

    def action(self, name, text, *, ref="s7/201", at=NOW, op="fictional-op", **rest):
        self.db.user(text, ref, at)
        return self.plan(name, ref, at, op, **rest)

    def plan(self, name, ref="s7/201", at=NOW, op="fictional-op", **rest):
        return plan_memory_action(dict(action=name, user_event_ref=ref, op_id=op, **rest), self.snap, at)

    def test_pin_unpin_without_reconfirmation(self):
        self.db.commit(self.action("pin", "一定记牢松桥面馆那件事。", expected_revision=1))
        row = self.snap["memories"]["m"]
        self.assertTrue(row["pinned"])
        self.assertEqual(row["storage"], "active")
        self.assertIsNone(row["last_manual_restore_at"])
        self.assertEqual(len(self.snap["migrations"]), 1)
        self.db.commit(self.action("unpin", "取消置顶松桥面馆这件事。", ref="s7/202", op="unpin"))
        row = self.snap["memories"]["m"]
        self.assertFalse(row["pinned"])
        self.assertEqual(row["confirmations_after_creation"], 0)
        self.assertIsNone(row["last_reconfirmed_at"])
        self.assertEqual(row["first_user_evidence_at"], CREATED)
        self.assertEqual([e["action"] for e in row["action_history"]], ["pin", "unpin"])
        self.assertEqual(self.action("pin", "一定记牢松桥面馆那件事。", op="retry-pin")["state"], "noop")

    def test_restore_retry_after_time_advances(self):
        result = self.action("restore", "把松桥面馆的回忆恢复回来。")
        self.db.commit(result)
        self.db.commit(result)
        self.assertEqual(self.plan("restore", at=LATER, op="another-id")["state"], "noop")
        row = self.snap["memories"]["m"]
        self.assertEqual(row["last_manual_restore_at"], NOW)
        self.assertEqual(row["memory_id"], "m")
        self.assertEqual(row["confirmations_after_creation"], 0)
        self.assertIsNone(row["last_reconfirmed_at"])
        self.assertEqual(len(self.snap["migrations"]), 1)

    def test_confirm_same_claim_and_replay(self):
        result = self.action("confirm", "就是松桥面馆，那次汤真的太咸。")
        self.db.commit(result)
        self.db.commit(result)
        row = self.snap["memories"]["m"]
        self.assertEqual((row["memory_id"], row["confirmations_after_creation"]), ("m", 1))
        self.assertEqual((row["storage"], row["last_reconfirmed_at"]), ("active", NOW))
        self.assertEqual(self.plan("confirm", op="second-op")["state"], "noop")
        self.snap["evidence"]["alias"] = dict(self.snap["evidence"]["s7/201"], ref="alias")
        self.assertEqual(self.plan("confirm", ref="alias", op="alias-op")["state"], "noop")
        self.assertEqual(self.action("confirm", "我在松桥面馆吃饭，汤太咸。", ref="s0/111", at=CREATED)["state"], "noop")

    def test_mentions_hypotheses_assent_and_pin_are_not_confirmations(self):
        for text in ("嗯。", "就是松桥面馆。", "松桥面馆的汤太咸吗？", "假如松桥面馆的汤太咸。",
                     "松桥面馆的汤不是太咸。", "他说松桥面馆汤太咸。", "置顶松桥面馆汤太咸这件事。"):
            with self.subTest(text=text):
                self.assertEqual(self.action("confirm", text, target_id="m")["state"], "noop")

    def test_only_bound_user_source_is_accepted(self):
        self.db.user("恢复松桥面馆。")
        event = self.snap["evidence"]["s7/201"]
        for patch in ({"role_id": "other"}, {"origin": "egg"}, {"speaker": "assistant"}, {"session_id": "s8"},
                      {"turn_id": "different"}, {"user_id": "other"}, {"writable": False}, {"at": LATER},
                      {"completed": False}, {"derived_from": "s0/111"}, {"quoted_ref": "s0/111"}):
            self.snap["evidence"]["s7/201"] = dict(event, **patch)
            with self.subTest(patch=patch), self.assertRaises(ValueError):
                self.plan("restore")
        self.snap["evidence"]["s7/201"] = event
        self.snap["ctx"]["origin"] = "egg"
        with self.assertRaises(ValueError):
            self.plan("restore")

    def test_claim_correction_clears_old_attributes_and_classification_keeps_clock(self):
        result = self.action("correct", "更正松桥面馆那条，店名其实是杉桥面馆。",
                             fields={"body": "店名其实是杉桥面馆"})
        self.db.commit(result)
        row = self.snap["memories"]["m"]
        self.assertEqual(row["attributes"], [])
        self.assertEqual(row["entities"], [])
        self.assertEqual((row["first_user_evidence_at"], row["confirmations_after_creation"]), (NOW, 0))
        self.assertEqual(row["memory_id"], "m")
        ref = "s8/2"
        self.db.user("更正一下，那是一个事实。", ref, LATER)
        fields = {"kind": "fact", "kind_status": "resolved"}
        self.snap["action_interpretation"] = {
            "action": "correct", "user_event_ref": ref, "target_id": "m", "expected_revision": 2,
            "fields": fields, "quote": "那是一个事实",
        }
        self.db.commit(self.plan("correct", ref, LATER, "classify", fields=fields))
        self.assertEqual(self.snap["memories"]["m"]["kind"], "fact")
        self.assertEqual(self.snap["memories"]["m"]["first_user_evidence_at"], NOW)
        self.assertIsNone(self.snap["memories"]["m"]["last_reconfirmed_at"])

    def test_unsupported_and_injected_corrections_fail(self):
        for fields in ({"pinned": True}, {"body": "没有引用这句话"}, {"status": "current"}):
            with self.subTest(fields=fields), self.assertRaises(ValueError):
                self.action("correct", "更正松桥面馆的记录。", fields=fields)
        self.assertEqual(self.action("pin", "不要置顶松桥面馆。")["state"], "noop")

    def nickname(self):
        self.db.user("以后叫我小松。", "s0/1", CREATED)
        self.snap["memories"]["nickname"] = {
            "memory_id": "nickname", "role_id": "role-fiction", "revision": 1, "status": "current",
            "storage": "active", "body": "称呼用户为小松", "kind": "agreement", "agreement_mode": "standing",
            "attributes": [dict(subject="user", key="nickname", value="小松", polarity="affirmed", evidence="s0/1")],
            "topics": ["算法与数据结构"], "entities": ["小松"], "pinned": True,
            "source": {"ref": "s0/1"}, "first_user_evidence_at": CREATED, "confirmations_after_creation": 0,
        }
        common = {"source_refs": ["s0/1"], "memory_ids": ["nickname"], "topics": ["算法与数据结构"]}
        self.snap["profiles"]["current"] = {
            "revision": 1, "initial_text": "讲解耐心。", "entries": [
                dict(common, entry_id="p1", scope="every_turn", text="用小松称呼用户。"),
                dict(common, entry_id="p2", scope="topic", text="讲解时用昵称。"),
            ],
        }

    def test_immediate_revocation_is_atomic_even_with_an_old_job(self):
        self.nickname()
        old_job = self.action("pin", "置顶松桥面馆那件事。", op="delayed")
        result = self.action("revoke", "以后别再用小松这个昵称。", target_hint={"key": "nickname"})
        cs = result["changeset"]
        ids = {(c["collection"], c["key"]) for c in cs["changes"]}
        self.assertTrue({("memories", "nickname"), ("profiles", "current")} <= ids)
        self.assertEqual(cs["evidence_refs"], ["s7/201"])
        self.assertTrue({("memory", "nickname"), ("profile", "current")} <=
                        {(x["object_kind"], x["object_id"]) for x in cs["export_keys"]})
        self.db.commit(result)
        self.db.user("今天继续。", "new/1", LATER)
        rendered = render_profile(self.snap, LATER)
        self.assertNotIn("小松", rendered["text"])
        self.assertEqual(rendered["rule_topics"], [])
        self.assertEqual(self.snap["memories"]["nickname"]["status"], "revoked")
        with self.assertRaises(ValueError):
            self.db.commit(old_job)
        self.assertEqual(self.action("restore", "恢复小松昵称。", target_id="nickname")["state"], "noop")

    def test_generic_current_nickname_and_contradictory_name(self):
        self.nickname()
        for hint in ("昵称", {"key": "nickname"}, None):
            self.assertEqual(self.action("revoke", "以后别叫我那个昵称。", target_hint=hint)["state"], "ready")
            self.assertEqual(self.action("revoke", "以后别再用小枫这个昵称。", target_hint=hint)["state"], "noop")
        self.snap["memories"]["nickname2"] = dict(self.snap["memories"]["nickname"], memory_id="nickname2")
        ambiguous = self.action("revoke", "以后别叫我那个昵称。", target_id="nickname")
        self.assertEqual(ambiguous["state"], "pending")
        self.assertNotIn("小松", ambiguous["question"])

    def test_epoch_and_revision_conflicts(self):
        with self.assertRaises(ValueError) as exc:
            self.action("pin", "置顶松桥面馆。", expected_epoch=1)
        self.assertEqual(exc.exception.code, "conflict")
        with self.assertRaises(ValueError) as exc:
            self.action("restore", "恢复松桥面馆。", expected_revision=2)
        self.assertEqual(exc.exception.code, "conflict")

    def test_negated_and_mentioned_claims_are_noops(self):
        self.snap["memories"]["m"]["body"] = "在松桥面馆吃饭"
        for text in ("我没在松桥面馆吃饭。", "并非在松桥面馆吃饭。", "比如在松桥面馆吃饭。"):
            self.assertEqual(self.action("confirm", text)["state"], "noop")
        self.nickname()
        for text in ("不要停止使用这个昵称。", "别让你撤回小松这个昵称。", "不要取消小松这个昵称。"):
            self.assertEqual(self.action("revoke", text)["state"], "noop")

    def test_valid_date_bounds_use_the_injected_local_calendar(self):
        row = self.snap["memories"]["m"]
        row.update(valid_from="2027-01-15", valid_to="2027-01-16")
        for at, expected in (("2027-01-14T23:59:59+08:00", "noop"), ("2027-01-15T00:00:00+08:00", "ready"),
                             ("2027-01-16T23:59:59+08:00", "ready"), ("2027-01-17T00:00:00+08:00", "noop")):
            self.assertEqual(self.action("restore", "恢复松桥面馆的记录。", at=at)["state"], expected)

    def test_verified_worker_correction_clears_old_rule_and_legacy_profile(self):
        self.nickname()
        current = self.snap["profiles"]["current"]
        current["version"] = "p0001"
        for entry in current["entries"]:
            del entry["entry_id"]
        self.snap["profiles"]["p0001"] = dict(deepcopy(current), status="historical")
        self.snap["profiles"]["p0001"]["entries"][0]["text"] = "历史称呼小松。"
        rule = self.snap["memories"]["nickname"]
        rule.update(scope="topic", applicable_topics=["算法与数据结构"], rule_action="称呼用户为小松")
        self.db.user("更正一下，昵称是小枫，只在下次联络用。")
        self.snap["ctx"].update(origin="worker", session_id="batch", turn_id="background-task")
        fields = {
            "kind": "agreement", "kind_status": "resolved", "body": "仅在下次联络称呼用户为小枫。",
            "agreement_mode": "ordinary", "topics": [], "entities": ["小枫"], "event_date": None,
            "attributes": [dict(subject="user", key="nickname", value="小枫", polarity="affirmed", evidence="s7/201")],
            "importance": .6, "trait_matches": {},
        }
        self.snap["action_interpretation"] = {"action": "correct", "user_event_ref": "s7/201", "target_id": "nickname",
                                              "expected_revision": 1, "fields": fields, "quote": "昵称是小枫"}
        self.db.commit(self.plan("correct", fields=fields))
        row = self.snap["memories"]["nickname"]
        self.assertEqual(row["body"], fields["body"])
        self.assertFalse({"applicable_topics", "rule_action", "scope"} & row.keys())
        self.assertEqual(row["assertion_revision"], 2)
        self.assertNotIn("小松", render_profile(self.snap, NOW)["text"])
        self.assertFalse(render_profile(self.snap, NOW)["rule_topics"])
        self.snap["at"] = NOW
        cs = publish_profile({"profile_kind": "rollback", "expected_epoch": self.snap["epoch"],
                              "version": "p0001", "op_id": "rollback"}, [], self.snap)
        self.db.commit({"changeset": cs})
        self.assertNotIn("小松", render_profile(self.snap, NOW)["text"])
        self.assertEqual(self.snap["profiles"]["current"]["entries"], [])

    def test_correct_topic_and_reclassify_same_claim_preserve_relevant_fields(self):
        self.nickname()
        self.snap["memories"]["nickname"]["kind_status"] = "provisional"
        self.db.user("更正一下，下次算法讲解时先提问。")
        fields = {"body": "算法讲解先提问。", "kind": "agreement", "kind_status": "resolved",
                  "agreement_mode": "standing", "applicable_topics": ["算法与数据结构"],
                  "rule_action": "先提问", "importance": .8, "trait_matches": {}}
        proof = {"action": "correct", "user_event_ref": "s7/201", "quote": "算法讲解时先提问",
                 "fields": fields, "target_id": "nickname", "expected_revision": 1}
        self.snap["action_interpretation"] = proof
        self.db.commit(self.plan("correct", fields=fields))
        self.assertEqual(self.snap["memories"]["nickname"]["rule_action"], "先提问")
        self.assertEqual(render_profile(self.snap, NOW)["rule_topics"], ["算法与数据结构"])
        self.snap.pop("action_interpretation")
        self.snap["memories"]["m"]["confirmations_after_creation"] = 3
        self.db.user("更正分类，我上次在松桥面馆吃饭，汤太咸，那是一次经历。", "s8/1", LATER)
        old = self.snap["memories"]["m"]
        fields = {k: deepcopy(old[k]) for k in ("kind", "body", "topics", "entities", "attributes")}
        fields.update(kind_status="resolved", agreement_mode=None)
        for a in fields["attributes"]:
            a["evidence"] = "s8/1"
        self.snap["action_interpretation"] = {
            "action": "correct", "user_event_ref": "s8/1", "quote": "那是一次经历", "target_id": "m",
            "expected_revision": 1, "fields": fields}
        self.db.commit(self.plan("correct", "s8/1", LATER, "classify2", fields=fields))
        self.assertEqual(self.snap["memories"]["m"]["confirmations_after_creation"], 3)
        self.assertEqual(self.snap["memories"]["m"]["first_user_evidence_at"], CREATED)

    def test_standalone_derived_habit_can_be_revoked_by_its_entry_id(self):
        self.db.user("那道题先举例我才听懂。", "s1/11", CREATED)
        self.db.user("昨天那个例子让我一下子就理解了。", "s2/15", NOW)
        self.snap["profiles"]["current"] = {
            "revision": 2, "initial_text": "", "entries": [
                dict(entry_id="habit-1", text="先举例再解释。", scope="habit", topics=[], memory_ids=[],
                     source_refs=["s1/11", "s2/15"]),
            ],
        }
        self.db.user("以后不用再先举例再解释。")
        self.db.commit(self.plan("revoke", target_id="habit-1", expected_revision=2))
        current = self.snap["profiles"]["current"]
        self.assertIn("habit-1", current["revoked_entry_ids"])
        self.assertNotIn("先举例", render_profile(self.snap, NOW)["text"])


if __name__ == "__main__":
    unittest.main()
