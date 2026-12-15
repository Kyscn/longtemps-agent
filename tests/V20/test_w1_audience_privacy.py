"""W1 disclosure invariants using small, independent ledger fixtures."""

from dataclasses import replace
from pathlib import Path
import sqlite3
from tempfile import TemporaryDirectory
import unittest

from persona_memory.ledger import ClaimInput, EventAtomInput, Evidence, LedgerStore, RawSpanInput, StageManager
from persona_memory.ledger.audience_privacy import restricts_utterance
from persona_memory.ledger.barrier import load_authorized_atoms
from persona_memory.ledger.disclosure import ReadFrame


AT = 2_000_000_000
PUBLIC = "bystander_present"


def insert(ledger, turn, text, claims=(), *, role="sample", session="room", at=AT):
    return ledger.ingest_span(role, RawSpanInput(turn, session, text, at, turn), claims,audience_context="private",local_judgment="ok")


def fact(quote, value):
    return ClaimInput(quote=quote, value_text=value, value_key=value, entity_key=value,
                      modality="state", predicate_class="unclassified", value_type="item",
                      claim_kind="user_assertion", polarity="affirm", epistemic="asserted", stance="literal")


class TestW1AudiencePrivacy(unittest.TestCase):
    def test_language_boundaries(self):
        for value in ("我另外刻了个图样，还没跟家人说。", "我的图样，请务必保密。",
                      "那件私事还不知道该如何开口。", "别告诉别人这个记号。",
                      "请保密。", "我换了零件，没告诉导师。"):
            with self.subTest(value=value):
                self.assertTrue(restricts_utterance(value))
        for value in ("朋友说她有个秘密，先帮她保密。", "手册规定采购明细要保密。",
                      "剧里的人说：『别告诉别人。』", "别告诉我猜谜的结果。",
                      "同事把文件放在设备边。", "不要让绿萝晒太阳。"):
            with self.subTest(value=value):
                self.assertFalse(restricts_utterance(value))

    def test_zero_claims_through_old_read_paths_and_audit_cut(self):
        with LedgerStore(":memory:") as ledger:
            insert(ledger, "open", "罗盘托盘是灰檀圈。", at=AT-2)
            insert(ledger, "held", "我另有一块苇罗石，先保密。")
            with ledger._transaction() as db:
                very_early = ReadFrame(db,"sample",AT-1,AT-1,audience_context="private",audit_mode=True)
                self.assertFalse(very_early.audience_restricts("held"))
                frame = ReadFrame(db,"sample",AT,AT,audience_context="private",audit_mode=True)
                self.assertTrue(frame.audience_restricts("held"))
                self.assertEqual([s.turn_id for s in frame.authorized_spans()],["open"])
            self.assertIsNone(ledger.lookup_span_pointers("sample","held",AT,AT,audience_context=PUBLIC).full_text)
            self.assertEqual(ledger.read_snapshot("sample",AT,AT,audience_context=PUBLIC).directory,())

    def test_restriction_does_not_inherit_into_unrelated_or_other_role_turns(self):
        with LedgerStore(":memory:") as ledger:
            insert(ledger,"earlier","纸托编了琥萝结。",at=AT-2)
            insert(ledger,"private","我换了一个标牌，先保密。",at=AT-1)
            insert(ledger,"continuation","那件事先搁一搁。")
            insert(ledger,"unrelated","那件事先搁一搁。",role="different")
            with ledger._transaction() as db:
                for role,wanted in (("sample",{"private","continuation"}),("different",set())):
                    frame=ReadFrame(db,role,AT,AT,audience_context=PUBLIC)
                    self.assertEqual(frame._audience_restricted_turns,wanted)

    def test_restricted_raw_stays_hidden_after_private_recovery(self):
        with LedgerStore(":memory:") as ledger:
            text="我藏了另一个砖样，别告诉别人。"
            self.assertFalse(ledger.extraction_request("sample","room",AT,text,audience_context="private",local_judgment="ok")["messages"])
            self.assertEqual(ledger.extraction_request("sample","room",AT,text,audience_context=PUBLIC)["messages"],[])
            insert(ledger,"held",text)
            for audience,visible in ((PUBLIC,False),("private",False)):
                recent=ledger.governed_recent_context("sample","room",AT,audience_context=audience)
                self.assertEqual(any(row["turn_id"]=="held" for row in recent),visible)
                normal=ledger.extraction_messages("sample","room",AT,"磨盘今天归架。",audience_context=audience)
                self.assertEqual("砖样" in repr(normal),visible)
            ledger.record_decision("sample","TOMBSTONE_DELETE","held",AT+1,op_id="erase")
            self.assertEqual(ledger.governed_recent_context("sample","room",AT+1,audience_context="private",local_judgment="ok"),[])

    def test_legacy_only_annotations_cannot_escape_by_fallback(self):
        phrase="青榛石"
        with LedgerStore(":memory:") as ledger:
            insert(ledger,"legacy",phrase+"。务必保密。",(EventAtomInput(
                0,len(phrase),phrase,"state","label","chip",phrase,AT,AT),))
            with ledger._transaction() as db:
                self.assertFalse(load_authorized_atoms(db,"sample",AT,audience_context="private",local_judgment="ok"))
                self.assertEqual(load_authorized_atoms(db,"sample",AT,audience_context=PUBLIC),())
            self.assertFalse(ledger.lookup_span_pointers("sample","legacy",AT,AT,audience_context="private",local_judgment="ok").full_text)
            self.assertIsNone(ledger.lookup_span_pointers("sample","legacy",AT,AT,audience_context=PUBLIC).full_text)
            self.assertEqual(ledger.read_snapshot("sample",AT,AT,audience_context=PUBLIC).directory,())

    def test_restricted_acceptance_does_not_emit_parent_child_proof(self):
        with LedgerStore(":memory:") as ledger:
            proposed=replace(fact("你搬去桑鹤坞了吗？","桑鹤坞"),
                             claim_kind="assistant_utterance",predicate_class="residence")
            ledger.ingest_span("sample",RawSpanInput("parent","room",proposed.quote,AT-1,"parent","assistant"),
                               (proposed,),audience_context="private",local_judgment="ok")
            accepted=replace(proposed,quote="对，搬了。",claim_kind="accepted_proposal",
                             evidence=(Evidence("parent.0","proposal"),))
            insert(ledger,"accepted",accepted.quote+"请保密。",(accepted,))
            with ledger._transaction() as db:
                private=ReadFrame(db,"sample",AT,AT,audience_context="private",local_judgment="ok")
                self.assertEqual(private.current(),())
                self.assertFalse(private.pointers("accepted",()).events)
                public=ReadFrame(db,"sample",AT,AT,audience_context=PUBLIC)
                self.assertEqual(public.current(),())
                self.assertFalse(public.pointers("accepted",()).events)

    def test_current_evasive_query_is_not_sent_to_vector_provider(self):
        with LedgerStore(":memory:") as ledger:
            insert(ledger,"open","罗盘托盘是灰檀圈。")
            calls=[]
            StageManager(ledger).prepare_recall("sample","那件事先别提。我记得托盘是哪种？",AT,AT,
                session_id="room",audience_context=PUBLIC,embedder=lambda batch:calls.append(batch))
            self.assertEqual(calls,[])

    def test_v13_file_read_only_without_migration(self):
        with TemporaryDirectory() as td:
            path=Path(td)/"fixture.sqlite3"
            quote="我另存的铃片记号是松镜杉。"
            with LedgerStore(path) as ledger:
                insert(ledger,"held",quote+"先替我保密。",(fact(quote,"松镜杉"),))
            before=path.read_bytes()
            db=sqlite3.connect(path.as_uri()+"?mode=ro",uri=True)
            try:
                db.row_factory=sqlite3.Row
                self.assertEqual(db.execute("PRAGMA user_version").fetchone()[0],13)
                for audience,visible in ((PUBLIC,False),("private",False)):
                    frame=ReadFrame(db,"sample",AT,AT,audience_context=audience)
                    self.assertEqual(bool(frame.current()),visible)
                    self.assertEqual(bool(frame.authorized_spans()),visible)
                    self.assertEqual(bool(frame.pointers("held",frame.current()).full_text),visible)
            finally:
                db.close()
            self.assertEqual(before,path.read_bytes())
