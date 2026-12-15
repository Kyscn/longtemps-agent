"""Offline contracts for writer grounding and topic-scoped count evidence."""
from hashlib import sha256
import json
import unittest

from persona_memory.ledger import (
    EXTRACT_JSON_SCHEMA, Evidence, LedgerStore, RawSpanInput, StageManager, build_extraction_messages,
)
from persona_memory.ledger.disclosure import ReadFrame
from test_m2_stage_manager_and_spec import claim


class MinimalClosure(unittest.TestCase):
    def setUp(self):
        self.ledger = LedgerStore(":memory:")
        self.addCleanup(self.ledger.close)
        self.time = 1735689600

    def put(self, turn, quote, value, domain, kind, **fields):
        self.time += 86400
        event = claim(quote, value, domain, "activity", modality=kind, **fields)
        span = RawSpanInput(turn, "session", quote, self.time, turn)
        ids = self.ledger.ingest_span("r", span, [event], enqueue_async=False,audience_context="private",local_judgment="ok")
        self.assertEqual(ids, (turn + ".0",))
        return ids[0]

    def ask(self, query, **kwargs):
        return StageManager(self.ledger).prepare_recall(
            "r", query, self.time, self.time, session_id="session", force_recall=True, **{"audience_context":"private","local_judgment":"ok",**kwargs})

    def rows(self):
        with self.ledger._transaction() as db:
            return {r[0]: tuple(r[1:]) for r in db.execute(
                "SELECT event_id,slot_key,epistemic FROM v2_bitemporal_events")}

    def test_grounding_scope_and_model_uncertainty(self):
        for domain, slot in [("media_event", "event.attendance"), ("travel_trip", "trip.visit"),
                             ("purchase_tool", "purchase.item")]:
            eid = self.put(domain, "我周末去了那里", "normalized", domain, "occurred")
            self.assertEqual(self.rows()[eid], (slot, "asserted"))
        for modality in ("plan", "commitment"):
            eid = self.put(modality, "周末准备过去", "normalized", "residence", modality)
            self.assertEqual(self.rows()[eid][1], "asserted")
        eid = self.put("unsure", "可能去了那里", "normalized", "travel_trip", "occurred", epistemic="uncertain")
        self.assertEqual(self.rows()[eid][1], "uncertain")

    def test_overlays_and_corrects_still_require_grounded_values(self):
        old = self.put("old", "我住青园", "青园", "residence", "state")
        other = self.put("other", "我住松园", "松园", "residence", "state")
        for turn, domain, mode in [("echo", "residence", "state"), ("set", "diet", "preference")]:
            self.put(turn, "我同意", "echo-value", domain, mode)
        good = self.put("trip", "我游览山谷", "山谷", "travel_trip", "occurred")
        self.put("correct", "我更正一下", "echo-value", "travel_trip", "occurred",
                 evidence=(Evidence(good, "corrects"),), update_intent="correct")
        states = self.rows()
        self.assertEqual((states["echo.0"], states["set.0"], states["correct.0"]),
                         (("residence.primary", "uncertain"), ("diet.pref", "uncertain"), ("trip.visit", "uncertain")))
        with self.ledger._transaction() as db:
            frame = ReadFrame(db, "r", self.time, self.time,audience_context="private",local_judgment="ok")
            self.assertEqual({e.event_id for e in frame.timeline("residence.primary").conflict.members}, {old, other})
            self.assertEqual({e.event_id for e in frame.current()}, {good})

    def test_private_occurrences_do_not_reach_embedder_or_box(self):
        for i, action in enumerate(("DISABLE", "TOMBSTONE_DELETE", "SILENT_SCOPE")):
            turn = f"p{i}"
            self.put(turn, "我出席了密封展览"+str(i), "normalized", "media_event", "occurred", count_unit=turn)
            opts = {"scope_rule": {"v": 2, "target_topic": "media_event", "forbidden_terms": ["密封展览"]}} if i == 2 else {}
            self.ledger.record_decision("r", action, turn, self.time+1, op_id=action, **opts)
        self.time += 2
        seen = []
        def vectors(texts):
            seen.extend(texts)
            return [[1.] for _ in texts]
        cue = self.ask("How many exhibitions did I attend?", embedder=vectors, allow_zoom=True)
        self.assertFalse(cue.proof_ids)
        self.assertNotIn("密封展览", cue.text + repr(seen))

    def test_exact_and_ranged_topic_counts(self):
        for lang, query, quotes in [
            ("zh", "我去过几次电影节？", ("我参加了第三次电影节", "我参加了第二场电影节", "我参加了科技展")),
            ("en", "How many movie festivals did I attend?", ("I attended a movie festival",
             "I attended another movie festival", "I attended a technology expo"))]:
            for i, quote in enumerate(quotes):
                self.put(lang+str(i), quote, quote, "media_event", "occurred", count_unit=lang+str(i),
                         alias_group_id="unclear" if lang=="zh" and i<2 else None, predicate="attended")
            cue = self.ask(query, lang=lang)
            self.assertEqual(set(cue.proof_ids), {lang+"0.0", lang+"1.0"})
            self.assertIn("Documented count: 2" if lang=="en" else "有去重依据的次数：1–2", cue.text)
            if lang=="zh":
                self.assertIn("自报", cue.text)

    def test_cross_language_semantic_count(self):
        self.put("show", "我出席了双年展", "双年展", "media_event", "occurred", count_unit="ticket")
        self.put("noise", "我参加了阅读会", "阅读会", "media_event", "occurred", count_unit="other")
        def vectors(texts):
            return [[1., 0.] if i==0 or "双年展" in s else [0., 1.] for i,s in enumerate(texts)]
        cue = self.ask("How many biennial exhibitions did I attend?", embedder=vectors, lang="en")
        self.assertEqual(cue.proof_ids, ("show.0",))
        self.assertIn("Documented count: 1", cue.text)

    def test_fallback_returns_dated_records(self):
        self.put("early", "陶艺课先定周五", "陶艺课周五", "education", "plan")
        self.put("later", "陶艺课改到周六", "陶艺课周六", "education", "plan", epistemic="uncertain")
        self.put("unrelated", "体检改到周一", "体检", "health", "plan")
        cue = self.ask("陶艺课前后改过几次时间？")
        self.assertEqual(set(cue.proof_ids), {"early.0", "later.0"})
        for term in ("2025-01-02", "2025-01-03", "周五", "周六"):
            self.assertIn(term, cue.text)
        for term in ("有去重依据的次数", "Documented count", "体检"):
            self.assertNotIn(term, cue.text)

    def test_topic_without_personal_visit_stays_empty(self):
        self.put("media", "看了关于极地探险的纪录片", "极地探险", "media_event", "occurred", count_unit="viewing")
        self.put("film", "I watched a documentary about Antarctica", "Antarctica", "media_event", "plan")
        self.put("third", "朋友阿兰去过极地探险", "极地探险", "travel_trip", "occurred", subject="person:阿兰")
        self.put("meal", "I ate lunch", "lunch", "diet", "occurred", count_unit="lunch")
        for lang, query, empty in [("zh", "我去过几次极地探险？", "目前没有可以确认的记录"),
                                   ("en", "How many times did I visit Antarctica?", "No confirmed record available.")]:
            cue = self.ask(query, lang=lang)
            self.assertEqual((cue.text, cue.proof_ids), (empty, ()))

    def test_duration_returns_evidence_without_counting_occurrences(self):
        self.put("book", "My parcel took four days to arrive", "parcel", "purchase_tool",
                 "occurred", count_unit="delivery")
        cue = self.ask("How many days did it take for my parcel to arrive?", lang="en")
        self.assertEqual(cue.proof_ids, ("book.0",))
        self.assertIn("four days", cue.text)
        self.assertNotIn("Documented count", cue.text)

    def test_prompt_and_wire_schema(self):
        schema = json.dumps(EXTRACT_JSON_SCHEMA, sort_keys=True, separators=(",", ":")).encode()
        self.assertEqual(sha256(schema).hexdigest(), "158d252f41eeb97c1abbe615376b44f19313a53313ac7a44df4ae432ee45be91")
        prompt = build_extraction_messages("hello")[0]["content"]
        for text in ("同语种", "原词短语", "扩大连续 quote", "→ literal", "→ sarcastic"):
            self.assertIn(text, prompt)
        self.assertNotIn("→ hypothetical", prompt)
        self.assertLess(prompt.index("→ literal"), prompt.index("→ sarcastic"))
        for text in ("爱死加班", "修鞋", "Tech Expo", "60bf93ed"):
            self.assertNotIn(text, prompt)

