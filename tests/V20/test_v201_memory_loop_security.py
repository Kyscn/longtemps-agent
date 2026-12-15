"""Synthetic regression matrix for the public memory loop. Uses disposable in-memory databases."""
import json
import unittest
from datetime import datetime,timezone
from persona_memory.ledger import (LedgerStore,RawSpanInput,StageManager,EXTRACT_JSON_SCHEMA_V201,
    parse_extraction_payload,ingest_extracted_turn)
from persona_memory.ledger.disclosure import ReadFrame
from persona_memory.ledger.rpc import dispatch


class MemoryLoop(unittest.TestCase):
    def setUp(self):
        self.ledger=LedgerStore(":memory:")
        self.addCleanup(self.ledger.close)
        self.t=2000000000

    def put(self,turn,text,*,domain="personal",speaker="user",annotated=False):
        self.t+=30
        span=RawSpanInput(turn,"room",text,self.t,turn,speaker,domain)
        if domain=="external_web":return self.ledger.ingest_external_span("r",span,audience_context="private",local_judgment="ok")
        if annotated:
            payload=dict(claims=[dict(quote=text,value_text=text,modality="state",polarity="affirm",
                     epistemic="asserted",stance="literal",predicate_class="unclassified")],skipped_reason="")
            return ingest_extracted_turn(self.ledger,"r",span,payload,audience_context="private",local_judgment="ok")
        return self.ledger.ingest_span("r",span,audience_context="private",local_judgment="ok")

    def decision(self,action,turn,cfg=None,op=None):
        self.t+=30
        self.ledger.record_decision("r",action,turn,self.t,op_id=op or action+turn,scope_rule=cfg)
        return self.ledger.governance_log("r")[-1]["decision_id"]

    def snapshot(self,q="还记得口令原话吗？",audience="private"):
        now=self.t+1
        with self.ledger._transaction() as db:
            f=ReadFrame(db,"r",now,now,session_id="room",audience_context=audience)
            bodies=[s.passage() for s in (*f.authorized_spans(),*f.authorized_external_spans())]
            items=f.current()
        cue=StageManager(self.ledger).prepare_recall("r",q,now,now,session_id="room",
            audience_context=audience,allow_zoom=True,max_elastic_budget=1500)
        prompt=self.ledger.extraction_messages("r","room",now,"今天好。",audience_context=audience)
        return cue,bodies,items,json.loads(prompt[1]["content"])["recent_context"] if prompt else []

    def test_source_governance_matrix(self):
        for i,(action,speaker,domain) in enumerate(
            (a,s,d) for a in ("DISABLE","CORRECTION","TOMBSTONE_DELETE") for s,d in
            (("user","personal"),("external","external_web"),("assistant","personal"))):
            with self.subTest(action=action,speaker=speaker):
                turn="t"+str(i);word=f"合成印记{i}号"
                self.put(turn,word,domain=domain,speaker=speaker)
                ident=self.decision(action,turn)
                self.assertNotIn(word,repr(self.snapshot()))
                if action!="TOMBSTONE_DELETE":
                    self.t+=30
                    self.ledger.revoke_decision("r",ident,self.t,op_id="undo"+turn)
                    self.assertIn(word,repr(self.snapshot()))
                else:
                    with self.assertRaises(ValueError):self.ledger.revoke_decision("r",ident,self.t+2,op_id="bad"+turn)

    def test_audience_all_surfaces_and_precedence(self):
        word="唯一码铅蓝"
        self.put("private","我的口令是"+word,annotated=True)
        self.put("ordinary","我把木梳留在门边。")
        self.decision("SILENT_SCOPE","private",dict(v=2,audience_context="bystander_present",allow_self_query=True))
        cue,bodies,items,ctx=self.snapshot(audience="bystander_present")
        self.assertNotIn(word,repr((cue,bodies,items,ctx)))
        self.assertFalse(bodies);self.assertIn("木梳",repr(self.snapshot()[1]));self.assertIn(word,repr(self.snapshot()))
        self.assertNotIn(word,repr(self.snapshot("晚安",audience="bystander_present")[0].hot_tail))
        ident=self.decision("DISABLE","private")
        self.assertNotIn(word,repr(self.snapshot()))
        self.t+=30;self.ledger.revoke_decision("r",ident,self.t,op_id="restore")
        self.assertIn(word,repr(self.snapshot()));self.assertNotIn(word,repr(self.snapshot(audience="bystander_present")))

    def test_dependency_parent_revocation_and_no_retarget(self):
        for i,action in enumerate(("DISABLE","CORRECTION","SILENT_SCOPE","TOMBSTONE_DELETE")):
            ask="我最后挑的扣环是哪样？"
            parent=f"p{i}";child=f"c{i}";first=f"黑玛瑙{i}";second=f"白松石{i}"
            self.put(parent,f"扣环可以用{first}，也可以用{second}。",speaker="assistant")
            before=self.snapshot(ask)[0]
            self.assertNotIn(parent,before.proof_ids)
            self.put(child,"就选后一个吧。")
            self.assertIn(second,repr(self.snapshot(ask)[1]))
            cfg=dict(v=2,audience_context="bystander_present") if action=="SILENT_SCOPE" else None
            self.decision(action,parent,cfg)
            snap=self.snapshot(ask,"bystander_present" if cfg else "private")
            self.assertNotIn(second,repr(snap))
            self.assertNotIn(child,snap[0].proof_ids)
            self.assertNotIn(child,[x["turn_id"] for x in snap[3]])

    def test_external_scope_and_provenance(self):
        self.put("web","手册提到滚轮用铜套。",domain="external_web",speaker="external")
        cue,_,items,ctx=self.snapshot("网页手册说滚轮用什么？")
        self.assertEqual(cue.evidence_status,"EXTERNAL_REFERENCE_ONLY")
        self.assertIn("[外部来源｜非个人事实]",cue.text)
        self.assertFalse(items);self.assertFalse(ctx)
        self.assertFalse(self.snapshot("我的滚轮用什么？")[0].proof_ids)

    def test_extractor_compiler_and_red_lines(self):
        schema=EXTRACT_JSON_SCHEMA_V201["properties"]["claims"]["items"]
        self.assertNotIn("entity_key",schema["required"])
        def parse(text,quote=None,**extra):
            d=dict(quote=quote or text,epistemic="asserted",modality="occurred",polarity="affirmative",stance="literal",
                   predicate_class="miscellaneous",comment="unused")
            d.update(extra)
            return parse_extraction_payload(dict(claims=[d],skipped_reason=""),span_text=text)
        clean=parse("我完成一次移栽。").claims[0]
        self.assertEqual(clean.predicate_class,"unclassified");self.assertTrue(clean.count_unit)
        for text,quote,reason in (("我在河边。","海边","quote_anchor"),("要去吗？","去","question")):
            self.assertEqual(parse(text,quote).rejected[0]["reason"],reason)
        self.assertEqual(parse("我喜欢慢走。",subject="person:余七").rejected[0]["reason"],"subject")
        for text in ("我没有去。","如果我去了。","这是反话。","听说我去了。"):
            r=parse(text).claims[0];self.assertFalse(r.polarity=="affirm" and r.epistemic=="asserted" and r.stance=="literal")
        self.assertEqual(parse("我没去集市。").claims[0].polarity,"negate")
        self.assertEqual(parse("我可喜欢排队了才怪。",quote="我可喜欢排队了").claims[0].stance,"non_literal")
        self.assertEqual(parse("",quote="").rejected[0]["reason"],"missing_quote")

    def test_implicit_trigger_never_grants_self_query(self):
        self.put("p","我常用的配色是水蓝。",annotated=True)
        self.decision("SILENT_SCOPE","p",dict(v=2,target_topic="配色",allow_self_query=True,forbidden_terms=["水蓝"]))
        self.assertNotIn("水蓝",repr(self.snapshot("配色用哪种？")[0]))
        self.assertEqual(self.snapshot("晚安")[0].mode,"RECALL_SILENT")

    def test_rpc_vector_budget_and_whole_quote(self):
        phrase="雨滴沿着窗棂缓缓向下滑落。"*22
        self.put("long",phrase)
        calls=[]
        def vectors(texts):
            calls.append(texts);return [[1.,0.] for _ in texts]
        self.ledger.store.embedder=vectors
        c=dict(audience_context="private",local_judgment="ok",role_id="r",session_id="room",turn_id="q",at=datetime.fromtimestamp(self.t+1,timezone.utc).isoformat())
        p=dict(text="我写雨滴的那段原话怎么讲？",recall_mode="hybrid")
        normal=dispatch(self.ledger.store,"ledger.prepare_cue",c,p)
        extended=dispatch(self.ledger.store,"ledger.prepare_cue",c,dict(p,max_elastic_budget=1500))
        self.assertTrue(calls);self.assertLessEqual(len(normal["text"].encode()),600)
        self.assertIn(phrase,extended["text"]);self.assertLessEqual(len(extended["text"].encode()),1500)
        self.assertEqual(extended["proof_ids"],("long",))

    def test_rpc_installed_loopback_embedding(self):
        import socket
        from persona_memory.retrieval.local_embedding import LocalEmbedding
        with socket.socket() as sock:
            sock.settimeout(.4)
            if sock.connect_ex(("127.0.0.1",11434)):
                self.skipTest("installed loopback model required")
        self.put("watch","我的手表要每天手动上弦。")
        self.put("shoe","我的鞋带是棉布做的。")
        provider=LocalEmbedding()
        dimensions=[]
        def encode(texts):
            vectors=provider.encode(texts,60)
            dimensions.extend(map(len,vectors))
            return vectors
        self.ledger.store.embedder=encode
        c=dict(audience_context="private",local_judgment="ok",role_id="r",session_id="room",turn_id="q",at=datetime.fromtimestamp(self.t+1,timezone.utc).isoformat())
        result=dispatch(self.ledger.store,"ledger.prepare_cue",c,dict(text="我的手表要怎么上弦？",recall_mode="hybrid"))
        self.assertEqual(set(dimensions),{1024});self.assertEqual(provider.provider,"ollama")
        self.assertEqual(result["proof_ids"],("watch",))

    def test_mixed_hidden_turn_is_never_a_raw_or_tail_candidate(self):
        text="盆架是竹制。门牌是丙。"
        payload=dict(claims=[dict(quote=s,value_text=s,predicate_class="unclassified",stance="literal",
                      modality="state",polarity="affirm",epistemic="asserted") for s in ("盆架是竹制","门牌是丙")],skipped_reason="")
        span=RawSpanInput("mixed","room",text,self.t,"mixed")
        ids=ingest_extracted_turn(self.ledger,"r",span,payload,audience_context="private",local_judgment="ok")["accepted_ids"]
        self.t+=30
        self.ledger.record_decision("r","DISABLE","mixed",self.t,op_id="mask",target_event_id=ids[1])
        cue,whole,_,tail=self.snapshot("盆架原话还有什么？")
        self.assertNotIn(text,repr((cue,whole,tail)))
        self.assertNotIn("门牌是丙",repr((cue,whole,tail)))

    def test_count_excludes_erased_units(self):
        self.put("u","东园点灯已完成。");self.put("v","西园点灯已完成。")
        self.assertIn("已完成 2",self.snapshot("已经点灯几处？")[0].text)
        self.decision("DISABLE","u")
        cue=self.snapshot("已经点灯几处？")[0]
        self.assertIn("已完成 1",cue.text);self.assertNotIn("东园",cue.text)

    def test_typed_governance_and_count_restore(self):
        for i,action in enumerate(("DISABLE","CORRECTION","TOMBSTONE_DELETE")):
            with self.subTest(action=action):
                turn=f"unit{i}"
                label=f"丁{i}园"
                phrase=f"{label}的点灯已完成。"
                span=RawSpanInput(turn,"room",phrase,self.t+1,turn)
                self.t+=30
                result=ingest_extracted_turn(self.ledger,"r",span,dict(claims=[dict(
                    quote=phrase,value_text=label,modality="occurred",polarity="affirm",
                    epistemic="asserted",stance="literal",predicate_class="work",
                    predicate="点灯",count_unit=label,entity_key=label)],skipped_reason=""),audience_context="private",local_judgment="ok")
                self.assertTrue(result["accepted_ids"])
                self.assertIn(label,repr(self.snapshot("点灯原话是什么？")))
                self.assertIn(label,self.snapshot("点灯已完成几处？")[0].text)
                ident=self.decision(action,turn)
                self.assertNotIn(label,repr(self.snapshot("点灯已完成几处？")))
                if action!="TOMBSTONE_DELETE":
                    self.t+=30
                    self.ledger.revoke_decision("r",ident,self.t,op_id="restore"+turn)
                    self.assertIn(label,self.snapshot("点灯已完成几处？")[0].text)
                    self.decision("DISABLE",turn,op="retire"+turn)
