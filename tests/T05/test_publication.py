"""Exercise the T05 boundary with real local SQLite, scoring and six-area exports."""
from copy import deepcopy
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from persona_memory.persona.api import plan_action, profile_job, publish_profile, render_profile
from persona_memory.persona.common import Plan
from persona_memory.persona.render import entry_key, stage_profile
from persona_memory.policy.api import plan_archive, score
from persona_memory.retrieval.api import select
from persona_memory.store.api import open_store
from persona_memory.workspaces.api import publish, read_initial


NOW = "2026-12-01T10:00:00+08:00"
ROLE = "fiction-cedar"
TOPIC = "算法与数据结构"
TABLE = json.loads((Path(__file__).resolve().parents[2] / "persona_memory" /
                    "retrieval" / "topics.json").read_text(encoding="utf-8"))


def user(ref, text):
    session, turn = ref.split("/")
    return {"role_id": ROLE, "user_id": "demo", "session_id": session, "turn_id": turn,
            "ref": ref, "at": NOW, "origin": "main", "speaker": "user", "text": text}


def snapshot(store, ctx):
    return {**store.role_snapshot(ctx), "at": NOW, "ctx": ctx,
            "evidence": store.records(ctx, "evidence"), "memories": store.records(ctx, "memories"),
            "topic_table": TABLE}


def worker_reply(kind, evidence, view, fields):
    job = profile_job(evidence, view, kind)
    reply = {"job_id": job["job_id"], "expected_epoch": job["expected_epoch"], "profile_kind": kind,
             "fields": fields, "evidence_refs": [e["ref"] for e in evidence]}
    return publish_profile(reply, evidence, view)


def drain(store, root):
    for job in store.lease_exports(ROLE, 100):
        receipt = publish(job, store.snapshot_for_export(job), root)
        if receipt["result"] == "conflict":
            raise AssertionError(f"unexpected export conflict for {job['object_id']}")
        store.ack_export(receipt)


def nickname_replay(root):
    """Return shareable inputs and control results; the backing files are temporary."""
    db = Path(root) / "memory.sqlite3"
    role_root = Path(root) / "角色资料" / ROLE
    manual = role_root / "人设/初始设定/初始人设.md"
    read_initial(root, ROLE)
    manual.write_text("讲解耐心。以后叫我小松。", encoding="utf-8")
    initial = read_initial(root, ROLE)
    manuscript = dict(user("manual/1", initial["text"]), origin="initial",
                      source_hash=initial["source_hash"])
    nickname = user("main/1", "以后叫我小松。")
    algorithm = user("main/2", "以后讲算法时先举例，直到我改口。")
    withdrawal = user("main/3", "以后别再用小松这个昵称。")
    later = user("new/1", "今天继续学习吧。")
    with open_store(db) as store:
        view = snapshot(store, nickname)
        view["evidence"][manuscript["ref"]] = manuscript
        initial_change = worker_reply("initial", [manuscript], view,
                                      {"text": manuscript["text"], "directions": []})
        store.commit(nickname, initial_change)
        view = snapshot(store, nickname)
        seed = Plan(view, "seed-demo")
        for row in (nickname, algorithm, withdrawal):
            seed.put("evidence", row["ref"], row)
        base = {"kind": "agreement", "kind_status": "resolved", "status": "current", "storage": "active",
                "agreement_mode": "standing", "confirmations_after_creation": 0,
                "pinned": False, "importance": .8, "trait_matches": {}, "first_user_evidence_at": NOW}
        for mid, row, body, keys, attrs in [
            ("nickname", nickname, "称呼用户为小松。", [], [{"subject":"user", "key":"nickname",
               "value":"小松","polarity":"affirmed","evidence":nickname["ref"]}]),
            ("algorithm", algorithm, "讲算法先举例。", [TOPIC], []),
        ]:
            mem = dict(base, memory_id=mid, body=body, topics=keys, applicable_topics=keys,
                       attributes=attrs, source_refs=[row["ref"]], rule_action=body,
                       policy_version=view["policies"]["current"]["policy_version"])
            mem["score"] = score(mem, view["policies"]["current"], NOW)
            seed.put("memories", mid, mem)
        store.commit(nickname, seed.finish([nickname["ref"], algorithm["ref"]]))
        view = snapshot(store, nickname)
        store.commit(nickname, worker_reply("standing", [nickname], view, {
            "text":"称呼用户为小松。","scope":"every_turn","memory_ids":["nickname"]}))
        drain(store, root)
        view = snapshot(store, withdrawal)
        before = render_profile(view, NOW)
        delayed = worker_reply("standing", [nickname], view, {
            "text":"小松是用户的称呼。","scope":"every_turn","memory_ids":["nickname"]})
        action = {"op_id":"withdraw-name","action":"revoke","user_event_ref":withdrawal["ref"],
                  "target_hint":{"key":"nickname"}}
        changeset = plan_action(action, view, NOW)["changeset"]
        receipt = store.commit(withdrawal, changeset)
        duplicate = store.commit(withdrawal, changeset)
        after = render_profile(snapshot(store, later), NOW)
        try:
            store.commit(withdrawal, delayed)
        except ValueError as exc:
            late_result = exc.code
        else:
            raise AssertionError("delayed profile task committed")
        # Interrupt T06 after replacing a file, before cleaning and acknowledging its job.
        def interrupt(stage):
            if stage == "after_replace":
                raise InterruptedError("fictional shutdown")
        with patch("persona_memory.workspaces.api._checkpoint", interrupt):
            try:
                drain(store, root)
            except InterruptedError:
                pass
            else:
                raise AssertionError("export fault did not run")
    with open_store(db) as restarted:
        drain(restarted, root)
        again = render_profile(snapshot(restarted, later), NOW)
        assert again == after
        assert restarted.commit(withdrawal, changeset) == receipt == duplicate
        final_profile = (role_root / "人设/当前版本/短人设.md").read_text(encoding="utf-8")
        assert "小松" not in final_profile and "讲解耐心" in final_profile
        assert not list((role_root / "长期记忆").rglob("nickname.md"))
        assert len(list((role_root / "长期记忆").rglob("algorithm.md"))) == 1
        assert manual.read_text(encoding="utf-8") == initial["text"]
        history = [p.name for p in sorted((role_root / "人设/版本记录").glob("*.md"))]
        assert history == ["p0001.md", "p0002.md", "p0003.md"]
    return {"user_event":withdrawal, "action":action, "before":before, "changeset":changeset,
            "committed_epoch":receipt["epoch"], "after":after, "delayed_job_result":late_result,
            "history_files":history}


class PublicationTest(unittest.TestCase):
    def test_identity_stays_visible_when_every_turn_rules_compete_for_space(self):
        quote = "星灯 · 船模师"
        text = "长篇设定。" * 90 + "\n" + quote
        source = user("s/1","以后每轮说话简洁一些。")
        rule = {"scope":"every_turn","source_refs":["s/1"],"text":"说话时请先简单解释情况。"}
        head = {"initial_ref":"verified","initial_text":text,"identity_quote":quote,"entries":[rule]}
        view = {"role_id":ROLE,"profiles":{"current":head},"evidence":{"s/1":source},
                "profile_budget":len(quote.encode("utf8")) + 2}
        result = render_profile(view, NOW, with_identity=True)
        self.assertEqual(result["text"], quote)
        self.assertTrue(result["roleplay_active"])
        for blocked in ({"revoked_refs":["verified"]}, {"suppressed_initial_clauses":{"verified":[quote]}}):
            stripped = render_profile({**view,"profiles":{"current":{**head,**blocked}}}, NOW)
            self.assertNotIn(quote,stripped["text"])

    def test_short_projection_keeps_late_identity_and_voice_from_a_published_profile(self):
        setting = "".join(f"第{i}座塔楼每天响三次钟。" for i in range(30))
        identity, voice = "我叫沈棠，是山上的钟表匠。", "说话慢，喜欢用钟声打比方。"
        head = {"initial_ref":"initial/1", "initial_text":setting + identity + voice}
        view = {"role_id":ROLE, "profiles":{"current":head}}
        rendered = render_profile(view, NOW, with_identity=True)
        self.assertTrue(rendered["roleplay_active"])
        self.assertIn(identity, rendered["text"])
        self.assertIn(voice, rendered["text"])
        self.assertLessEqual(len(rendered["text"].encode("utf-8")), 400)
        for blocked in ({"revoked_refs":["initial/1"]}, {"status":"historical"}, {"initial_ref":None}):
            with self.subTest(blocked=blocked):
                result = render_profile({**view, "profiles":{"current":{**head, **blocked}}}, NOW, with_identity=True)
                self.assertFalse(result["roleplay_active"])
                self.assertEqual(result["text"], "")

    def test_manual_restore_keeps_its_seventh_day_protection(self):
        event = user("main/9", "恢复松桥面馆的记忆。")
        old = {"role_id":ROLE, "memory_id":"restored", "status":"current", "revision":3,
               "kind":"event", "storage":"archived", "entities":["松桥面馆"], "body":"在松桥面馆用餐。",
               "importance":.2, "trait_matches":{}, "first_user_evidence_at":"2025-03-01T10:00:00+08:00",
               "confirmations_after_creation":0}
        view = {"ctx":event, "role_id":ROLE, "epoch":3, "evidence":{event["ref"]:event},
                "memories":{"restored":old}}
        op = {"op_id":"unarchive", "action":"restore", "user_event_ref":event["ref"]}
        cs = plan_action(op, view, NOW)["changeset"]
        restored = next(x["value"] for x in cs["changes"] if x["collection"] == "memories")
        other = dict(old, memory_id="pinned", storage="active", pinned=True)
        policy = {"high_water":1, "low_water":0}
        rows = [other, restored]
        self.assertEqual(plan_archive(rows, policy, "2026-12-08T10:00:00+08:00")["move_ids"], [])
        self.assertEqual(plan_archive(rows, policy, "2026-12-08T10:00:00.000001+08:00")["move_ids"],
                         ["restored"])
        self.assertEqual(restored["confirmations_after_creation"], 0)

    def test_published_topic_leaves_a_slot_for_the_rule(self):
        e = user("main/1", "以后讲算法先举例，直到我改口。")
        m = {"role_id":ROLE, "memory_id":"algo", "revision":1, "status":"current", "storage":"active",
             "kind":"agreement", "agreement_mode":"standing", "topics":[TOPIC], "rule_action":"讲解时先举例。",
             "body":"讲解时先举例。", "importance":.6, "first_user_evidence_at":NOW, "source_refs":[e["ref"]]}
        view = {"role_id":ROLE, "epoch":1, "ctx":e, "topic_table":TABLE, "memories":{"algo":m},
                "evidence":{e["ref"]:e}}
        profile = render_profile(view, NOW)
        self.assertEqual(profile, {"text":"", "covered":[], "rule_topics":[TOPIC]})
        package = select({"intent":"standing_rule","topics":profile["rule_topics"]}, [],
                         [{"memory":m,"score":score(m,{},NOW)}], profile["covered"],
                         {"max_items":4,"max_tokens":600},
                         {**e,"at":NOW,"scope":"active","mode":"main","phase":"tool"})
        self.assertEqual([r["text"] for r in package["public_items"]], ["讲解时先举例。"])

    def test_nickname_revoke_survives_export_interruption_and_restart(self):
        with TemporaryDirectory() as root:
            result = nickname_replay(root)
        self.assertIn("小松", result["before"]["text"])
        self.assertNotIn("小松", result["after"]["text"])
        self.assertEqual(result["after"]["rule_topics"], [TOPIC])
        self.assertEqual(result["after"]["covered"], [])
        self.assertEqual(result["delayed_job_result"], "conflict")

    def test_budget_topic_novelty_and_field_coverage(self):
        source = user("main/2", "以后叫我小松。")
        entry = {"text":"叫我小松。","scope":"every_turn","source_refs":["main/2"],
                 "memory_ids":["nick"]}
        row = {"status":"current","storage":"active","kind":"agreement","agreement_mode":"standing",
               "revision":2,"attributes":[{"key":"nickname","value":"小松","evidence":"main/2",
                                            "polarity":"affirmed"}],"body":"在天星港学习，叫我小松。"}
        catalog_rule = dict(row, body="讲算法先举例。", applicable_topics=[TOPIC])
        view = {"role_id":ROLE,"epoch":5, "ctx":source, "evidence":{"main/2":source},"topic_table":TABLE,
                "memories":{"nick":row,"algo":catalog_rule},
                "profiles":{"current":{"revision":1,"entries":[entry,deepcopy(entry)],"initial_ref":"draft",
                                       "initial_text":"我喜欢阅读。" * 120}}}
        head = stage_profile(Plan(view, "draft"), view, view["profiles"]["current"], NOW)
        self.assertTrue(head["initial_truncated"])
        self.assertEqual(head["text"].count(entry["text"]), 1)
        self.assertEqual(head["covered"], [{"memory_id":"nick","revision":2,"fields":["action","nickname"]}])
        self.assertEqual(head["rule_topics"], [TOPIC])
        self.assertNotIn("红黑树", json.dumps(head["rule_topics"], ensure_ascii=False))
        self.assertLessEqual(len((head["text"] + "\n" + json.dumps(head["rule_topics"],
                              ensure_ascii=False)).encode()), 400)
        self.assertEqual(render_profile({**view, "profile_budget":0}, NOW),
                         {"text":"","rule_topics":[],"covered":[]})
        self.assertTrue(entry_key(entry).startswith("legacy-"))

    def test_hidden_source_cannot_leave_a_public_trigger_or_a_habits_file(self):
        a, b = user("s/1", "例子有帮助。"), user("s/2", "手算例子很清楚。")
        e = {"entry_id":"h","scope":"habit","source_refs":[a["ref"],b["ref"]],
             "text":"先给出例子。","memory_ids":[]}
        m = {"kind":"agreement","status":"current","storage":"active","agreement_mode":"standing",
             "topics":[TOPIC],"source_refs":[b["ref"]]}
        view = {"role_id":ROLE,"epoch":2,"profiles":{"current":{"entries":[e],"revision":1}},
                "evidence":{a["ref"]:a,b["ref"]:dict(b,status="revoked")},"memories":{"m":m},
                "topic_table":TABLE}
        head = stage_profile(Plan(view, "regenerate"), view, view["profiles"]["current"], NOW)
        self.assertEqual((head["text"],head["rule_topics"],head["habits"]), ("",[],[]))


if __name__ == "__main__":
    unittest.main()
