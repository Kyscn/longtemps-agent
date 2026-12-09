import unittest

from persona_memory.consolidation.fields import validate_fields


POLICY = {
    "directions": {"饮食细节": .6},
    "topic_catalog": {"version": "v1", "topics": [{"key": "饮食", "aliases": []}]},
}
REF = "s007/124"
NOODLE = "我上周二在松桥面馆吃饭，汤太咸。"


def attribute(subject, key, value, polarity="affirmed"):
    return {"subject": subject, "key": key, "value": value, "polarity": polarity, "evidence": REF}


def meal():
    return {
        "kind": "event", "kind_status": "resolved", "body": "用户这次在松桥面馆吃饭，汤太咸。",
        "event_date": "2026-11-24", "topics": ["饮食"], "entities": ["松桥面馆"],
        "attributes": [attribute("meal", "venue_name", "松桥面馆"),
                       attribute("meal", "user_reported_taste", "汤太咸")],
        "importance": .4, "trait_matches": {"饮食细节": 1},
    }


def check(fields, line=NOODLE, *, quote=None, action="create"):
    return validate_fields(fields, quotes={REF: [quote or line]}, source_texts={REF: line},
                           policy=POLICY, action=action)


def claim(kind, text, attrs):
    return {**meal(), "kind": kind, "body": text, "attributes": attrs,
            "topics": [], "entities": [], "event_date": None, "trait_matches": {}}


class MemoryFieldTests(unittest.TestCase):
    def test_shared_noodle_and_output_is_independent(self):
        source = meal()
        result = check(source)
        self.assertEqual(result["importance"], .4)
        self.assertEqual(result["trait_matches"], {"饮食细节": 1})
        self.assertEqual(result["attributes"][0]["value"], "松桥面馆")
        result["attributes"][0]["value"] = "改动"
        self.assertEqual(source, meal())

    def test_service_keys_are_always_rejected(self):
        for action in ("create", "merge", "correct"):
            for key in ("revision", "status", "pinned", "score", "role_id", "last_reconfirmed_at"):
                with self.subTest(action=action, key=key), self.assertRaisesRegex(ValueError, key):
                    check({**meal(), key: 1}, action=action)

    def test_numeric_and_topic_domains(self):
        for key, value in (("importance", .73), ("importance", True), ("importance", float("nan")),
                           ("trait_matches", {"未注册": 1}), ("trait_matches", {"饮食细节": True}),
                           ("trait_matches", {"饮食细节": .7}), ("topics", ["虚构话题"]),
                           ("kind", []), ("entities", "松桥面馆")):
            with self.subTest(key=key, value=value), self.assertRaisesRegex(ValueError, key):
                check({**meal(), key: value})
        self.assertEqual(check({**meal(), "topics": ["未归类"]})["topics"], ["未归类"])

    def test_attribute_ref_value_and_conflicting_polarity(self):
        for key, value in (("subject", ""), ("polarity", "unknown"), ("evidence", "older/99"),
                           ("value", "另一个店名"), ("score", 80)):
            fields = meal()
            fields["attributes"][0][key] = value
            with self.subTest(key=key), self.assertRaisesRegex(ValueError, "attributes"):
                check(fields)
        fields = meal()
        fields["attributes"].append({**fields["attributes"][0], "polarity": "denied"})
        with self.assertRaisesRegex(ValueError, "contradictory"):
            check(fields)

    def test_dish_and_person_are_distinct_subjects(self):
        dish = attribute("dish:current", "flavor", "辣")
        fields = claim("fact", "这道菜带辣", [dish])
        with self.assertRaisesRegex(ValueError, "subject|polarity"):
            check(fields, "我喜欢吃辣。", quote="辣")
        preference = claim("preference", "用户喜欢吃辣", [attribute("user", "preference", "辣")])
        self.assertEqual(check(preference, "我平时喜欢吃辣。")["attributes"][0]["subject"], "user")
        self.assertEqual(check(fields, "这道菜是辣的。")["attributes"][0]["polarity"], "affirmed")
        with self.assertRaisesRegex(ValueError, "polarity"):
            check(fields, "这道菜不辣。", quote="辣")
        mild = claim("fact", "这道菜不辣", [{**dish, "polarity": "denied"}])
        self.assertEqual(check(mild, "这道菜不辣。")["attributes"][0]["polarity"], "denied")
        with self.assertRaisesRegex(ValueError, "longer excerpt"):
            check(mild, "我爱吃辣。那道菜不辣。", quote="辣")

    def test_dates_and_bounds(self):
        for key, value in (("event_date", "2026-02-29"), ("event_date", "20261124"),
                           ("valid_to", "2026-12-01T09:00:00")):
            with self.subTest(key=key), self.assertRaisesRegex(ValueError, key):
                check({**meal(), key: value})
        fields = {**meal(), "valid_from": "2026-12-01T01:00:00Z",
                  "valid_to": "2026-12-01T10:00:00+08:00"}
        self.assertEqual(check(fields)["valid_to"], fields["valid_to"])
        with self.assertRaisesRegex(ValueError, "interval"):
            check({**fields, "valid_to": "2026-12-01T07:00:00+08:00"})

    def test_employment_current_closed_ambiguous(self):
        example = attribute("user", "work_location", "杭州")
        current = "我目前在杭州工作，已经三年。"
        past = "2019 到 2022 年我在杭州工作。"
        duration_only = "我在杭州工作了三年。"
        for text, kind in ((current, "fact"), (past, "event")):
            fields = claim(kind, text, [example])
            self.assertEqual(check(fields, text)["kind"], kind)
            fields["kind"] = "event" if kind == "fact" else "fact"
            with self.assertRaisesRegex(ValueError, "kind"):
                check(fields, text)
        fields = {**claim("event", duration_only, [example]), "kind_status": "provisional",
                  "kind_candidates": ["event", "fact"]}
        self.assertEqual(check(fields, duration_only)["event_date"], None)
        with self.assertRaisesRegex(ValueError, "kind"):
            check({**fields, "kind_status": "resolved", "kind_candidates": []}, duration_only)
        with self.assertRaisesRegex(ValueError, "current employment"):
            check({**fields, "attributes": [{**example, "key": "current_workplace"}]}, duration_only)

    def test_one_utterance_independent_claims(self):
        line = "我在松桥面馆吃饭，汤太咸。我平时更喜欢清淡。"
        experience = meal()
        experience["event_date"] = None
        preference = claim("preference", "用户平时更喜欢清淡", [attribute("user", "preference", "清淡")])
        self.assertEqual(check(experience, line, quote="我在松桥面馆吃饭，汤太咸。")["kind"], "event")
        self.assertEqual(check(preference, line, quote="我平时更喜欢清淡。")["kind"], "preference")
        with self.assertRaisesRegex(ValueError, "split"):
            check({**experience, "attributes": experience["attributes"] + preference["attributes"]}, line)

    def test_standing_and_temporary_requests(self):
        text = "以后聊饮食先问口味，直到我改口。"
        fields = {**claim("agreement", text, []), "agreement_mode": "standing",
                  "applicable_topics": ["饮食"], "rule_action": "先问口味"}
        self.assertEqual(check(fields, text)["agreement_mode"], "standing")
        for text in ("这几天聊饮食先问口味。", "仅限今天，聊饮食先问口味。"):
            with self.subTest(text=text), self.assertRaisesRegex(ValueError, "temporary"):
                check(fields, text, quote="先问口味")
        with self.assertRaisesRegex(ValueError, "standing"):
            check({**fields, "agreement_mode": "ordinary"}, text)

    def test_every_turn_nickname_requires_evidence_for_global_scope(self):
        def rule(text):
            return {**claim("agreement", text, [attribute("user", "nickname", "小松")]),
                    "agreement_mode": "standing", "applicable_topics": [], "rule_action": "叫我小松"}

        for line in ("以后每轮都叫我小松。", "今后请叫我小松。"):
            with self.subTest(line=line):
                self.assertEqual(check(rule(line), line)["applicable_topics"], [])
        for line in ("叫我小松。", "仅限今天叫我小松。", "以后聊饮食时叫我小松。", "以后不要叫我小松。"):
            with self.subTest(line=line), self.assertRaises(ValueError):
                check(rule(line), line)
        line = "以后每轮都叫我小松。"
        with self.assertRaisesRegex(ValueError, "applicable_topics"):
            check({**rule(line), "topics": ["饮食"]}, line)

    def test_candidates_are_restricted_and_consistent(self):
        for candidates in ([], ["fact"], ["event"], ["event", "novel"], ["event", "event"]):
            with self.subTest(candidates=candidates), self.assertRaisesRegex(ValueError, "kind_candidates"):
                check({**meal(), "kind_status": "provisional", "kind_candidates": candidates})
