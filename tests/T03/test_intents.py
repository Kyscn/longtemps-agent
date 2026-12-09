"""Synthetic statements only. Target choice and evidence strengthening are distinct."""

import unittest

from persona_memory.consolidation.intents import validate_intent


def meal(key, detail, day):
    return {
        "memory_id": key, "revision": 3, "status": "current", "kind": "event",
        "event_date": day, "entities": ["松桥面馆"], "body": f"用户在松桥面馆吃饭，{detail}。",
        "attributes": [
            {"subject": "meal", "key": "venue_name", "value": "松桥面馆", "polarity": "affirmed"},
            {"subject": "meal", "key": "detail", "value": detail, "polarity": "affirmed"},
        ],
    }


SALTY = meal("m1", "汤太咸", "2026-11-24")
UMBRELLA = meal("m2", "忘带雨伞", "2026-11-25")
NICK = {"memory_id": "m3", "revision": 7, "status": "current",
        "body": "用户允许称呼小禾。", "entities": [],
        "attributes": [{"subject": "user", "key": "nickname", "value": "小禾", "polarity": "affirmed"}]}
ROWS = [SALTY, UMBRELLA, NICK]
CLARIFICATION = {"clarification_id": "q1", "candidate_refs": [
    {"memory_id": "m1", "revision": 3}, {"memory_id": "m2", "revision": 3}
]}


def act(action, text, target=SALTY, *, rows=ROWS, fields=None, complete=None, clarification=None):
    return validate_intent(
        action, {} if fields is None else fields, target, rows, {"s22/51": [text]},
        purpose="clarify" if action == "resolve" else "extract", clarification=clarification,
        source_texts={"s22/51": complete if complete is not None else text},
    )


class ProvenanceIntentTests(unittest.TestCase):
    def test_scoped_pending_no_pin(self):
        result = act("pending", "把松桥面馆那个记牢。", None, fields={"requested_action": "pin"})
        self.assertEqual(result, {"requested_action": "pin", "candidate_refs": CLARIFICATION["candidate_refs"],
                                  "candidate_ids": ["m1", "m2"]})
        result = act("pending", "把那个记牢。", None, fields={"requested_action": "pin"})
        self.assertEqual([row["memory_id"] for row in result["candidate_refs"]], ["m1", "m2", "m3"])
        for wrong in ("confirm", "mention", "revoke"):
            with self.subTest(action=wrong), self.assertRaises(ValueError):
                act(wrong, "把松桥面馆那个记牢。")

    def test_pending_must_come_from_requested_operation(self):
        for op, text in (("pin", "不想把那个记牢。"), ("pin", "取消置顶那个。"),
                         ("revoke", "请把那个记牢。"), ("pin", "听说他想把那个记牢。")):
            with self.subTest(text=text), self.assertRaises(ValueError):
                act("pending", text, None, fields={"requested_action": op})
        self.assertEqual(act("pending", "取消置顶那个。", None, fields={"requested_action": "unpin"})["requested_action"], "unpin")

    def test_reaffirmation_requires_assertion_and_detail(self):
        for text in ("就是松桥面馆，那次汤真的太咸。", "我确认汤太咸。", "我上次在松桥面馆吃饭，汤太咸。"):
            self.assertEqual(act("confirm", text), {})
        for text in ("嗯。", "是的。", "就是松桥面馆。", "我不确定汤太咸。", "他说汤确实太咸。", "真的是汤太咸吗？",
                     "汤太咸那次请记牢。", "今天又去松桥面馆，汤确实太咸。", "我确认松桥面馆的汤不是太咸。"):
            with self.subTest(text=text), self.assertRaises(ValueError):
                act("confirm", text)

    def test_cropped_reported_and_conditional_speech(self):
        for full in ("助手说：我确认汤太咸。", "如果我确认汤太咸。", "她刚才说我确认汤太咸。"):
            with self.subTest(full=full), self.assertRaises(ValueError):
                act("confirm", "我确认汤太咸。", complete=full)

    def test_extract_selection_alone_does_not_reaffirm(self):
        for text in ("我指的是汤太咸那次。", "就是汤太咸的那次。", "我选忘带雨伞那回。"):
            with self.subTest(text=text), self.assertRaises(ValueError):
                act("confirm", text, UMBRELLA if "雨伞" in text else SALTY)
        self.assertEqual(act("confirm", "我指的是松桥面馆那次，汤确实太咸。"), {})

    def test_mention_preserves_empty_fields(self):
        self.assertEqual(act("mention", "聊聊松桥面馆忘带雨伞那次。", UMBRELLA), {})

    def test_revoke_must_bind_to_current_version(self):
        for text in ("以后别叫我那个昵称。", "以后别叫我小禾。"):
            self.assertEqual(act("revoke", text, NICK), {})
        for target in (None, {**NICK, "revision": 6}, SALTY):
            with self.subTest(target=target), self.assertRaises(ValueError):
                act("revoke", "以后别叫我那个昵称。", target)
        with self.assertRaises(ValueError):
            act("revoke", "以后别叫我那个昵称。", NICK, rows=[{**NICK, "status": "revoked"}])

    def test_choose_event_without_confirming_or_pinning(self):
        for text, target in (("我是指忘带雨伞的那次。", UMBRELLA), ("我指11月24号那顿。", SALTY),
                             ("不是汤太咸那次，是忘带雨伞那回。", UMBRELLA)):
            with self.subTest(text=text):
                result = act("resolve", text, target, rows=ROWS[:2], clarification=CLARIFICATION)
                self.assertEqual(result, {"clarification_id": "q1"})
        for text in ("松桥面馆的那次。", "第二个。", "m1", "松桥面馆吃饭。", "我喜欢画画。", "那个。", "不是汤太咸那次。",
                     "汤太咸或忘带雨伞那次。", "跳过汤太咸那件事。"):
            with self.subTest(text=text), self.assertRaises(ValueError):
                act("resolve", text, SALTY, rows=ROWS[:2], clarification=CLARIFICATION)

    def test_selection_is_bound_to_clarification_candidates(self):
        with self.assertRaises(ValueError):
            act("resolve", "忘带雨伞那次。", UMBRELLA, rows=ROWS, clarification=CLARIFICATION)
        with self.assertRaises(ValueError):
            act("resolve", "忘带雨伞那次。", UMBRELLA, rows=ROWS[:2], clarification=None)
        with self.assertRaises(ValueError):
            act("resolve", "忘带雨伞那次。", UMBRELLA, rows=ROWS[:2],
                clarification=CLARIFICATION, fields={"confirmations_after_creation": 1})
        with self.assertRaises(ValueError):
            validate_intent("confirm", {}, UMBRELLA, ROWS[:2], {"s/4": ["我确认忘带雨伞。"]},
                            purpose="clarify", clarification=CLARIFICATION)


if __name__ == "__main__":
    unittest.main()
