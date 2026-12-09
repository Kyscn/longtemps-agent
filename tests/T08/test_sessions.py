"""Authorization cases use synthetic events. Run from the 原型 directory."""

import json
import subprocess
import sys
import unittest
from pathlib import Path

from persona_memory.sessions.api import authorize, transition, worker_binding


AT = "2026-12-01T10:00:00+08:00"
TARGET = "s007/124"
OTHER = "s007/205"
FIXTURES = json.loads(
    (Path(__file__).resolve().parents[2] / "tests" / "fixtures" / "shared_acceptance_samples.json")
    .read_text(encoding="utf-8-sig")
)
MAIN = FIXTURES["trusted_context_example"]["session_id"]
ROLE = FIXTURES["trusted_context_example"]["role_id"]

# Every text is in a real user message, but none gives permission to read.
INDIRECT_OR_NEGATED = (
    "朋友说：“再深度回忆一下。”",
    "同桌刚发来一句：继续回忆这件事。",
    "请把「再深度回忆一下」翻译成日语。",
    "继续回忆这件事，是小说里的一句台词。",
    "深度回忆一下，并不是我的要求。",
    "不要深度回忆这件事。",
    "如果我说继续回忆这件事，会发生什么？",
    "我今天路过了一家店。",
)


def identity(n, session=MAIN, origin="main"):
    return dict(
        role_id=ROLE, session_id=session, turn_id=f"{session}/r{n:06}",
        origin=origin, user_event_ref=f"{session}/e{n}",
    )


def event(n, text, intent, target=TARGET, relation="same", session=MAIN, origin="main", **extra):
    return {
        **identity(n, session, origin), "turn_seq": n, "speaker": "user",
        "user_text": text, "intent": intent, "target_event_id": target,
        "relation": relation, **extra,
    }


def recall(n=1, text="继续回忆这件事。", *, continuous=True):
    intent = "recall_continuous" if continuous else "recall_once"
    return transition(None, event(n, text, intent), AT)


def follow(bound, n, question, target=TARGET):
    relation = "ambiguous" if target is None else "same" if target == TARGET else "unrelated"
    return transition(bound, event(n, question, "continue", target, relation), AT)


def read_request(n, target=TARGET):
    return {
        **identity(n), "scope": "archive_scoped", "purpose": "deep_reply",
        "target_event_id": target,
    }


def can_read(bound, n, target=TARGET):
    return authorize(bound, read_request(n, target), AT)["allowed"]


class RecallTests(unittest.TestCase):
    def test_direct_request_can_name_an_entity_in_quotes(self):
        bound = recall(1, "请深度回忆「松桥面馆」那次，那家店老板姓什么？", continuous=False)
        self.assertTrue(can_read(bound, 1))

    def test_direct_recall_with_same_message_question(self):
        bound = recall(1, "请深度回忆一下，那家店叫什么？", continuous=False)
        self.assertTrue(can_read(bound, 1))
        self.assertEqual(bound["remaining_turns"], 0)

    def test_single_turn_grant_expires_on_followup(self):
        bound = recall(1, "再深度回忆一下。", continuous=False)
        self.assertTrue(can_read(bound, 1))
        following = follow(bound, 2, "那家店老板姓什么？")
        self.assertFalse(can_read(following, 2))

    def test_continuous_grant_includes_requesting_turn_and_two_followups(self):
        bound = recall()
        self.assertTrue(can_read(bound, 1))
        for n, question in [(2, "那家店老板姓什么？"), (3, "那家店哪天休息？")]:
            bound = follow(bound, n, question)
            self.assertTrue(can_read(bound, n))
        bound = follow(bound, 4, "那家店几点开门？")
        self.assertFalse(can_read(bound, 4))

    def test_unresolved_question_is_paused_and_consumes_one_turn(self):
        bound = recall()
        bound = follow(bound, 2, "那个呢？", target=None)
        self.assertEqual(bound["state"], "normal")  # T07 continues the public response.
        self.assertTrue(bound["paused"])
        self.assertFalse(can_read(bound, 2))
        bound = follow(bound, 3, "我指的是那家面馆。")
        self.assertTrue(can_read(bound, 3))
        bound = follow(bound, 4, "那家店老板姓什么？")
        self.assertFalse(can_read(bound, 4))

    def test_change_topic_ends_grant_even_after_switching_back(self):
        bound = follow(recall(), 2, "聊聊南岸花市吧。", target=OTHER)
        self.assertFalse(can_read(bound, 2))
        self.assertFalse(can_read(bound, 2, target=OTHER))
        bound = follow(bound, 3, "回到那家店，老板姓什么？")
        self.assertFalse(can_read(bound, 3))

    def test_explicit_topic_change_overrides_a_pronoun_match(self):
        bound = follow(recall(), 2, "换个话题，那家店以外还有什么去处？")
        self.assertIsNone(bound["grant_id"])
        self.assertFalse(can_read(follow(bound, 3, "那家店呢？"), 3))

    def test_quoted_followup_is_not_a_user_request_even_with_same_resolved_target(self):
        for line in ("小岚问：那家店老板姓什么？", "有人发来「那家店老板姓什么？」"):
            with self.subTest(text=line):
                b = follow(recall(), 2, line)
                self.assertTrue(b["paused"])
                self.assertFalse(can_read(b, 2))

    def test_repeating_continuous_command_does_not_restart_the_three_turn_window(self):
        bound = recall()
        for seq in (2, 3):
            bound = follow(bound, seq, "继续回忆这件事。")
            self.assertTrue(can_read(bound, seq))
        self.assertFalse(can_read(follow(bound, 4, "继续回忆这件事。"), 4))

    def test_other_persons_words_and_negations(self):
        for text in INDIRECT_OR_NEGATED:
            with self.subTest(text=text):
                bound = recall(1, text)
                self.assertFalse(can_read(bound, 1))

    def test_ordinary_access_and_closed_archive_have_no_hit_metadata(self):
        bound = transition(None, event(1, "今晚煮什么？", "ordinary", None), AT)
        public = {**identity(1), "scope": "active", "purpose": "main_query"}
        self.assertTrue(authorize(bound, public, AT)["allowed"])
        req = {**read_request(1), "mode": "recall_continuous", "allowed": True,
               "access": {"scope": "archive_scoped", "target_event_id": TARGET}}
        expected = {"allowed": False, "scope": None, "reason": "denied"}
        for target in [TARGET, "unseen-event", None]:
            with self.subTest(target=target):
                self.assertEqual(authorize(bound, {**req, "target_event_id": target}, AT), expected)

    def test_read_requires_all_identity_fields_and_specific_purpose(self):
        bound = recall()
        self.assertTrue(can_read(bound, 1))
        for field, wrong in {
            "role_id": "role-other", "session_id": "s888", "turn_id": "s007/r000000",
            "origin": "egg", "user_event_ref": "s007/e0", "target_event_id": OTHER,
            "purpose": "main_query", "scope": "worker_dedup",
        }.items():
            with self.subTest(field=field):
                request = read_request(1)
                self.assertFalse(authorize(bound, {**request, field: wrong}, AT)["allowed"])
                del request[field]
                self.assertFalse(authorize(bound, request, AT)["allowed"])

    def test_hint_and_unresolved_target_cannot_open_archive(self):
        unbound = event(1, "继续回忆这件事。", "recall_continuous", None, "ambiguous",
                        target_hint=TARGET, mode="recall_continuous")
        bound = transition(None, unbound, AT)
        self.assertFalse(can_read(bound, 1))

    def test_non_user_events_cannot_grant_permission(self):
        for speaker in ("assistant", "tool", "system"):
            with self.subTest(speaker=speaker):
                evt = event(1, "继续回忆这件事。", "recall_continuous", speaker=speaker)
                try:
                    bound = transition(None, evt, AT)
                except ValueError:
                    continue
                self.assertFalse(can_read(bound, 1))

    def test_retry_does_not_renew_or_consume_grant(self):
        initial = event(1, "继续回忆这件事。", "recall_continuous")
        bound = transition(None, initial, AT)
        self.assertEqual(bound["remaining_turns"], FIXTURES["isolation"]["max_continuous_user_turns"] - 1)
        self.assertEqual(transition(bound, initial, AT), bound)
        following = event(2, "那家店老板姓什么？", "continue")
        bound = transition(bound, following, AT)
        self.assertEqual(bound["remaining_turns"], 1)
        self.assertEqual(transition(bound, following, AT), bound)
        self.assertFalse(can_read(bound, 1))

    def test_replayed_earlier_grant_cannot_reopen_after_exit(self):
        opening = event(1, "继续回忆这件事。", "recall_continuous")
        bound = transition(None, opening, AT)
        bound = transition(bound, event(2, "退出深度回忆。", "exit"), AT)
        try:
            replay = transition(bound, opening, AT)
        except ValueError:
            return
        self.assertFalse(can_read(replay, 1))

    def test_skipped_real_user_turn_cannot_implicitly_continue(self):
        try:
            following = follow(recall(), 3, "那家店老板姓什么？")
        except ValueError:
            return
        self.assertFalse(can_read(following, 3))

    def test_same_reference_cannot_be_replayed_in_another_role(self):
        different_role = event(2, "那家店老板姓什么？", "continue", role_id="role-b")
        try:
            bound = transition(recall(), different_role, AT)
        except ValueError:
            return
        self.assertFalse(authorize(bound, {**read_request(2), "role_id": "role-b"}, AT)["allowed"])

    def test_explicit_exit_closes_current_and_later_reads(self):
        bound = transition(recall(), event(2, "退出深度回忆。", "exit"), AT)
        self.assertEqual(bound["state"], "normal")
        self.assertFalse(can_read(bound, 2))
        self.assertFalse(can_read(follow(bound, 3, "那家店老板姓什么？"), 3))

    def test_persisted_grant_does_not_survive_fresh_python_process(self):
        bound = recall()
        self.assertTrue(can_read(bound, 1))
        program = (
            "import json,sys; from persona_memory.sessions.api import authorize; "
            "print(json.dumps(authorize(*json.load(sys.stdin))))"
        )
        result = subprocess.run(
            [sys.executable, "-c", program], check=True, capture_output=True,
            input=json.dumps([bound, read_request(1), AT]), encoding="utf-8",
            cwd=Path(__file__).resolve().parents[2], timeout=15,
        )
        self.assertEqual(json.loads(result.stdout), {"allowed": False, "scope": None, "reason": "denied"})

    def test_new_service_instance_in_same_interpreter_cannot_reuse_grant(self):
        first = event(1, "继续回忆这件事。", "recall_continuous", instance_id="service-A")
        bound = transition(None, first, AT)
        before = {**read_request(1), "instance_id": "service-A"}
        self.assertTrue(authorize(bound, before, AT)["allowed"])
        self.assertFalse(authorize(bound, {**before, "instance_id": "service-B"}, AT)["allowed"])
        replay = transition(bound, {**first, "instance_id": "service-B"}, AT)
        self.assertIsNone(replay["grant_id"])
        self.assertFalse(authorize(replay, {**before, "instance_id": "service-B"}, AT)["allowed"])
        bound = transition(bound, event(2, "那家店老板姓什么？", "continue", instance_id="service-B"), AT)
        self.assertFalse(authorize(bound, {**read_request(2), "instance_id": "service-B"}, AT)["allowed"])


class WorkerTests(unittest.TestCase):
    def test_dedup_grant_ends_at_deadline_and_requires_exact_target_and_job(self):
        deadline = "2026-12-01T10:01:00+08:00"
        job = dict(role_id=ROLE, session_id="worker-w1", origin="worker", turn_id="w1/1",
                   job_id="dedup-01", target_event_id=TARGET, expires_at=deadline)
        bound = worker_binding(job, AT)
        request = {**job, "scope": "worker_dedup", "purpose": "worker_dedup"}
        del request["expires_at"]
        self.assertTrue(authorize(bound, request, AT)["allowed"])
        self.assertFalse(authorize(bound, request, deadline)["allowed"])
        self.assertFalse(authorize(bound, {**request, "job_id": "dedup-02"}, AT)["allowed"])
        self.assertFalse(authorize(bound, {**request, "target_event_id": OTHER}, AT)["allowed"])
        self.assertFalse(authorize(bound, {**request, "purpose": "deep_reply"}, AT)["allowed"])
        self.assertFalse(authorize(bound, {**request, "origin": "main"}, AT)["allowed"])
        self.assertFalse(authorize(recall(), request, AT)["allowed"])


class EggTests(unittest.TestCase):
    def test_restart_resumes_egg_route_with_fresh_turn_but_expires_its_old_recall(self):
        egg_id = "egg-fixture-restart"
        entry = event(1, "进入彩蛋", "enter_egg", None, egg_session_id=egg_id, instance_id="before")
        b = transition(None, entry, AT)
        depth = event(1, "请继续回忆这件事。", "recall_continuous", session=egg_id,
                      origin="egg", instance_id="before")
        b = transition(b, depth, AT)
        req = {**identity(1, egg_id, "egg"), "scope": "archive_scoped", "purpose": "deep_reply",
               "target_event_id": TARGET, "instance_id": "before"}
        self.assertTrue(authorize(b, req, AT)["allowed"])
        next_line = event(2, "那家店老板姓什么？", "continue", session=egg_id,
                          origin="egg", instance_id="after")
        b = transition(json.loads(json.dumps(b)), next_line, AT)
        req.update(identity(2, egg_id, "egg"), instance_id="after")
        self.assertFalse(authorize(b, req, AT)["allowed"])
        self.assertEqual((b["state"], b["egg_session_id"], b["main_session_id"]), ("egg", egg_id, MAIN))
        self.assertTrue(authorize(b, {**req, "scope": "egg", "purpose": "egg_reply"}, AT)["allowed"])

    def test_exit_inside_egg_can_close_only_depth_or_restore_parent(self):
        name = "egg-synthetic"
        entry = event(1, "进入彩蛋。", "enter_egg", None, egg_session_id=name)
        bound = transition(None, entry, AT)
        question = event(1, "继续回忆这件事。", "recall_continuous", session=name, origin="egg")
        bound = transition(bound, question, AT)
        bound = transition(bound, event(2, "退出深度回忆。", "exit", session=name, origin="egg"), AT)
        req = {**read_request(2), **identity(2, name, "egg")}
        self.assertFalse(authorize(bound, req, AT)["allowed"])
        self.assertTrue(authorize(bound, {**req, "scope": "egg", "purpose": "egg_reply"}, AT)["allowed"])
        exit_event = event(2, "退出彩蛋。", "exit", None)
        with self.assertRaises(ValueError):
            transition(bound, {**exit_event, "session_id": "s-unrelated"}, AT)
        returned = transition(bound, exit_event, AT)
        self.assertEqual((returned["state"], returned["session_id"]), ("normal", MAIN))

    def test_bound_egg_needs_its_own_separate_targeted_recall(self):
        name = "egg-synthetic"
        entry = event(1, "进入彩蛋。", "enter_egg", None, egg_session_id=name)
        bound = transition(None, entry, AT)
        question = event(1, "再深度回忆一下。", "recall_once", session=name, origin="egg")
        bound = transition(bound, question, AT)
        private = {**read_request(1), **identity(1, name, "egg")}
        self.assertTrue(authorize(bound, private, AT)["allowed"])
        self.assertFalse(authorize(bound, {**private, "purpose": "egg_reply"}, AT)["allowed"])
        self.assertFalse(authorize(bound, {**private, "target_event_id": OTHER}, AT)["allowed"])
        self.assertFalse(can_read(bound, 1))
        following = event(2, "那家店老板姓什么？", "continue", session=name, origin="egg")
        bound = transition(bound, following, AT)
        self.assertFalse(authorize(bound, {**private, **identity(2, name, "egg")}, AT)["allowed"])

    def test_enter_then_exit_returns_to_original_session(self):
        name = "egg-synthetic"
        entry = event(2, "进入彩蛋。", "enter_egg", None, egg_session_id=name)
        bound = transition(recall(), entry, AT)
        self.assertEqual(bound["state"], "egg")
        self.assertEqual(bound["egg_session_id"], name)
        self.assertEqual(bound["main_session_id"], MAIN)
        self.assertFalse(can_read(bound, 1))
        self.assertFalse(can_read(bound, 2))
        request = {"scope": "egg", "purpose": "egg_reply"}
        self.assertFalse(authorize(bound, {**identity(2), **request}, AT)["allowed"])

        # Each logical session has its own actual user-turn ordinal.
        line = event(1, "银鹿说早安。", "ordinary", None, session=name, origin="egg")
        bound = transition(bound, line, AT)
        own = {**identity(1, name, "egg"), **request}
        self.assertTrue(authorize(bound, own, AT)["allowed"])
        self.assertFalse(authorize(bound, {**own, "session_id": "egg-other"}, AT)["allowed"])
        self.assertFalse(authorize(bound, {**own, "origin": "main"}, AT)["allowed"])
        archive = {**own, "scope": "archive_scoped", "purpose": "deep_reply", "target_event_id": TARGET}
        self.assertFalse(authorize(bound, archive, AT)["allowed"])

        end = event(2, "退出彩蛋。", "exit", None, session=name, origin="egg")
        restored = transition(bound, end, AT)
        self.assertEqual(restored["state"], "normal")
        self.assertEqual(restored["session_id"], MAIN)
        self.assertFalse(authorize(restored, own, AT)["allowed"])
        resumed = transition(restored, event(3, "继续学算法。", "ordinary", None), AT)
        self.assertTrue(authorize(resumed, {**identity(3), "scope": "active", "purpose": "main_query"}, AT)["allowed"])
        self.assertFalse(can_read(resumed, 3))
