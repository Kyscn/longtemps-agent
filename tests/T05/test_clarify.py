"""Synthetic events only; a small transaction stand-in simulates process restarts."""
from copy import deepcopy
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from persona_memory.persona.clarify import offer_clarification, plan_clarification


START = "2026-12-01T10:00:00+08:00"
DISPLAY = "2026-12-01T10:01:00+08:00"
REPLY = "2026-12-01T10:02:00+08:00"
EXPIRY = "2026-12-08T10:00:00+08:00"


def user(snapshot, ref, text, at, session="s1", turn="t1", **fields):
    ctx = dict(role_id="role-fiction", user_id="reader", session_id=session, turn_id=turn, origin="main")
    snapshot["ctx"] = ctx
    snapshot["evidence"][ref] = dict(ctx, ref=ref, speaker="user", text=text, at=at, **fields)


def apply(snapshot, plan):
    cs = plan["changeset"]
    assert cs and cs["expected_epoch"] == snapshot["epoch"]
    for condition in cs["preconditions"]:
        current = snapshot[condition["collection"]].get(condition["key"])
        assert (current or {}).get("revision") == condition["revision"]
    for change in cs["changes"]:
        snapshot[change["collection"]][change["key"]] = deepcopy(change["value"])
    snapshot["epoch"] += 1


class ClarificationTests(unittest.TestCase):
    def setUp(self):
        self.snap = {"role_id": "role-fiction", "epoch": 0, "evidence": {}, "visible_events": {},
                     "clarifications": {}, "memories": {}, "profiles": {}, "migrations": {},
                     "policies": {}, "bindings": {}, "topic_table": {"version": "1", "topics": []}}
        user(self.snap, "s1/1", "把那个记牢。", START)
        for key, body in [("ma", "镜湖木亭"), ("mb", "雾溪石桥")]:
            self.snap["memories"][key] = {
                "role_id": self.snap["role_id"], "memory_id": key, "revision": 1,
                "status": "current", "body": body, "kind": "event", "storage": "active",
                "pinned": False, "confirmations_after_creation": 0,
                "first_user_evidence_at": START, "last_reconfirmed_at": None,
                "last_manual_restore_at": None, "topics": [], "entities": [body],
                "attributes": [], "source": {"session_id": "s0", "turn": 1, "user_event_seq": 2},
            }

    def action(self, name, at, **fields):
        return plan_clarification(dict(action="clarification_" + name, op_id="op-" + name, **fields),
                                  self.snap, at)

    def register(self, requested="pin", ref="s1/1"):
        plan = self.action("register", START, requested_action=requested, candidate_ids=["ma", "mb"],
                           user_event_ref=ref)
        apply(self.snap, plan)
        return plan["changeset"]["changes"][0]["key"]

    def display_event(self, question, qref, ref="s1/visible"):
        self.snap["visible_events"][ref] = dict(self.snap["ctx"], ref=ref, speaker="assistant",
                                                text=question, at=DISPLAY, visible=True, question_ref=qref)

    def ask(self):
        offer = offer_clarification(self.snap, DISPLAY)
        self.display_event(offer["question"], offer["question_ref"])
        plan = self.action("presented", DISPLAY, question_ref=offer["question_ref"],
                           visible_event_ref="s1/visible")
        apply(self.snap, plan)
        return offer["question_ref"]

    def reply(self, text="我指的是雾溪那座石桥。", **fields):
        user(self.snap, "s1/reply", text, REPLY, turn="t2", reply_to="s1/visible", **fields)

    def resolution(self, qref, target="mb", revision=1):
        self.snap["clarification_resolution"] = {
            "action": "resolve", "proposal_id": "p-fiction", "fields": {"clarification_id": qref},
            "target_id": target, "expected_revision": revision, "evidence_refs": ["s1/reply"],
            "quotes": [{"ref": "s1/reply", "quote": self.snap["evidence"]["s1/reply"]["text"]}],
        }

    def test_interrupted_offer_restart_and_real_receipt(self):
        key = self.register()
        before = deepcopy(self.snap)
        offer = offer_clarification(self.snap, START)
        self.assertEqual(set(offer), {"question", "question_ref"})
        self.assertFalse(any(v in str(offer) for v in ("雾溪", "ma", "mb", "candidate", "revision")))
        self.assertEqual(before, self.snap)
        self.snap = json.loads(json.dumps(self.snap))  # restart after offer, before display
        self.assertEqual(offer, offer_clarification(self.snap, START))
        with self.assertRaises(ValueError):
            self.action("presented", DISPLAY, question_ref=key, visible_event_ref="s1/not-displayed")
        self.display_event(offer["question"], key)
        for changed in ({"visible": False}, {"question_ref": "q-other"}, {"turn_id": "t3"},
                        {"text": "没有问句"}, {"role_id": "role-other"}, {"user_id": "another-user"}):
            event = self.snap["visible_events"]["s1/visible"]
            self.snap["visible_events"]["s1/visible"] = dict(event, **changed)
            with self.assertRaises(ValueError):
                self.action("presented", DISPLAY, question_ref=key, visible_event_ref="s1/visible")
            self.snap["visible_events"]["s1/visible"] = event
        receipt = self.action("presented", DISPLAY, question_ref=key, visible_event_ref="s1/visible")
        apply(self.snap, receipt)
        self.assertEqual(self.snap["clarifications"][key]["status"], "asked")
        self.snap = json.loads(json.dumps(self.snap))  # restart after commit, before acknowledging
        repeated = self.action("presented", DISPLAY, question_ref=key, visible_event_ref="s1/visible")
        self.assertEqual(repeated["state"], "noop")
        self.assertIsNone(offer_clarification(self.snap, DISPLAY))
        self.reply()
        self.assertIsNone(offer_clarification(self.snap, REPLY))

    def test_skip_only_bound_reply_and_expire_seven_days(self):
        key = self.register()
        self.assertEqual(self.action("expire", "2026-12-08T09:59:59+08:00", question_ref=key)["state"], "noop")
        self.assertIsNone(offer_clarification(self.snap, EXPIRY))
        expired = self.action("expire", EXPIRY, question_ref=key)
        self.assertEqual(expired["changeset"]["changes"][0]["value"]["status"], "expired")
        self.ask()
        self.reply("这次先跳过吧。")
        skip = self.action("skip", REPLY, question_ref=key, user_event_ref="s1/reply")
        apply(self.snap, skip)
        self.assertEqual(self.snap["clarifications"][key]["status"], "skipped")
        self.assertEqual(len(skip["changeset"]["changes"]), 1)
        self.assertEqual(self.action("skip", REPLY, question_ref=key, user_event_ref="s1/reply")["state"], "noop")

    def test_unshown_question_cannot_receive_an_answer(self):
        key = self.register()
        self.reply("我说的是雾溪石桥。")
        self.resolution(key)
        with self.assertRaisesRegex(ValueError, "displayed question"):
            self.action("answer", REPLY, question_ref=key, user_event_ref="s1/reply",
                        target_id="mb", expected_revision=1)
        self.assertEqual(self.snap["clarifications"][key]["status"], "pending")

    def test_reply_needs_user_role_session_event_and_candidate_revision(self):
        key = self.register()
        self.ask()
        self.reply()
        params = dict(question_ref=key, user_event_ref="s1/reply", target_id="mb", expected_revision=1)
        with self.assertRaisesRegex(ValueError, "bound resolution"):
            self.action("answer", REPLY, **params)
        self.resolution(key)
        for changes in ({"origin": "egg"}, {"role_id": "other"}, {"session_id": "s2"},
                        {"reply_to": "another-visible-event"}, {"user_id": "another-user"},
                        {"turn_id": "t1"}, {"speaker": "assistant"}, {"writable": False},
                        {"completed": False}, {"derived_from": "s0/1"}, {"quoted_ref": "s0/2"}):
            original = self.snap["evidence"]["s1/reply"]
            self.snap["evidence"]["s1/reply"] = dict(original, **changes)
            with self.assertRaises(ValueError):
                self.action("answer", REPLY, **params)
            self.snap["evidence"]["s1/reply"] = original
        for changes in ({"target_id": "does-not-exist"}, {"expected_revision": 2}):
            with self.assertRaises(ValueError):
                self.action("answer", REPLY, **dict(params, **changes))
        self.snap["memories"]["mb"]["revision"] += 1
        self.resolution(key, revision=2)
        with self.assertRaises(ValueError):
            self.action("answer", REPLY, **dict(params, expected_revision=2))
        self.assertEqual(self.snap["clarifications"][key]["status"], "asked")

    def test_clarified_pin_and_closure_share_one_commit(self):
        key = self.register()
        self.ask()
        self.reply()
        self.resolution(key)
        params = dict(question_ref=key, user_event_ref="s1/reply", target_id="mb", expected_revision=1)
        result = self.action("answer", REPLY, **params)
        self.assertEqual(result["changeset"]["expected_epoch"], 2)
        self.assertCountEqual(result["changeset"]["evidence_refs"], ["s1/1", "s1/reply"])
        apply(self.snap, result)
        memory = self.snap["memories"]["mb"]
        self.assertTrue(memory["pinned"])
        self.assertEqual(memory["confirmations_after_creation"], 0)
        self.assertEqual(self.snap["clarifications"][key]["status"], "answered")
        self.assertEqual(self.action("answer", REPLY, **params)["state"], "noop")

    def test_selecting_target_of_confirm_does_not_add_confirmation(self):
        user(self.snap, "s1/1", "我想确认一下刚才那件事。", START)
        key = self.register(requested="confirm")
        self.ask()
        self.reply()
        self.resolution(key)
        plan = self.action("answer", REPLY, question_ref=key, user_event_ref="s1/reply",
                           target_id="mb", expected_revision=1, reconfirm=True)
        self.assertEqual([c["collection"] for c in plan["changeset"]["changes"]], ["clarifications"])
        apply(self.snap, plan)
        self.assertEqual(self.snap["memories"]["mb"]["confirmations_after_creation"], 0)

    def test_one_question_per_turn_and_one_automatic_display_per_item(self):
        user(self.snap, "s1/1", "把那个记牢，再取消另一条的置顶。", START)
        self.register()
        self.register(requested="unpin")
        self.ask()
        self.assertIsNone(offer_clarification(self.snap, DISPLAY))
        user(self.snap, "s1/t2", "说起今天的事情。", REPLY, turn="t2")
        pending = offer_clarification(self.snap, REPLY)
        self.assertEqual(self.snap["clarifications"][pending["question_ref"]]["status"], "pending")

    def test_worker_defers_until_next_real_main_turn_of_same_user(self):
        self.snap["ctx"]["origin"] = "worker"
        key = self.register()
        self.assertIsNone(offer_clarification(self.snap, START))
        self.snap["ctx"]["origin"] = "main"
        self.assertIsNone(offer_clarification(self.snap, START))
        user(self.snap, "s2/1", "今天继续聊聊。", REPLY, session="s2", turn="turn-new")
        self.snap["ctx"]["origin"] = "egg"
        self.assertIsNone(offer_clarification(self.snap, REPLY))
        self.snap["ctx"]["origin"] = "main"
        self.snap["ctx"]["user_id"] = "different-user"
        self.assertIsNone(offer_clarification(self.snap, REPLY))
        self.snap["ctx"]["user_id"] = "reader"
        self.assertEqual(offer_clarification(self.snap, REPLY)["question_ref"], key)

    def test_sqlite_restart_and_consolidation_resolve(self):
        from persona_memory.consolidation.api import interpret, prepare
        from persona_memory.persona.actions import plan_memory_action
        from persona_memory.persona.common import Plan
        from persona_memory.policy.api import score
        from persona_memory.store import open_store

        ctx = self.snap["ctx"]
        def read(store, context):
            return {**store.role_snapshot(context), "ctx": context, "visible_events": {},
                    "evidence": store.records(context, "evidence"), "memories": store.records(context, "memories")}

        with TemporaryDirectory() as directory:
            path = Path(directory) / "fiction.sqlite3"
            with open_store(path) as store:
                seed = Plan(store.role_snapshot(ctx), "op-seed")
                seed.put("evidence", "s1/1", self.snap["evidence"]["s1/1"], export=False)
                for key, row in self.snap["memories"].items():
                    memory = dict(row, importance=0.4)
                    memory["score"] = score(memory, {}, START)
                    seed.put("memories", key, memory)
                store.commit(ctx, seed.finish())
                pending = plan_memory_action({"action": "pin", "user_event_ref": "s1/1", "op_id": "pending"},
                                             read(store, ctx), START)
                store.commit(ctx, pending["changeset"])
                offer = offer_clarification(read(store, ctx), START)

            with open_store(path) as store:
                self.snap = read(store, ctx)
                self.assertEqual(offer_clarification(self.snap, DISPLAY), offer)
                key = offer["question_ref"]
                self.display_event(offer["question"], key)
                shown = self.action("presented", DISPLAY, question_ref=key, visible_event_ref="s1/visible")
                receipt = store.commit(ctx, shown["changeset"])

            with open_store(path) as store:
                self.assertEqual(store.commit(ctx, shown["changeset"]), receipt)
                self.snap = read(store, ctx)
                self.assertIsNone(offer_clarification(self.snap, DISPLAY))
                self.reply(text="我说的是雾溪石桥。")
                reply_ctx = self.snap["ctx"]
                evidence = dict(self.snap["evidence"]["s1/reply"], completed=True)
                append = Plan(read(store, reply_ctx), "op-append-reply")
                append.put("evidence", evidence["ref"], evidence, export=False)
                store.commit(reply_ctx, append.finish())
                self.snap = read(store, reply_ctx)
                batch = {"batch_id": "b-fiction", "role_id": ctx["role_id"], "purpose": "clarify",
                         "expected_epoch": self.snap["epoch"], "clarification": self.snap["clarifications"][key],
                         "writable_turns": [evidence], "overlap_turns": []}
                job = prepare(batch, list(self.snap["memories"].values()), {})
                reply = {"proposals": [{"action": "resolve", "target_id": "mb", "expected_revision": 1,
                                        "fields": {}, "evidence_refs": [evidence["ref"]],
                                        "quotes": [{"ref": evidence["ref"], "quote": evidence["text"]}],
                                        "reason": "用户点明雾溪石桥。"}]}
                self.snap["clarification_resolution"] = interpret(job, reply)["proposals"][0]
                result = self.action("answer", REPLY, question_ref=key, user_event_ref=evidence["ref"],
                                     target_id="mb", expected_revision=1, expected_epoch=job["expected_epoch"])
                changeset = result["changeset"]
                for change in changeset["changes"]:
                    if change["collection"] == "memories":
                        change["value"]["score"] = score(change["value"], {}, REPLY)
                closed = store.commit(reply_ctx, changeset)
                self.assertEqual(store.commit(reply_ctx, changeset), closed)
                final = read(store, reply_ctx)
                self.assertEqual(final["clarifications"][key]["status"], "answered")
                self.assertEqual(final["memories"]["mb"]["score"]["raw"], 100)
                self.assertEqual(final["memories"]["mb"]["confirmations_after_creation"], 0)
                self.assertFalse(final["memories"]["ma"]["pinned"])
