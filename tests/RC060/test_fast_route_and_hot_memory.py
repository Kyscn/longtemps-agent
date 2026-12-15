"""Exercise the public RPC, the durable owner-scoped projection and two independent workers."""
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import time
import unittest
from unittest.mock import patch

from persona_memory.app import conversation, hot_memory
from persona_memory.app.common import change, stable_id
from persona_memory.app.router import classify_route
from persona_memory.app.service import Service

ROOT = Path(__file__).resolve().parents[2]
NOW = "2026-12-04T10:00:00+08:00"


def envelope(method, ctx, payload):
    return dict(type="request", contract="1.0", request_id="test", method=method, context=ctx, payload=payload)


class FastMemoryTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.now = NOW
        self.fg = self.open_service()
        self.bg = self.open_service()
        self.ctx = dict(role_id="role-a", user_id="local-user", session_id="main", turn_id="1",
                        origin="main", project_id="project-one", at=NOW,audience_context="private",local_judgment="ok")
        self.worker = dict(self.ctx, origin="worker")

    def open_service(self):
        s = Service(self.root/"memory.db", self.root/"roles", clock=lambda: self.now)
        self.addCleanup(s.close)
        return s

    def rpc(self, service, method, ctx, **p):
        r = service.handle(envelope(method, ctx, p))
        self.assertTrue(r["ok"], (method, r.get("error")))
        return r["result"]

    def prepare(self, ref, text="早安", **context):
        c = {**self.ctx, **context, "turn_id": ref}
        v = self.rpc(self.fg, "turn.prepare", c, user_event_ref=ref, user_text=text, recent_public=[],
                     with_inner_state=True, defer_emotion=True)
        return c, v

    def finish(self, c, text, answer="嗯。", sent=()):
        ref = c["turn_id"]
        return self.rpc(self.fg, "turn.append", c, op_id="append-"+ref, user_event_ref=ref, user_text=text,
                        assistant_event_ref=ref+"-reply", assistant_message_id=ref+"-reply", assistant_text=answer,
                        injected_hot_ids=list(sent), completed_at=self.now)

    def memory(self, mid, body=None, *, owner=None, **fields):
        text = body or ("我的"+mid+"在书架上。")
        c = {**self.ctx, **(owner or {}), "turn_id":"source-"+mid}
        turn = self.finish(c, text)
        ref = c["turn_id"]
        source = dict(session_id=c["session_id"], project_id=c["project_id"], user_id=c["user_id"], ref=ref,
                      user_event_ref=ref, turn_ref=turn["turn_ref"], origin="main", speaker="user")
        m = dict(kind="fact", body=text, source_user=c["user_id"], source=source, evidence_refs=[ref],
                 first_user_evidence_at=self.now, importance=.60, entities=[mid], topics=[], attributes=[], trait_matches={})
        m.update(fields)
        self.fg.store.commit(c, dict(op_id="seed-"+mid, expected_epoch=self.fg.store.current_epoch(c),
                                     changes=[change("memories",mid,m)]))

    def ids(self, ctx=None, *, raw=False):
        c = ctx or self.ctx
        if raw:
            row = self.fg.store._db.execute("SELECT top_memories_json FROM hot_memory_snapshots WHERE role=? AND user_id=?",
                                            (c["role_id"],c["user_id"])).fetchone()
            return [i["memory_id"] for i in json.loads(row[0])] if row else []
        return [r["memory_id"] for r in hot_memory.read_snapshot(self.fg,c)["top_memories"]]

    def test_strict_greetings_shares_and_ambiguous_routes(self):
        for q in ("早安","晚上好","在吗","哈喽","好呀","收到","哈哈","我刚吃饱啦","今天风好大","今天好热呀","地铁上人好多哦"):
            with self.subTest(q=q):
                self.assertEqual(classify_route(q,with_inner_state=True)["route"],"fast")
        for q in ("在吗？","那件事呢","你还记得吗","我几点出门","你昨天说了什么","上次的原话","停止回忆","退出彩蛋","更正一下","今天安排","明天呢","你好。另说一件事","看这个链接 https://example.invalid","昨夜微风","好"*49):
            self.assertEqual(classify_route(q,with_inner_state=True)["route"],"slow",q)
        for flag in (dict(has_attachments=True),dict(has_pending_clarification=True),dict(action_intent="pin")):
            self.assertEqual(classify_route("早安",with_inner_state=True,**flag)["route"],"slow")
        self.assertEqual(classify_route("早安",with_inner_state=False)["route"],"slow")

    def test_fast_skips_full_reads_but_explicit_query_and_legacy_prepare_reach_selector(self):
        from persona_memory.app import followups, speech_recall
        with patch.object(self.fg,"snapshot",side_effect=AssertionError("full snapshot")), \
             patch.object(conversation,"select_public",side_effect=AssertionError("prefetch")), \
             patch.object(followups,"suggest",side_effect=AssertionError("followup")), \
             patch.object(speech_recall,"speech_question",side_effect=AssertionError("speech")):
            start=time.perf_counter()
            c,result=self.prepare("greeting")
            ms=(time.perf_counter()-start)*1000
        self.assertEqual(result["route"],"fast")
        self.assertLess(ms,30)
        with patch("persona_memory.app.inner_life._current",side_effect=AssertionError("foreground file publication")):
            old=self.rpc(self.fg,"turn.prepare",{**c,"session_id":"compat","turn_id":"compat"},user_event_ref="compat",
                         user_text="早安",recent_public=[],with_inner_state=True)
            self.assertEqual(old["route"],"fast")
        with patch.object(conversation,"select_public",wraps=conversation.select_public) as select:
            self.rpc(self.fg,"memory.query",c,user_event_ref="greeting",query={})
            self.assertEqual(select.call_args.args[-1],"tool")
            c=dict(c,turn_id="legacy")
            legacy=self.rpc(self.fg,"turn.prepare",c,user_event_ref="legacy",user_text="早安",recent_public=[])
            self.assertEqual(legacy["route"],"slow")
            self.assertEqual(select.call_args.args[-1],"prefetch")
        print("RC3_ROUTER "+json.dumps({"prepare_ms":ms,"snapshot_ms":result["hot_read_ms"],"explicit":"tool","legacy":"prefetch"}))

    def test_physical_top_three_source_ownership_expiry_and_feedback(self):
        for mid in ("一号卡","二号卡","三号卡","四号卡"):
            self.memory(mid)
        self.memory("他人",owner_role="third_party",importance=1)
        self.memory("未确证",owner_role="uncertain",importance=1)
        self.memory("草稿",confirmed=False,importance=1)
        self.memory("撤回",status="revoked",importance=1)
        self.memory("过期",entry_role="plan",event_date="2026-12-01",expires_at="2026-12-10",importance=1)
        self.memory("异项目",owner={"project_id":"other"},importance=1)
        self.memory("异用户",owner={"user_id":"other-user","session_id":"other"},importance=1)
        self.memory("异角色",owner={"role_id":"role-b"},importance=1)
        self.memory("彩蛋",origin="egg",importance=1)
        self.memory("隐藏",attachment_hidden=True,importance=1)
        self.memory("误记",importance=1)
        self.memory("静音",importance=1)
        flags=[change("feedback",stable_id("feedback","local-user",mid),{"target":mid,"user_id":"local-user",k:True})
               for mid,k in (("静音","mute"),("误记","wrong"))]
        self.fg.store.commit(self.ctx,dict(op_id="hide",expected_epoch=self.fg.store.current_epoch(self.ctx),changes=flags))
        hot_memory.refresh_snapshot(self.bg,self.worker)
        raw=self.ids(raw=True)
        self.assertEqual(len(raw),3)
        self.assertTrue(set(raw)<=set(("一号卡","二号卡","三号卡","四号卡")))
        self.assertEqual(raw,self.ids())
        self.assertEqual(self.ids(dict(self.ctx,project_id="other")),[])
        self.assertEqual(self.ids(dict(self.ctx,user_id="other-user")),[])
        self.assertEqual(self.ids(dict(self.ctx,role_id="role-b")),[])
        row=self.fg.store._db.execute("SELECT care_state_json FROM hot_memory_snapshots").fetchone()
        self.assertEqual(json.loads(row[0]),{})
        self.assertEqual(self.fg.store._db.execute("SELECT count(*) FROM memory_lineage WHERE heat_score>0").fetchone()[0],4)

    def test_cited_injected_only_cooldown_and_exemptions(self):
        for mid,extra in (("画夹",{}),("药物禁忌",{"importance":.95}),("车票",{"pinned":True})):
            self.memory(mid,**extra)
        hot_memory.refresh_snapshot(self.bg,self.worker)
        c,v=self.prepare("first")
        ids=[i["memory_id"] for i in v["hot_memory"]["top_memories"]]
        self.assertSetEqual(set(ids),{"画夹","药物禁忌","车票"})
        self.finish(c,"早安","画夹、药物禁忌、车票。",ids)
        panel=self.rpc(self.bg,"reply.basis",self.worker,session="main",message="first-reply")
        self.assertSetEqual({x["target"] for x in panel["items"] if x["kind"]=="热记忆"},set(ids))
        states=[]
        for i in range(3):
            c,v=self.prepare("next-"+str(i))
            states.append([x["memory_id"] for x in v["hot_memory"]["top_memories"]])
            self.assertNotIn("画夹",states[-1]);self.assertIn("车票",states[-1]);self.assertIn("药物禁忌",states[-1])
            self.finish(c,"早安")
        self.assertIn("画夹",self.ids())
        row=self.fg.store._db.execute("SELECT last_mentioned_turn,cooldown_until_turn FROM memory_lineage WHERE memory_id='画夹'").fetchone()
        self.assertEqual(row[1]-row[0],3)
        c,v=self.prepare("partial")
        self.finish(c,"早安","药物禁忌、车票。",["画夹","车票"])
        items=self.rpc(self.bg,"reply.basis",self.worker,session="main",message="partial-reply")["items"]
        self.assertEqual([x["target"] for x in items if x["kind"]=="热记忆"],["车票"])
        print("RC3_COOLDOWN "+json.dumps({"mentioned":row[0],"until":row[1],"hidden_counts":[len(x) for x in states],"recovered":True,"exempt":2}))

    def test_panel_refreshes_before_next_prepare_and_unmute_recovers(self):
        self.memory("车票")
        hot_memory.refresh_snapshot(self.bg,self.worker)
        c,_=self.prepare("say");self.finish(c,"早安","车票。",["车票"])
        payload=dict(session="main",message="say-reply",target="车票")
        rows=[]
        for action,expected in (("mute",False),("unmute",True),("wrong",False)):
            self.rpc(self.bg,"reply.basis",self.worker,action=action,**payload)
            self.assertEqual("车票" in self.ids(raw=True),expected)
            _,v=self.prepare("after-"+action)
            self.assertEqual("车票" in [r["memory_id"] for r in v["hot_memory"]["top_memories"]],expected)
            rows.append(v["hot_memory"]["snapshot_version"])
        self.assertEqual(rows,sorted(set(rows)))
        print("RC3_PANEL "+json.dumps({"versions":rows,"visible":[False,True,False]}))

    def test_completed_public_appends_advance_even_without_inner_state(self):
        self.finish({**self.ctx,"turn_id":"direct"},"收到")
        self.assertEqual(hot_memory.read_snapshot(self.bg,self.ctx)["turn_counter"],1)

    def test_append_and_cooldown_rollback_and_retry_together(self):
        self.memory("画夹")
        hot_memory.refresh_snapshot(self.bg,self.worker)
        c,_=self.prepare("retry")
        before=hot_memory.read_snapshot(self.bg,self.ctx)["turn_counter"]
        real=hot_memory.update_cooldown_on_append
        def fail_after_update(*args,**kwargs):
            real(*args,**kwargs)
            raise RuntimeError("fault injected before commit")
        p=dict(op_id="append-retry",user_event_ref="retry",user_text="早安",assistant_event_ref="retry-reply",
               assistant_message_id="retry-reply",assistant_text="画夹。",injected_hot_ids=["画夹"],completed_at=self.now)
        with patch.object(hot_memory,"update_cooldown_on_append",side_effect=fail_after_update):
            self.assertFalse(self.fg.handle(envelope("turn.append",c,p))["ok"])
        self.assertEqual(hot_memory.read_snapshot(self.bg,self.ctx)["turn_counter"],before)
        self.assertIsNone(self.bg.store.turn_by_assistant_message(c,c["session_id"],"retry-reply"))
        self.rpc(self.fg,"turn.append",c,**p)
        self.rpc(self.fg,"turn.append",c,**p)
        self.assertEqual(hot_memory.read_snapshot(self.bg,self.ctx)["turn_counter"],before+1)
        self.assertNotIn("画夹",self.ids())

    def test_service_view_and_compiled_host_share_the_byte_budget(self):
        self.memory("车票")
        hot_memory.refresh_snapshot(self.bg,self.worker)
        _,prepared=self.prepare("budget")
        fact="核对过的周五安排"
        prepared.update(route="slow",public_items=[{"speaker":"user","text":fact+"中文🙂"*100}])
        args=["node","--input-type=module","-e",
              "import {readFileSync} from 'node:fs';import {ephemeralTailContext,expressionContext} from './dsh/dist/host/expression.js';"
              "const s={prepared:JSON.parse(readFileSync(0,'utf8'))};const v=expressionContext(s,false);"
              "const t=ephemeralTailContext(s);console.log(JSON.stringify({v,bytes:Buffer.byteLength(v),tail:Buffer.byteLength(t),ids:s.injectedHotIds}));"]
        r=subprocess.run(args,cwd=ROOT,input=json.dumps(prepared),encoding="utf8",capture_output=True,check=True)
        data=json.loads(r.stdout)
        self.assertLessEqual(data["bytes"],600);self.assertIn(fact,data["v"]);self.assertEqual(data["ids"],["车票"]);self.assertLessEqual(data["tail"],300)

    def publish(self):
        profile="我叫青禾，喜欢认真倾听。"
        self.rpc(self.fg,"job.prepare",self.worker,purpose="profile")
        path=self.root/"roles/角色资料"/self.worker["role_id"]/"人设/初始设定/初始人设.md"
        path.write_text(profile,encoding="utf8")
        job=self.rpc(self.fg,"job.prepare",self.worker,purpose="profile")["job"]
        self.rpc(self.fg,"job.complete",self.worker,job_id=job["job_id"],op_id="publish",output={
            "fields":{"text":profile,"directions":[]},"evidence_refs":job["source_refs"]})

    def test_worker_uses_durable_words_handles_late_and_repeated_delivery(self):
        self.publish()
        old="你真是个笨猫。";new="谢谢你一直陪着我。"
        c0,p0=self.prepare("older",old,session_id="yesterday")
        def payload(c,p,at):
            return dict(user_event_ref=c["turn_id"],job_id=p["emotion_review_job"]["job_id"],completed_at=at)
        a=payload(c0,p0,self.now)
        def denied(c,p):
            r=self.bg.handle(envelope("emotion.settle",c,p))
            self.assertFalse(r["ok"]);self.assertEqual(r["error"]["code"],"denied")
        w0=dict(c0,origin="worker")
        denied(w0,dict(a,prepare_only=True))
        self.finish(c0,old)
        self.now="2026-12-04T10:01:00+08:00"
        c1,p1=self.prepare("newer",new,session_id="today")
        b=payload(c1,p1,self.now);w1=dict(c1,origin="worker")
        self.finish(c1,new,"这句话不能作为情绪证据。")
        denied(c1,b);denied(dict(w1,user_id="somebody-else"),b);denied(w1,dict(b,job_id="replaced"))
        job=self.rpc(self.bg,"emotion.settle",w1,**b,prepare_only=True)["job"]
        data=json.loads(job["messages"][1]["content"])
        self.assertIn("谢谢你",data["本轮直接发言"])
        self.assertNotIn("这句话不能作为情绪证据",json.dumps(data,ensure_ascii=False))
        output={"response":"replace","feelings":[{"cue":"感谢","label":"开心","intensity":2,"quote":"谢谢你一直陪着我","reason":"对方感谢我的陪伴"}]}
        b=dict(b,output=output,basis_id=job["job_id"])
        before=self.rpc(self.bg,"emotion.settle",w1,**b)
        self.assertEqual(before["status"],"settled")
        mood=self.fg.store.role_mind(self.ctx)["mood"]
        self.assertTrue(mood["items"],mood)
        self.assertEqual(mood["changed_at"],self.now)
        self.assertIn("开心",hot_memory.read_snapshot(self.fg,{**self.ctx,"at":self.now})["mood"]["emotion_tone"])
        self.assertIn("开心",(self.root/"roles/角色资料/role-a/情绪/当前情绪.md").read_text("utf8"))
        self.assertEqual(self.rpc(self.bg,"emotion.settle",w0,**a,output={"decision":"ease"})["status"],"stale")
        self.assertEqual(self.rpc(self.bg,"emotion.settle",w1,**b),before)
        self.assertEqual(self.fg.store.role_mind(self.ctx)["mood"],mood)
        print("RC3_AFFECT "+json.dumps({"old":"stale","new":"settled","duplicate":"idempotent","precommit_denied":True,"same_owner_checked":True}))

    def test_deleted_role_is_denied_in_fresh_worker_process(self):
        admin=lambda **p:self.rpc(self.fg,"role.manage",self.worker,**p)
        state=admin(action="create",name="临时角色",revision=admin(action="list")["revision"])
        role=state["active"]
        self.ctx["role_id"]=self.worker["role_id"]=role
        self.publish()
        c,v=self.prepare("retired","谢谢你一直陪着我。");self.finish(c,"谢谢你一直陪着我。")
        p=dict(user_event_ref="retired",job_id=v["emotion_review_job"]["job_id"],completed_at=NOW)
        worker={**c,"origin":"worker"}
        self.assertIsNone(self.bg.role_catalog)
        self.assertTrue(self.rpc(self.bg,"emotion.settle",worker,**p,prepare_only=True)["job"])
        warn=admin(action="warn",id=role,revision=state["revision"])
        admin(action="delete",id=role,name=warn["name"],token=warn["token"])
        req=envelope("emotion.settle",worker,{**p,"output":{"decision":"hold"}})
        r=subprocess.run([sys.executable,"-B","-X","utf8","-m","persona_memory","serve","--db",str(self.root/"memory.db"),
                          "--workspace",str(self.root/"roles")],input=json.dumps(req)+"\n",encoding="utf8",capture_output=True,cwd=ROOT,
                          timeout=20,env={**os.environ,"PYTHONDONTWRITEBYTECODE":"1"})
        self.assertEqual(r.returncode,0)
        self.assertEqual(json.loads(r.stdout)["error"]["code"],"denied")
        self.assertEqual(self.fg.store._db.execute("select count(*) from hot_memory_snapshots where role=?",(role,)).fetchone()[0],0)
