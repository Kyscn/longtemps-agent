"""Fictional recorded replies through the T03 and T05 public entry points."""
import unittest

from persona_memory.consolidation.api import ProposalError, interpret, prepare
from persona_memory.persona.api import offer_clarification, plan_action


ROLE = "bridge-role"
SESSION = "bridge-chat"


def user_turn(number, text, **extra):
    return {"ref": f"{SESSION}/{number}", "turn_id": f"turn-{number}", "session_id": SESSION,
            "role_id": ROLE, "user_id": "fictional-user", "origin": "main", "speaker": "user",
            "completed": True, "at": f"2026-12-01T12:{number:02}:00+08:00", "text": text, **extra}


def old_meal(key, day, detail):
    return {"memory_id": key, "revision": 2, "role_id": ROLE, "status": "current", "storage": "active",
            "kind": "event", "event_date": day, "body": f"用户在松桥面馆吃饭，{detail}。",
            "entities": ["松桥面馆"], "pinned": False, "confirmations_after_creation": 1,
            "last_reconfirmed_at": "2026-11-30T11:00:00+08:00",
            "attributes": [{"subject": "meal", "key": "user_reported_taste", "value": detail,
                            "polarity": "affirmed", "evidence": f"fictional-archive/{key}"}]}


def context(turn, *, origin="main"):
    return {**{k: turn[k] for k in ("role_id", "user_id", "session_id", "turn_id")}, "origin": origin}


def model_proposal(action, turn, fields, target=None):
    return {"proposals": [{"action": action, "target_id": target["memory_id"] if target else None,
                           "expected_revision": target["revision"] if target else None, "fields": fields,
                           "evidence_refs": [turn["ref"]], "quotes": [{"ref": turn["ref"], "quote": turn["text"]}],
                           "reason": "根据用户在主线回合亲口提供的线索。"}]}


class PersonaBridgeTest(unittest.TestCase):
    def apply(self, changeset):
        # Simulate only the transaction boundary. Both business planners above are real.
        self.assertEqual(changeset["expected_epoch"], self.snapshot["epoch"])
        for cond in changeset["preconditions"]:
            current = self.snapshot[cond["collection"]].get(cond["key"], {})
            self.assertEqual(cond["revision"], current.get("revision"))
        for change in changeset["changes"]:
            self.assertEqual(change["operation"], "upsert")
            self.snapshot[change["collection"]][change["key"]] = change["value"]
        self.snapshot["epoch"] += 1

    def test_one_shared_venue_choose_only_salty_meal_via_visible_question(self):
        first = old_meal("meal-a", "2026-11-09", "汤太淡")
        second = old_meal("meal-b", "2026-11-24", "汤太咸")
        memories = {row["memory_id"]: row for row in (first, second)}
        request = user_turn(1, "把松桥面馆那个记牢。")
        self.snapshot = {"role_id": ROLE, "epoch": 3, "memories": memories, "clarifications": {},
                         "evidence": {request["ref"]: request}, "ctx": context(request, origin="worker")}
        batch = {"batch_id": "fixture-extract", "role_id": ROLE, "expected_epoch": 3, "purpose": "extract",
                 "writable_turns": [request], "overlap_turns": []}
        job = prepare(batch, list(memories.values()), {})
        output = model_proposal("pending", request, {"requested_action": "pin"})
        pending, = interpret(job, output)["proposals"]
        self.assertIsNone(pending["target_id"])
        candidates = pending["fields"]["candidate_refs"]
        self.assertEqual({(c["memory_id"], c["revision"]) for c in candidates},
                         {(first["memory_id"], 2), (second["memory_id"], 2)})
        register = {"action": "clarification_register", "op_id": pending["proposal_id"],
                    "expected_epoch": job["expected_epoch"], "user_event_ref": pending["evidence_refs"][0],
                    "candidate_ids": [c["memory_id"] for c in candidates],
                    "requested_action": pending["fields"]["requested_action"]}
        registered = plan_action(register, self.snapshot, request["at"])
        self.assertEqual(registered["state"], "pending")
        self.assertIsNone(registered["question"])
        self.apply(registered["changeset"])
        self.assertFalse(any(m["pinned"] for m in memories.values()))
        prompt_turn = user_turn(2, "接着聊吧。")
        self.snapshot["evidence"][prompt_turn["ref"]] = prompt_turn
        self.snapshot["ctx"] = context(prompt_turn)
        offer = offer_clarification(self.snapshot, prompt_turn["at"])
        question_id = offer["question_ref"]
        self.assertEqual(self.snapshot["clarifications"][question_id]["status"], "pending")
        self.assertNotRegex(offer["question"], "meal-|松桥|汤太咸|汤太淡")
        visible_ref = f"{SESSION}/visible-question"
        presented = {"action": "clarification_presented", "op_id": "fixture-visible",
                     "question_ref": question_id, "visible_event_ref": visible_ref}
        with self.assertRaises(ValueError):
            plan_action(presented, self.snapshot, prompt_turn["at"])
        self.snapshot["visible_events"] = {visible_ref: {**context(prompt_turn), "ref": visible_ref,
            "visible": True, "speaker": "assistant", "at": prompt_turn["at"],
            "question_ref": question_id, "text": offer["question"]}}
        self.apply(plan_action(presented, self.snapshot, prompt_turn["at"])["changeset"])
        asked = self.snapshot["clarifications"][question_id]
        self.assertEqual(asked["status"], "asked")
        self.assertIsNone(offer_clarification(self.snapshot, prompt_turn["at"]))
        answer = user_turn(3, "我是指汤太咸的那次。", reply_to=visible_ref)
        self.snapshot["ctx"] = context(answer, origin="worker")
        self.snapshot["evidence"][answer["ref"]] = answer
        batch = {**batch, "batch_id": "fixture-clarify", "expected_epoch": self.snapshot["epoch"],
                 "purpose": "clarify", "clarification": asked, "writable_turns": [answer]}
        job = prepare(batch, list(memories.values()), {})
        with self.assertRaises(ProposalError):
            interpret(job, model_proposal("resolve", answer, {}, first))
        resolved, = interpret(job, model_proposal("resolve", answer, {}, second))["proposals"]
        self.snapshot["clarification_resolution"] = resolved
        action = {"action": "clarification_answer", "op_id": resolved["proposal_id"],
                  "question_ref": resolved["fields"]["clarification_id"],
                  "target_id": resolved["target_id"], "expected_revision": resolved["expected_revision"],
                  "user_event_ref": resolved["evidence_refs"][0], "expected_epoch": job["expected_epoch"]}
        commit = plan_action(action, self.snapshot, answer["at"])
        self.assertEqual(commit["state"], "ready")
        self.assertCountEqual(commit["changeset"]["evidence_refs"], [request["ref"], answer["ref"]])
        self.assertCountEqual([(c["collection"], c["key"]) for c in commit["changeset"]["changes"]],
                              [("memories", second["memory_id"]), ("clarifications", question_id)])
        self.apply(commit["changeset"])
        self.assertEqual(self.snapshot["clarifications"][question_id]["status"], "answered")
        self.assertFalse(memories["meal-a"]["pinned"])
        self.assertEqual(memories["meal-a"]["revision"], 2)
        self.assertTrue(memories["meal-b"]["pinned"])
        self.assertEqual(memories["meal-b"]["revision"], 3)
        for key in memories:
            self.assertEqual(memories[key]["last_reconfirmed_at"], "2026-11-30T11:00:00+08:00")
            self.assertEqual(memories[key]["confirmations_after_creation"], 1)

    def test_correct_one_of_two_meals_using_validated_t03_fields(self):
        first = old_meal("meal-a", "2026-11-09", "汤太淡")
        second = old_meal("meal-b", "2026-11-24", "汤太咸")
        memories = {row["memory_id"]: row for row in (first, second)}
        turn = user_turn(4, "更正一下，上周二在松桥面馆喝的汤很烫。")
        self.snapshot = {"role_id": ROLE, "epoch": 7, "memories": memories, "profiles": {},
                         "evidence": {turn["ref"]: turn}, "ctx": context(turn)}
        batch = {"batch_id": "fixture-correct", "role_id": ROLE, "expected_epoch": 7, "purpose": "extract",
                 "writable_turns": [turn], "overlap_turns": []}
        fields = {"kind": "event", "body": "用户在松桥面馆喝的汤很烫。", "event_date": "2026-11-24",
                  "topics": ["饮食"], "entities": ["松桥面馆"], "importance": .4, "trait_matches": {},
                  "attributes": [{"subject": "meal", "key": "user_reported_taste", "value": "汤很烫",
                                  "polarity": "affirmed", "evidence": turn["ref"]}]}
        job = prepare(batch, list(memories.values()), {})
        with self.assertRaises(ProposalError):
            interpret(job, model_proposal("correct", turn, fields, first))
        proposal, = interpret(job, model_proposal("correct", turn, fields, second))["proposals"]
        validated = {"action": proposal["action"], "target_id": proposal["target_id"],
                     "user_event_ref": proposal["evidence_refs"][0], "expected_revision": proposal["expected_revision"],
                     "fields": proposal["fields"]}
        self.snapshot["action_interpretation"] = {**validated, "quote": proposal["quotes"][0]["quote"]}
        action = {**validated, "op_id": proposal["proposal_id"], "expected_epoch": job["expected_epoch"]}
        result = plan_action(action, self.snapshot, turn["at"])
        self.assertEqual(result["state"], "ready")
        self.apply(result["changeset"])
        self.assertEqual(set(memories), {"meal-a", "meal-b"})
        self.assertEqual(memories["meal-a"]["revision"], 2)
        self.assertEqual(memories["meal-a"]["attributes"][0]["value"], "汤太淡")
        self.assertEqual(memories["meal-b"]["revision"], 3)
        self.assertEqual(memories["meal-b"]["memory_id"], "meal-b")
        self.assertEqual(memories["meal-b"]["body"], fields["body"])
        self.assertEqual(memories["meal-b"]["attributes"], fields["attributes"])
        self.assertEqual(memories["meal-b"]["source_refs"], [turn["ref"]])
        self.assertEqual(memories["meal-b"]["importance"], .4)
        self.assertEqual(memories["meal-b"]["trait_matches"], {})
