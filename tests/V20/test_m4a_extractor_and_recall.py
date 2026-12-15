"""Offline wire-to-ledger and read-only cue integration with synthetic data."""
from contextlib import closing
import json
from pathlib import Path
import sqlite3
import tempfile
import unittest
from unittest.mock import patch

from persona_memory.ledger import (EXTRACT_JSON_SCHEMA, LedgerStore, RawSpanInput, StageManager,
    build_extraction_messages, ingest_extracted_turn, parse_extraction_payload)
from persona_memory.app.service import Service
from dataclasses import replace
from persona_memory.ledger.disclosure import ReadFrame
from persona_memory.ledger.migrate_v1 import migrate_db, rollback_db
from persona_memory.ledger.registry import DOMAINS, VALUE_TYPES
from persona_memory.ledger.rpc import dispatch
from test_m3a_interfaces import populate


def entry(quote, value, **extra):
    return {**dict(quote=quote, predicate_class="residence", value_type="place", modality="state",
                   polarity="affirm", epistemic="asserted", stance="literal", predicate="", value_key=value,
                   value_text=value, entity_key=value, time_surface="", count_unit=None), **extra}


def wire(*claims):
    return dict(claims=list(claims), skipped_reason="")


class Contract(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.path = Path(self.tmp.name)/"fixture.db"
        self.ledger = LedgerStore(self.path)
        self.addCleanup(self.ledger.close)
        self.tick = 100

    def add(self, *items, speaker="user", text=None):
        self.tick += 10
        raw = RawSpanInput(str(self.tick), "session", text or "。".join(i["quote"] for i in items),
                           self.tick, "op"+str(self.tick), speaker)
        return ingest_extracted_turn(self.ledger,"r",raw,wire(*items),audience_context="private",local_judgment="ok")

    def ask(self, query, **options):
        return StageManager(self.ledger).prepare_recall("r",query,9999,9999,session_id="session",**{"audience_context":"private","local_judgment":"ok",**options})

    def test_schema_and_messages(self):
        schema = EXTRACT_JSON_SCHEMA
        c = schema["properties"]["claims"]["items"]
        self.assertFalse(any(s["additionalProperties"] for s in (schema,c,c["properties"]["cues"]["items"])))
        enums = {k:s["enum"] for k,s in c["properties"].items() if "enum" in s}
        self.assertEqual(enums, dict(predicate_class=list(DOMAINS),value_type=sorted(VALUE_TYPES),
            modality=["occurred","state","preference","plan","commitment"],polarity=["affirm","negate"],
            epistemic=["asserted","hedged","hypothetical","reported","uncertain"],
            stance=["literal","sarcastic","hypothetical","joke","quote","fiction"]))
        self.assertEqual((len(DOMAINS),len(VALUE_TYPES)),(17,10))
        prompt, data = build_extraction_messages("new",recent_context=["old"])
        self.assertTrue(all(k in prompt["content"] for k in DOMAINS))
        self.assertEqual(json.loads(data["content"])["recent_context"],["old"])

    def test_bad_payloads_and_anchoring(self):
        for x in ("{", {}, {"claims":[]}, [], {"claims":{},"skipped_reason":""}):
            self.assertTrue(parse_extraction_payload(x,span_text="text").rejected)
        c=entry("青瓦","青瓦")
        for edit in (dict(), dict(left_anchor="missing"), dict(value_type="bogus"),dict(quote="缺失"),
                     dict(claim_kind="user_assertion"),dict(subject="kin:弟弟"),dict(cues=[dict(axis="source",key="x",role="detail")])):
            self.assertTrue(parse_extraction_payload(wire({**c,**edit}),span_text="红墙青瓦，白墙青瓦").rejected)
        c.update(left_anchor="白墙",cues=[dict(axis="entity",key="roof",role="detail")])
        payload="\x60\x60\x60json\n"+json.dumps(wire(c))+"\n\x60\x60\x60"
        good=parse_extraction_payload(payload,span_text="红墙青瓦，白墙青瓦")
        self.assertEqual(good.claims[0].cues[0].axis,"entity_key")
        self.assertEqual(self.add(c,text="红墙青瓦，白墙青瓦")["accepted_ids"],("110.0",))
        q=entry("住这里","这里")
        self.assertEqual(self.add(q,text="我住这里吗？")["rejected_count"],1)
        self.assertEqual(self.add(q,text="我住这里。这是什么？")["rejected_count"],0)

    def test_speaker_nonliteral_and_diversion(self):
        for stance in ("sarcastic","hypothetical","joke","quote","fiction"):
            result=self.add(entry("I live on the moon","moon",stance=stance))
            self.assertEqual(len(result["accepted_ids"]),1)
        self.add(entry("My friend said I live in amber","amber"))
        self.add(entry("住在紫苑？","紫苑"),speaker="assistant")
        self.add(entry("My sister lives in Birch","Birch",subject="kin:sister",epistemic="reported"))
        self.add(entry("I might live in dusk","dusk",epistemic="hedged"))
        with self.ledger._transaction() as db:
            self.assertFalse(ReadFrame(db,"r",9999,9999,audience_context="private",local_judgment="ok").current())
            rows=db.execute("SELECT claim_kind,epistemic,slot_owner FROM v2_bitemporal_events ORDER BY recorded_from").fetchall()
            self.assertIn(("user_assertion","reported","kin:sister"),list(map(tuple,rows)))
            self.assertEqual(rows[-4][1],"reported")
            self.assertEqual(rows[-3][0],"assistant_utterance")
            n=db.execute("SELECT count(*) FROM v2_raw_spans").fetchone()[0]
        self.assertTrue(self.add(text="这段别记")["diverted"])
        with self.ledger._transaction() as db:
            self.assertEqual(db.execute("SELECT count(*) FROM v2_raw_spans").fetchone()[0],n)

    def test_changes_conditions_and_negative_exit(self):
        self.add(entry("工作日我住石巷","石巷"))
        self.add(entry("周末我住竹屋","竹屋"))
        self.add(entry("工作日搬到柳湾","柳湾"))
        p=dict(predicate_class="diet",value_type="food",modality="preference")
        self.add(entry("我吃紫薯","紫薯",**p))
        self.add(entry("我不吃紫薯了","紫薯",polarity="negate",**p))
        cue=self.ask("我住哪里？")
        for s in ("工作日","周末","先前","后来","柳湾","竹屋"):
            self.assertIn(s,cue.text)
        self.assertEqual(len(cue.proof_ids),3)
        self.assertFalse(self.ask("我吃什么？").proof_ids)

    def test_conditions_sharing_one_entity_use_one_group(self):
        self.add(entry("工作日我住青园","青园",entity_key="home"))
        self.add(entry("周末我住山舍","山舍",entity_key="home"))
        cue=self.ask("我住哪里？",max_groups=1)
        for value in ("工作日","青园","周末","山舍"):
            self.assertIn(value,cue.text)
        self.assertEqual(len(cue.proof_ids),2)

    def test_joint_recall_and_count(self):
        self.add(entry("I live near a canal","canal"))
        self.add(entry("I commute by ferry","ferry",predicate_class="commute",value_type="activity"))
        cue=self.ask("Where do I live and how do I commute?",lang="en")
        self.assertEqual(len(cue.proof_ids),2)
        open_cue=self.ask("How do I commute during blizzards?",lang="en")
        self.assertEqual(open_cue.evidence_status,"NO_CONFIRMED_RECORD")
        self.assertIn("ferry",open_cue.text)
        self.assertIn("No confirmed record for the requested condition.",open_cue.text)
        self.assertTrue(open_cue.proof_ids)
        strict_cue=self.ask("How do I commute during blizzards?",lang="en",strict_condition_filter=True)
        self.assertEqual(strict_cue.evidence_status,"NO_CONFIRMED_RECORD")
        self.assertFalse(strict_cue.proof_ids)
        for i,v in enumerate(("arch","beacon","mill")):
            self.add(entry("I visited the "+v,v,predicate_class="travel_trip",modality="occurred",count_unit=str(i)))
        cnt=self.ask("How many visits did I make?",lang="en",slot_key="trip.visit",max_groups=1)
        self.assertIn("3",cnt.text)
        self.assertEqual(len(cnt.proof_ids),3)

    def test_count_range_and_reported_total(self):
        for i,quote in enumerate(("我第三次去了博物馆","这次我去了博物馆")):
            item=entry(quote,"博物馆",predicate_class="travel_trip",modality="occurred",count_unit=str(i))
            claim=parse_extraction_payload(wire(item),span_text=quote).claims[0]
            span=RawSpanInput(str(i),"session",quote,100+i,"ticket"+str(i))
            self.ledger.ingest_span("r",span,[replace(claim,alias_group_id="possible-same-visit")],enqueue_async=False,audience_context="private",local_judgment="ok")
        cue=self.ask("博物馆去过几次？")
        self.assertIn("1–2",cue.text)
        self.assertIn("自报",cue.text)
        self.assertIn("第三次",cue.text)
        self.assertEqual(len(cue.proof_ids),2)

    def test_fused_ranking(self):
        self.add(entry("I collect clocks","clocks",predicate_class="routine_hobby",value_type="activity"))
        self.add(entry("I collect postcards","postcards",predicate_class="routine_hobby",value_type="activity"))
        self.add(entry("I sail","sail",predicate_class="routine_hobby",value_type="activity"))
        def vectors(texts):
            return [[1.,0.] if i==0 or "sail" in s else [0.9,0.1] if "postcards" in s else [0.,1.]
                    for i,s in enumerate(texts)]
        cue=self.ask("What do I collect?",embedder=vectors,max_groups=1)
        self.assertEqual(cue.proof_ids,("120.0",))

    def test_semantic_paraphrase_and_abstention(self):
        self.add(entry("I collect obsolete clocks","clocks",predicate_class="routine_hobby",value_type="activity"))
        self.add(entry("My apartment overlooks the park","park"))
        for i in range(16):
            self.add(entry("I visited gallery "+str(i),"gallery "+str(i),predicate_class="travel_trip",modality="occurred"))
        self.assertFalse(self.ask("What occupies my leisure?",lang="en").proof_ids)
        def vectors(texts):
            return [[1.,0.] if i==0 or "clocks" in s else [0.,1.] for i,s in enumerate(texts)]
        self.assertEqual(self.ask("What occupies my leisure?",lang="en",embedder=vectors).proof_ids,("110.0",))
        self.assertEqual(self.ask("What is my telescope serial number?",lang="en").text,"No confirmed record available.")
        self.assertFalse(self.ask("Who recommended quartz?",embedder=lambda texts:[[float("nan")]]).proof_ids)
        self.assertEqual(self.ask("Lovely weather today.").mode,"RECALL_SILENT")

    def test_mask_conflict_and_raw_sources(self):
        self.add(entry("我住南岸","南岸"))
        self.add(entry("我住北岭","北岭"))
        self.assertIn("请确认",self.ask("我住哪里？").text)
        self.assertFalse(self.ask("我住哪里？",byte_budget=10).proof_ids)
        self.ledger.record_decision("r","DISABLE","120",130,op_id="disable")
        web=RawSpanInput("web","session","external-only token",140,"web-op","external","external_web")
        self.ledger.ingest_external_span("r",web,audience_context="private",local_judgment="ok")
        self.add(entry("我看到飞鸟","飞鸟",predicate_class="travel_trip",modality="occurred"))
        self.ledger.record_decision("r","TOMBSTONE_DELETE","130",150,op_id="delete")
        seen=[]
        def vectors(texts):
            seen.extend(texts)
            return [[1] for _ in texts]
        cue=self.ask("我住哪里？",embedder=vectors,allow_zoom=True)
        self.assertFalse(cue.proof_ids)
        for term in ("飞鸟","南岸","北岭","external-only"):
            self.assertNotIn(term,repr(seen)+cue.text)

    def test_policy_precedes_embedder_and_zoom(self):
        self.add(entry("我住紫屋","紫屋"))
        self.ledger.record_decision("r","SILENT_SCOPE","110",130,op_id="silent",
            scope_rule={"v":2,"target_topic":"residence","forbidden_terms":["紫屋","轻松"]})
        def forbidden(texts):
            self.fail("embedder invoked before policy")
        cue=self.ask("我的 residence 在哪？",force_recall=True,embedder=forbidden,allow_zoom=True)
        self.assertEqual((cue.mode,cue.proof_ids,cue.zoom_used),("COMPLY_SILENT",(),0))
        self.assertNotIn("轻松",cue.text)
        self.assertNotIn("紫屋",cue.text)

    def test_zoom_budget_and_group_binding(self):
        self.add(entry("I live by the canal.","canal",context_needed=True),text="I live by the canal. The gate is green.")
        self.add(entry("I commute by ferry.","ferry",predicate_class="commute",context_needed=True),
                 text="I commute by ferry. The crossing is short.")
        orig=ReadFrame.zoom_contexts
        with patch.object(ReadFrame,"zoom_contexts",autospec=True,side_effect=orig) as zoom:
            cue=self.ask("Where do I live and how do I commute?",allow_zoom=True,lang="en")
            self.assertEqual((cue.zoom_used,zoom.call_count),(1,1))
            self.assertGreater(cue.extra_bytes,0)
            self.assertIn("green",next(s for s in cue.text.splitlines() if "canal" in s))
            self.assertIn("crossing",next(s for s in cue.text.splitlines() if "ferry" in s))
        for budget in (0,12,30,80):
            c=self.ask("Where do I live and how do I commute?",allow_zoom=True,byte_budget=budget)
            self.assertLessEqual(len(c.text.encode()),budget)

    def test_readonly_rpc(self):
        self.add(entry("I commute by tram","tram",predicate_class="commute"))
        store=self.ledger.store
        with patch.object(store,"_transaction",wraps=store._transaction) as calls:
            result=dispatch(store,"ledger.prepare_cue",dict(role_id="r",session_id="session",audience_context="private",local_judgment="ok",at="2025-01-01T00:00:00Z"),
                            dict(recall_mode="hybrid",text="work commute",force_recall=True,max_groups=1,byte_budget=120,lang="en"))
            self.assertEqual(result["proof_ids"],("110.0",))
            self.assertTrue(all(not c.args or c.args==(False,) for c in calls.call_args_list))

        with Service(self.path,Path(self.tmp.name)/"worker") as service:
            response=service.handle(dict(type="request",contract="1.0",request_id="hybrid",
                method="ledger.prepare_cue",context=dict(role_id="r",session_id="session",origin="main",turn_id="query",audience_context="private",local_judgment="ok"),
                payload=dict(text="Did I commute by tram?",recall_mode="hybrid",max_groups=1,lang="en")))
            self.assertTrue(response["ok"])
            self.assertEqual(tuple(response["result"]["proof_ids"]),("110.0",))

    def test_rollback_after_readonly_wal_observer(self):
        target=Path(self.tmp.name)/"legacy.db"
        with closing(sqlite3.connect(target)) as db:
            populate(db)
        first=migrate_db(target,Path(self.tmp.name)/"cold")
        with closing(sqlite3.connect(target.as_uri()+"?mode=ro",uri=True)) as db:
            db.execute("PRAGMA query_only=ON")
            self.assertEqual(db.execute("PRAGMA user_version").fetchone()[0],13)
        restored=rollback_db(first["manifest_path"])
        self.assertEqual(restored["sha256"],first["backup_sha256"])
