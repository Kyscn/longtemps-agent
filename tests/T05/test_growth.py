"""Fictional profile-worker replies; no external model or real conversation."""

from copy import deepcopy
import json
import unittest

from persona_memory.persona.growth import habit_review_sources, profile_job, publish_profile
from persona_memory.persona.render import render_profile


AT = "2026-12-01T10:00:00+08:00"
TOPIC = "算法与数据结构"
POSITIVE = ("刚才有手算例子，我就懂了。", "上回先给具体例子，我一下就跟上了。")
TEMPORARY = ("这几天赶时间，今天说短些。", "这几天还是赶时间，今天也简短点。")


class GrowthTest(unittest.TestCase):
    def setUp(self):
        self.s = {"role_id": "fictional-a", "epoch": 0, "at": AT, "evidence": {}, "profiles": {},
                  "policies": {}, "memories": {}, "subconscious": {},
                  "topic_table": {"version": "1", "topics": [{"key": TOPIC, "aliases": []}]}}

    def evidence(self, ref, text, **extra):
        row = {"ref": ref, "text": text, "at": AT, "session_id": "s1", "turn_id": ref,
               "origin": "main", "speaker": "user", "role_id": "fictional-a", **extra}
        self.s["evidence"][ref] = row
        return deepcopy(row)

    def proposal(self, kind, rows, fields):
        job = profile_job(rows, self.s, kind)
        return {"job_id": job["job_id"], "profile_kind": kind, "expected_epoch": job["expected_epoch"],
                "evidence_refs": [r["ref"] for r in rows], "fields": fields}

    def apply(self, changeset):
        self.assertEqual(changeset["expected_epoch"], self.s["epoch"])
        for ch in changeset["changes"]:
            self.s[ch["collection"]][ch["key"]] = ch["value"]
        self.s["epoch"] += bool(changeset["changes"])

    def submit(self, kind, rows, fields):
        proposal = self.proposal(kind, rows, fields)
        before = deepcopy(self.s)
        changeset = publish_profile(proposal, rows, self.s)
        self.assertEqual(before, self.s)
        self.apply(changeset)
        return changeset

    def seed(self, text="我喜欢观察虚构海鸟。", ref="manual-1"):
        row = self.evidence(ref, text, origin="initial")
        fields = {"text": text, "directions": [{"key":"自然观察","strength":0.9,"quote":text}]}
        return self.submit("initial", [row], fields)

    def feedback(self, pair=POSITIVE, short="讲解时先给具体例子。"):
        rows = [self.evidence(f"s1/{i}", t) for i, t in enumerate(pair, 1)]
        return rows, {"text": short, "scope": "habit"}

    def test_positive_pair_growth_changes_only_profile_negative_pair_stays_temporary(self):
        self.seed()
        policy = deepcopy(self.s["policies"])
        baseline = render_profile(self.s, AT)
        rows, fields = self.feedback()
        self.submit("habit", rows, fields)
        self.assertIn(fields["text"], render_profile(self.s, AT)["text"])
        self.assertNotIn(fields["text"], baseline["text"])
        self.assertEqual(policy, self.s["policies"])
        unchanged = self.submit("habit", rows, fields)
        self.assertEqual(unchanged["changes"], [])
        temp = [self.evidence(f"tmp{i}", t) for i, t in enumerate(TEMPORARY)]
        with self.assertRaisesRegex(ValueError, "临时"):
            self.submit("habit", temp, {"text": "用户希望说短些。", "scope":"habit"})

    def test_same_turn_copied_overlap_and_assistant_are_not_independent(self):
        rows, fields = self.feedback()
        for extra in [{"speaker":"assistant"}, {"origin":"egg"}, {"role_id":"foreign"},
                      {"source_kind":"quotation"}, {"derived_from":"s1/1"}, {"writable":False},
                      {"text":POSITIVE[0]}, {"turn_id":"s1/1"}]:
            with self.subTest(extra=extra):
                altered = self.evidence("s1/2", POSITIVE[1], **{k:v for k,v in extra.items() if k != "text"})
                if "text" in extra:
                    altered["text"] = self.s["evidence"]["s1/2"]["text"] = extra["text"]
                with self.assertRaises(ValueError):
                    self.submit("habit", [rows[0], altered], fields)

    def test_habit_preflight_requires_fresh_independent_evidence_of_the_shared_behavior(self):
        first, second = self.feedback()[0]
        fact = self.evidence("s1/3", "排练室有两张桌子。")
        for label, other in [
            ("普通事实", fact),
            ("重复文本", self.evidence("s1/copy", first["text"])),
            ("同一回合", self.evidence("s1/reword", second["text"], turn_id=first["turn_id"])),
            ("转述", self.evidence("s1/report", "她说：“你给具体例子，我就懂了。”")),
        ]:
            with self.subTest(label=label):
                self.assertEqual(habit_review_sources([first, other], self.s, None), [])
        rows = [first, second, fact]
        self.assertEqual(habit_review_sources(rows, self.s, {fact["ref"]}), [])
        self.assertEqual({r["ref"] for r in habit_review_sources(rows, self.s, {second["ref"]})},
                         {first["ref"], second["ref"]})

    def test_enduring_change_requires_three_public_turns_over_two_days(self):
        rows, fields = self.feedback(pair=("你耐心地给手算例子，我就懂了。","上回你耐心地用具体例子，我一下就跟上了。"),
                                     short="讲解时先给具体例子，变得更耐心。")
        with self.assertRaisesRegex(ValueError,"跨日"):
            self.submit("habit",rows,fields)
        rows.append(self.evidence("s1/3","你的例子特别好懂，耐心解释对我很有用。"))
        with self.assertRaisesRegex(ValueError,"跨日"):
            self.submit("habit",rows,fields)
        rows[0]=self.evidence("s1/1","你耐心地给手算例子，我就懂了。",at="2026-11-30T10:00:00+08:00")
        with self.assertRaisesRegex(ValueError,"此特质"):
            self.submit("habit",rows,{**fields,"text":"讲解时变得更勇敢，会给具体例子。"})
        self.submit("habit",rows,fields)

    def test_reply_cannot_promote_replaced_or_unregistered_evidence(self):
        rows, fields = self.feedback()
        job = self.proposal("habit", rows, fields)
        for override in [{"evidence_refs":["fake"]}, {"expected_epoch":4}, {"job_id":"foreign"}]:
            with self.subTest(override=override), self.assertRaises(ValueError):
                publish_profile(dict(job, **override), rows, self.s)
        self.s["evidence"]["s1/1"]["text"] = "以后不要用例子。"
        with self.assertRaises(ValueError):
            publish_profile(job, rows, self.s)
        negative = deepcopy(self.s["evidence"]["s1/1"])
        with self.assertRaises(ValueError):
            self.submit("habit", [negative, rows[1]], fields)

    def test_two_positive_but_unrelated_observations_cannot_form_composite_habit(self):
        first = self.evidence("a", "列出标题，我能更快找到位置。")
        other = self.evidence("b", "把日期标出来很有用。")
        with self.assertRaisesRegex(ValueError, "同一种行为"):
            self.submit("habit", [first,other], {"text":"列出标题并标出日期。","scope":"habit"})
        second = self.evidence("c", "每段列出标题，我看着更清楚。")
        fields = {"text":"每段列出标题。","scope":"habit"}
        self.submit("habit", [first, second], fields)
        self.evidence("d", "我改口了，别再列出标题。")
        with self.assertRaisesRegex(ValueError, "矛盾"):
            self.submit("habit", [first, second], fields)

    def test_handwritten_boundary_and_misattributed_highest_priority(self):
        seed = self.evidence("base","自然观察是最高优先方向，饮食偶尔关注。禁止列出标题。",origin="initial")
        fields = {"text":"自然观察是最高优先方向，饮食偶尔关注。",
                  "directions":[{"key":"饮食","strength":1,"quote":seed["text"]}]}
        with self.assertRaisesRegex(ValueError,"最高优先"):
            self.submit("initial",[seed],fields)
        fields["directions"][0]["strength"] = .2
        self.submit("initial",[seed],fields)
        first = self.evidence("one","列出标题，我能更快找到位置。")
        second = self.evidence("two","列出标题方便回看。")
        with self.assertRaisesRegex(ValueError,"边界"):
            self.submit("habit",[first,second],{"text":"每段列出标题。","scope":"habit"})

    def test_initial_scoring_quotes_maximum_and_foreground_isolation(self):
        changes = self.seed("自然观察是最高优先方向。")
        policy = self.s["policies"]["current"]
        self.assertEqual(policy["directions"], {"自然观察":.9})
        self.assertEqual(policy["direction_sources"]["自然观察"]["ref"], "manual-1")
        self.assertTrue(policy["history_separately_exported"])
        self.assertEqual(changes["evidence_refs"], [])
        row = self.evidence("draft", "我喜欢观察动物。", origin="initial")
        bad = {"text":row["text"], "directions":[{"key":"动物","strength":1, "quote":row["text"]}]}
        with self.assertRaisesRegex(ValueError, "最高优先"):
            self.submit("initial", [row], bad)
        bad["directions"][0].update(strength=.6, quote="打字游戏")
        with self.assertRaisesRegex(ValueError, "引文"):
            self.submit("initial", [row], bad)
        text = "我整理例子时习惯按来源分类。"
        reflection = self.evidence("note", text, speaker="worker", origin="worker", confirmed=True)
        self.submit("subconscious", [reflection], {"text":"整理例子时按来源分类。"})
        self.assertEqual(self.s["subconscious"]["current"]["source_refs"], ["note"])
        self.assertEqual(policy, self.s["policies"]["current"])
        self.assertNotIn("来源分类", render_profile(self.s, AT)["text"])
        rows, _ = self.feedback()
        worker_request = json.dumps(profile_job(rows,self.s,"habit")["messages"],ensure_ascii=False)
        self.assertNotIn("来源分类", worker_request)
        self.s["evidence"]["note"]["confirmed"] = False
        with self.assertRaisesRegex(ValueError, "未经确认"):
            self.submit("subconscious", [reflection], {"text":"按来源分类。"})

    def test_standing_rules_require_applicable_memory_and_registered_public_topic(self):
        row = self.evidence("s1/24", "以后讲算法时先举例，直到我改口。")
        self.s["memories"]["rule-a"] = {"role_id":"fictional-a","revision":1,"status":"current",
            "storage":"active","kind":"agreement","agreement_mode":"standing","topics":[TOPIC],
            "source":{"session_id":"s1","user_event_seq":24},"body":"讲算法时先举例。"}
        fields = {"text":"讲算法时先举例。","scope":"topic","topics":[TOPIC],"memory_ids":["rule-a"]}
        self.submit("standing", [row], fields)
        public = render_profile(self.s, AT)
        self.assertIn(TOPIC, public["rule_topics"])
        self.assertNotIn("红黑树", json.dumps(public, ensure_ascii=False))
        for invalid in [{"topics":["红黑树"]},{"scope":"every_turn","topics":[]},{"memory_ids":["fake"]}]:
            with self.subTest(invalid=invalid), self.assertRaises(ValueError):
                self.submit("standing", [row], dict(fields, **invalid))
        self.s["memories"]["rule-a"]["agreement_mode"] = "ordinary"
        with self.assertRaises(ValueError):
            self.submit("standing", [row], fields)

    def test_global_standing_with_index_topics_and_date_window(self):
        row = self.evidence("s1/foo","从现在起每次都称呼我小湖。")
        memory = {"role_id":"fictional-a","revision":1,"status":"current","storage":"active",
                  "kind":"agreement","agreement_mode":"standing","scope":"global","topics":["称呼"],
                  "valid_from":"2026-12-01","valid_to":"2026-12-02","evidence_refs":[row["ref"]]}
        self.s["memories"]["name"] = memory
        fields = {"text":"称呼用户小湖。","scope":"every_turn","memory_ids":["name"]}
        self.submit("standing",[row],fields)
        self.assertIn("小湖", render_profile(self.s, AT)["text"])
        self.s["at"] = "2026-12-03T00:00:00+08:00"
        with self.assertRaisesRegex(ValueError, "未生效"):
            self.submit("standing",[row],fields)

    def test_rollback_filters_withdrawn_evidence_and_keeps_current_handwriting(self):
        self.seed()
        rows, fields = self.feedback()
        self.submit("habit", rows, fields)
        before = deepcopy(self.s["profiles"]["current"])
        self.s["profiles"]["current"].update(entries=[], revoked_entry_ids=[before["entries"][0]["entry_id"]])
        proposal = {"profile_kind":"rollback", "op_id":"undo-history", "expected_epoch": self.s["epoch"],
                    "version":before["version"]}
        self.apply(publish_profile(proposal, [], self.s))
        self.assertFalse(self.s["profiles"]["current"]["entries"])
        self.assertNotIn(fields["text"], render_profile(self.s, AT)["text"])
        with self.assertRaises(ValueError):
            self.submit("habit", rows, dict(fields, text="给用户具体例子。"))

    def test_pending_policy_reconciles_new_evidence_and_withdrawals_at_switch(self):
        self.seed()
        self.s["memories"]["old"] = {"memory_id":"old","revision":3,"status":"current"}
        self.seed("优先观察海鸟。", "manual-2")
        version = self.s["policies"]["pending"]["policy_version"]
        self.assertEqual(self.s["policies"]["current"]["policy_version"],"v0001")
        self.s["memories"]["old"].update(status="revoked", revision=4)
        self.s["memories"]["new"] = {"memory_id":"new","status":"current","revision":1,"kind":"fact"}
        self.s["epoch"] += 1
        proposal = {"profile_kind":"activate_policy", "op_id":"switch", "expected_epoch":self.s["epoch"],
                    "version":version}
        score = dict(raw=40,display=40,tier="P2",base=40,affinity=.4,
                     effective_half_life=365,archive_candidate=False)
        row = {"revision":1,"score":score,"trait_matches":{"自然观察":.5}}
        self.s["recalculation"] = {"policy_version":version,"complete":True,
                                  "expected_epoch":self.s["epoch"]-1,"rows":{"old":row}}
        with self.assertRaisesRegex(ValueError,"当前版本"):
            publish_profile(proposal, [], self.s)
        self.s["recalculation"]["expected_epoch"] = self.s["epoch"]
        with self.assertRaisesRegex(ValueError,"不全"):
            publish_profile(proposal, [], self.s)
        self.s["recalculation"]["rows"] = {"new":row}
        changeset = publish_profile(proposal, [], self.s)
        self.apply(changeset)
        self.assertEqual(self.s["memories"]["old"]["revision"], 4)
        self.assertEqual(self.s["memories"]["new"]["policy_version"], version)
        self.assertEqual(self.s["profiles"]["current"]["initial_ref"],"manual-2")
        self.assertTrue(self.s["policies"]["pending"]["retired"])
        proposal.update(profile_kind="rollback_policy",version="v0001",op_id="rollback",
                        expected_epoch=self.s["epoch"])
        self.apply(publish_profile(proposal, [], self.s))
        self.assertEqual(self.s["policies"]["pending"]["restored_from"], "v0001")
        self.assertEqual(self.s["policies"]["current"]["policy_version"], version)

    def test_new_direction_requires_matches_for_active_and_archived_current_records(self):
        from persona_memory.policy.api import score

        self.seed()
        for key, storage, status in (("lake", "active", "current"), ("cafe", "archived", "current"),
                                     ("old", "active", "revoked")):
            self.s["memories"][key] = {"memory_id": key, "revision": 1, "kind": "event", "importance": .4,
                                       "storage": storage, "status": status, "policy_version": "v0001",
                                       "first_user_evidence_at": AT, "trait_matches": {"自然观察": .5}}
        old_record = deepcopy(self.s["memories"]["old"])
        hand = self.evidence("manual-replacement", "经常关注虚构城镇的饮食细节。", origin="initial")
        self.submit("initial", [hand], {"text": hand["text"], "directions": [
            {"key": "饮食细节", "strength": .6, "quote": hand["text"]}]})
        pending = self.s["policies"]["pending"]
        version = pending["policy_version"]
        rows = {}
        for key, match in (("lake", 0), ("cafe", 1)):
            memory = self.s["memories"][key]
            matches = {"饮食细节": match}
            rows[key] = {"revision": memory["revision"], "trait_matches": matches,
                         "score": score(dict(memory, trait_matches=matches), pending, AT)}
        self.s["recalculation"] = {"complete": True, "policy_version": version,
                                   "expected_epoch": self.s["epoch"], "rows": rows}
        proposal = {"profile_kind": "activate_policy", "op_id": "switch-direction",
                    "expected_epoch": self.s["epoch"], "version": version}
        for key in rows:
            with self.subTest(missing=key):
                matches = rows[key]["trait_matches"]
                rows[key]["trait_matches"] = {}
                with self.assertRaisesRegex(ValueError, "新增方向"):
                    publish_profile(proposal, [], self.s)
                self.assertEqual(self.s["policies"]["current"]["policy_version"], "v0001")
                rows[key]["trait_matches"] = matches
        self.apply(publish_profile(proposal, [], self.s))
        self.assertEqual(self.s["policies"]["current"]["policy_version"], version)
        for key in rows:
            self.assertEqual(self.s["memories"][key]["trait_matches"], rows[key]["trait_matches"])
            self.assertEqual(self.s["memories"][key]["policy_version"], version)
        self.assertEqual(self.s["memories"]["cafe"]["storage"], "archived")
        self.assertEqual(self.s["memories"]["old"], old_record)

    def test_real_sqlite_profile_jobs_commit_and_replay(self):
        from persona_memory.persona.common import Plan
        from persona_memory.store.api import open_store

        ctx = {"role_id":"fictional-a","origin":"worker"}
        with open_store(":memory:") as store:
            def reload_snapshot():
                self.s.update(store.role_snapshot(ctx))
                self.s["evidence"] = store.records(ctx, "evidence")
                self.s["memories"] = store.records(ctx, "memories")

            def submit_to_store(kind, rows, fields):
                proposal = self.proposal(kind, rows, fields)
                changeset = publish_profile(proposal, rows, self.s)
                receipt = store.commit(ctx, changeset)
                self.assertEqual(store.commit(ctx, changeset), receipt)
                reload_snapshot()
                return receipt

            reload_snapshot()
            hand = self.evidence("manual","自然观察是我最关注的方向。",origin="initial")
            result = submit_to_store("initial",[hand],{"text":hand["text"],"directions":[
                {"key":"自然观察","strength":1,"quote":hand["text"]}]})
            self.assertEqual(result["epoch"],1)
            rows, fields = self.feedback()
            reload_snapshot()
            plan = Plan(self.s, "record-feedback")
            for row in rows:
                plan.put("evidence", row["ref"], row, export=False)
            store.commit(ctx, plan.finish())
            reload_snapshot()
            result = submit_to_store("habit", rows, fields)
            self.assertEqual(result["epoch"],3)
            self.assertEqual(len(result["export_job_ids"]),2)
            self.assertEqual(self.s["profiles"]["current"]["version"], "p0002")
            self.assertIn(fields["text"], render_profile(self.s, AT)["text"])


if __name__ == "__main__":
    unittest.main()
