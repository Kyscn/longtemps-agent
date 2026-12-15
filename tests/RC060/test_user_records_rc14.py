"""I10 uses public RPCs, independently checks SQLite, and simulates a stale index."""
import json
import sqlite3
import tempfile
import unittest
from contextlib import closing
from pathlib import Path
from unittest.mock import patch

from persona_memory.app import hot_memory, user_records
from persona_memory.app.common import change, stable_id
from persona_memory.app.conversation import profile_snapshot
from persona_memory.app.service import Service
from persona_memory.persona.render import entry_live, render_profile
from persona_memory.retrieval.query import build_query
from persona_memory.store import network
from test_dual_channel_and_prewarm import mock_model
from test_selection_invariants import card, ids, select_rows


AT = "2026-10-01T12:00:00+00:00"
BODY = "我把陶瓷风铃收在木柜的第二层。"


class UserRecords(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        root = Path(tmp.name)
        self.s = Service(root/"memory.sqlite3", root/"roles", clock=lambda: AT)
        self.addCleanup(self.s.close)
        self.s.embedding.request = mock_model
        self.ctx = dict(role_id="role-one", session_id="s", user_id="u", turn_id="turn", origin="main",
                        project_id="studio", at=AT,audience_context="private",local_judgment="ok")
        self.store = self.s.store
        self.n = 0

    def rpc(self, name, c, payload):
        reply = self.s.handle(dict(type="request", contract="1.0", request_id="i10", method=name, context=c, payload=payload))
        self.assertTrue(reply["ok"], (name, reply))
        return reply["result"]

    def append(self, text, *, answer="收到。", ctx=None, **flags):
        self.n += 1
        c = {**(ctx or self.ctx), "turn_id": str(self.n)}
        ref = "u" + str(self.n)
        p = dict(op_id="append-"+ref, user_event_ref=ref, user_text=text, assistant_event_ref="a"+ref,
                 assistant_message_id="message-"+ref, assistant_text=answer, completed_at=AT, public=True)
        p.update(flags)
        result = self.rpc("turn.append", c, p)
        return ref, result

    def worker(self):
        return {**self.ctx, "origin": "worker"}

    def all_heads(self, ctx=None):
        with self.store._transaction() as db:
            return self.store._records(db, (ctx or self.ctx)["role_id"], "memories")

    def raw(self, ref, ctx=None):
        return [m for m in self.all_heads(ctx).values() if m.get("user_record") and m["source"]["ref"] == ref]

    def save(self, edits, links=()):
        epoch = self.store.current_epoch(self.ctx)
        return self.store.commit(self.worker(), dict(op_id=f"write-{epoch}", expected_epoch=epoch,
                                 changes=edits, network_links=list(links)))

    def formal(self, ref, body=BODY, name="formal"):
        raw = self.raw(ref)[0]
        m = {k: v for k, v in raw.items() if k not in ("utter_part", "user_record")}
        m.update(memory_id=name, body=body)
        self.save([change("memories", name, m)])
        return name

    def action(self, kind, words, hint, **params):
        self.n += 1
        c = {**self.ctx, "session_id":"manage", "turn_id":str(self.n)}
        ref = "manage-"+str(self.n)
        self.rpc("turn.prepare", c, dict(user_event_ref=ref, user_text=words, recent_public=[]))
        return self.rpc("memory.action", c, dict(user_event_ref=ref, op_id=ref, action=kind,
                        target_hint=hint, **params))

    def visible(self, ctx=None):
        c = ctx or self.ctx
        return set(self.store.records(c, "memories"))

    def vectorize(self, ctx=None):
        result = self.s.embedding.backfill(self.store, ctx or self.worker())
        self.assertEqual(result["remaining"], 0)

    def test_I10a_atomic_literal_append_and_witness(self):
        for body in ("我养了三只猫", "I keep two doves.", "I keep my old sneakers under my bed. Can you give me tips?",
                     ("山坡的小屋挂着风铃，屋后有一条长满蕨草的小径。" * 31)):
            with self.subTest(body=body[:24]):
                ref, result = self.append(body)
                rows = self.raw(ref)
                self.assertTrue(result["check_vectors"])
                self.assertTrue(1 <= len(rows) <= 4)
                for row in rows:
                    self.assertTrue(row["body"] in body and len(row["body"].encode()) <= 336)
                    self.assertEqual(row["evidence_refs"], [ref])
                    self.assertEqual((row["speaker"], row["source"]["speaker"], row["owner_role"]), ("user",)*3)
                    self.assertNotIn("assistant_record", row)
                    self.assertEqual(row["memory_id"], stable_id("utter", self.ctx["role_id"], result["turn_ref"], ref, row["utter_part"]))
                with self.store._transaction() as db:
                    epochs = db.execute("SELECT DISTINCT epoch FROM versions WHERE role=? AND (key=? OR key=?)",
                        (self.ctx["role_id"], result["turn_ref"], rows[0]["memory_id"])).fetchall()
                    self.assertEqual(len(epochs), 1)
        spec = build_query("Where did I say I keep my old sneakers?", {"at": AT}, [])
        spec.update(natural_recall=True, requires_user_witness=True)
        result = self.store.active_candidates(self.ctx, spec, AT)
        self.assertTrue(any("under my bed" in r["memory"]["body"] and r["memory"].get("user_record") for r in result))
        before = self.store.current_epoch(self.ctx)
        with patch.object(user_records, "stage", side_effect=ValueError("abort")):
            with self.assertRaises(AssertionError):
                self.append("这是一条必须整体回滚的公开发言。")
        self.assertEqual(self.store.current_epoch(self.ctx), before)
        self.assertFalse(any("整体回滚" in t["user_text"] for t in self.store.records(self.ctx,"turns").values()))

    def test_I10b_public_privacy_noise_and_command_gates(self):
        forbidden = ["谢谢，谢谢！", "OK, thanks!", "收到", "你也喜欢吗？", "Where is the box?",
                     "请问，你住在哪里？", "顺便问一下，你养过什么动物？", "Please, can you give me tips?",
                     "我希望你把以前的地址彻底忘掉。", "关于我以前的地址全部忘掉。", "我以前的地址忘掉。", "我住在市中心，请帮我记住。还是忘掉这件事吧。",
                     "忘掉我住在海边小区的事情。", "不要再记住我家里的地址。", "你记错了，我没说过这件事。",
                     "取消置顶我的备用地址。", "/egg 这段话属于私下发言",
                     *("我的凭据在 "+k for k in ("sk-"+"x"*12, "AIza"+"x"*20, "ghp_"+"x"*20, "AKIA"+"X"*14,
                        "Bearer "+"placeholder", "PRIVATE KEY", ".env", ".credentials.yaml", "credentials.json",
                        "id_rsa", "api_key", "secret_key", "access_token", "password"))]
        for text in forbidden:
            self.assertEqual(user_records.chunks(text), [], text)
        for fact in ("我通常把工作群置顶，以便及时看到消息。", "今晚我撤回了一条群聊天消息。"):
            self.assertEqual(user_records.chunks(fact), [fact])
        self.assertEqual(user_records.chunks("我的行李放在门边，你能帮我记住吗？"), ["我的行李放在门边"])
        for flags in ({"public":False}, {"sensitive":True}, {"local_only":True}, {"care_source":True},
                      {"attachment_refs":["file"]}, {"pasted_text_captured":True}):
            ref, _ = self.append(BODY, **flags)
            self.assertFalse(self.raw(ref))
        ref, _ = self.append("我想结束自己的生命。")
        self.assertFalse(self.raw(ref))
        ref, _ = self.append(BODY)
        turn = self.store.records(self.ctx, "turns")[self.raw(ref)[0]["source"]["turn_ref"]]
        for key, value in (("origin","egg"),("completed",False),("local_only",True),("care_source",True),
                           ("sensitive",True),("pasted_text_captured",True),("attachment_refs",["file"])):
            edits = []
            user_records.stage({**turn, key:value}, {"public":True}, {}, self.s.snapshot(self.ctx), edits, [])
            self.assertEqual(edits, [])
        edits = []
        user_records.stage(turn, {"public":True}, {"attachment_refs":["file"]}, self.s.snapshot(self.ctx), edits, [])
        self.assertEqual(edits, [])
        self.assertEqual(user_records.chunks("我把陶瓷风铃放在木柜里。你喜欢吗？"), ["我把陶瓷风铃放在木柜里。"])

    def test_I10c_views_and_management(self):
        ref, _ = self.append(BODY, answer="The sunshine was bright outside the window.")
        ref2, _ = self.append("我想再听一遍陶瓷风铃的声音。")
        raw = self.raw(ref)[0]
        worker = self.worker()
        self.assertFalse(profile_snapshot(self.s, worker, self.s.snapshot(worker))["memories"])
        self.assertEqual(self.rpc("job.status", worker, {})["long_term"], 0)
        hot_memory.refresh_snapshot(self.s, self.ctx)
        self.assertFalse(hot_memory.read_snapshot(self.s, self.ctx)["top_memories"])
        snap = profile_snapshot(self.s, self.ctx, self.s.snapshot(self.ctx))
        entry = dict(scope="habit", text="总是提到风铃。", source_refs=[ref, ref2], memory_ids=[raw["memory_id"]])
        snap["profiles"]["current"] = {"entries":[entry]}
        self.assertFalse(entry_live(entry, snap, AT))
        self.assertNotIn(entry["text"], render_profile(snap, AT)["text"])
        self.assertEqual(self.store.active_plans(self.ctx, AT), [])
        self.assertEqual(self.store.named_fact_candidates(self.ctx, {"named_fact":("风铃","位置")}, AT), ([],[]))
        self.formal(ref)
        self.assertEqual(self.action("pin", "请置顶"+BODY, BODY)["state"], "ready")
        self.assertTrue(self.all_heads()["formal"]["pinned"])
        self.assertFalse(self.raw(ref)[0]["pinned"])

    def test_I10c_same_source_competes_and_complements(self):
        def pair(raw_text, formal_score, raw_score):
            a = card("m-a","user","The cobalt spindle is safe.",formal_score)
            b = card("utter-b","user",raw_text,raw_score,user_record=True)
            for r in (a,b):
                r["memory"]["source"]["user_event_ref"]="shared"
            return [a,b]
        spec = {"query_text":"cobalt spindle drawer"}
        for weights, winner in [((2,1),"m-a"), ((1,2),"utter-b")]:
            rows=pair("The cobalt spindle is safe.",*weights)
            self.assertEqual(ids(select_rows(rows,spec=spec,cosines={winner:.98})),[winner])
        rows=pair("The cobalt spindle is in the drawer.",2,1)
        self.assertEqual(set(ids(select_rows(rows,spec=spec))),{"m-a","utter-b"})
        first=select_rows([rows[0]],spec=spec,phase="prefetch")
        repeated=pair("The cobalt spindle is safe.",2,1)[1]
        self.assertNotIn("utter-b",ids(select_rows([repeated],spec=spec,seen=first["seen_updates"])))

    def test_I10d_panel_mute_wrong_and_conversation_mute(self):
        ref, result = self.append(BODY+"木柜原本是松木做的。")
        formal = self.formal(ref)
        sibling = self.formal(ref,"木柜原本是松木做的。","independent")
        mid = self.raw(ref)[0]["memory_id"]
        other, _ = self.append("我在厨房的窗边种了一盆香草。")
        other_mid = self.raw(other)[0]["memory_id"]
        key = result["turn_ref"]
        turn = self.store.records(self.ctx,"turns")[key]
        self.save([change("turns",key,{**turn,"assistant_text":"你"+BODY[1:],
            "memory_basis":[{"kind":"长期记忆","target":formal,"ref":ref}]})],
            [dict(src_mid=mid,dst_mid=sibling,edge_type=network.RELATES_TO)])
        for flag in ("mute","wrong"):
            def panel(action):
                return self.rpc("reply.basis", self.worker(), dict(session="s",message="message-"+ref,target=formal,action=action))
            panel(flag)
            self.assertNotIn(mid, self.visible())
            self.assertIn(sibling, self.visible())
            query = build_query("我说过木柜是什么材料的吗？", {"at":AT}, [])
            query.update(natural_recall=True, requires_user_witness=True)
            hits = {r["memory"]["memory_id"] for r in self.store.active_candidates(self.ctx,query,AT)}
            self.assertIn(sibling, hits)
            self.assertNotIn(mid, hits)
            self.assertNotIn(formal, hits)
            self.assertIn(other_mid, self.visible())
            with self.store._transaction() as db:
                self.assertFalse(network.neighbors_1hop(db,self.ctx["role_id"],[mid]))
            panel("un"+flag)
            self.assertIn(mid,self.visible())
        self.assertEqual(self.action("revoke", "别再提"+BODY, BODY)["state"], "ready")
        self.assertNotIn(mid,self.visible())
        self.assertIn(sibling,self.visible())

    def test_I10d_raw_feedback_disables_all_raw_siblings_only(self):
        ref,_=self.append(("我把铜铃挂在楼梯旁边。" * 22)+("田野的稻谷已经渐渐转成金色。" * 20))
        raws=self.raw(ref)
        self.assertGreater(len(raws),1)
        formal=self.formal(ref)
        self.save([change("feedback","feedback-x",dict(target=raws[0]["memory_id"],user_id="u",mute=True))])
        self.assertFalse({r["memory_id"] for r in raws} & self.visible())
        self.assertIn(formal,self.visible())
        self.save([change("feedback","feedback-x",dict(target=raws[0]["memory_id"],user_id="u",mute=False))])
        self.assertTrue({r["memory_id"] for r in raws} <= self.visible())

    def test_I10d_terminal_retirement_and_stale_index_interlock(self):
        for op in ("revoke","correct","superseded"):
            with self.subTest(op=op):
                body=op+"，"+BODY
                ref,_=self.append(body)
                formal=self.formal(ref,body,"card-"+op)
                raw=self.raw(ref)[0]
                mid=raw["memory_id"]
                self.vectorize()
                with self.store._transaction() as db:
                    active=tuple(db.execute("SELECT * FROM active_docs WHERE key=?",(mid,)).fetchone())
                    self.assertTrue(db.execute("SELECT 1 FROM memory_vectors WHERE memory_id=?",(mid,)).fetchone())
                if op=="superseded":
                    self.save([change("memories",formal,{**self.all_heads()[formal],"status":op})])
                elif op=="revoke":
                    self.assertEqual(self.action(op,"撤回"+body,body)["state"],"ready")
                else:
                    new="陶瓷风铃现在挂在门边。"
                    self.assertEqual(self.action(op,"更正"+body+"改为"+new,body,fields={"body":new})["state"],"ready")
                    self.assertEqual(self.all_heads()[formal]["body"],new)
                self.assertEqual(self.all_heads()[mid]["status"],"revoked" if op=="revoke" else "superseded")
                raw_revision = self.all_heads()[mid]["revision"]
                with self.store._transaction(True) as db:
                    for table,col in (("active_fts","key"),("active_docs","key"),("memory_vectors","memory_id")):
                        self.assertFalse(db.execute(f"SELECT 1 FROM {table} WHERE {col}=?",(mid,)).fetchone())
                    # Simulate a migrated or stale materialized row with an apparently live slice.
                    db.execute("INSERT INTO active_docs VALUES (?,?,?,?,?,?)",active)
                    # Also revert the raw head, so only the formal card's durable
                    # provenance can enforce the independent read barrier.
                    stale = dict(raw, status="current")
                    keys = (self.ctx["role_id"], mid, raw_revision)
                    original = db.execute("SELECT value FROM versions WHERE role=? AND collection='memories' AND key=? AND revision=?",keys).fetchone()[0]
                    sql = "UPDATE versions SET value=? WHERE role=? AND collection='memories' AND key=? AND revision=?"
                    db.execute(sql,(json.dumps(stale),*keys))
                    self.assertIsNone(self.store._speaker_projection(db,self.ctx)(raw))
                    self.assertIsNone(self.store._candidate_pool(db,self.ctx,AT).get(mid))
                    db.execute(sql,(original,*keys))
                    db.execute("DELETE FROM active_docs WHERE key=?",(mid,))
                self.assertEqual(user_records.backfill_user_records(self.s,self.worker())["added"],0)

    def test_I10e_role_backup_delete_fences_and_project_user_scope(self):
        def manage(action, **kwargs):
            return self.rpc("role.manage", self.worker(), {"action":action, **kwargs})
        first=manage("list")
        self.append(BODY)
        second=manage("create",revision=first["revision"],name="第二个角色")
        role=second["active"]
        c={**self.ctx,"role_id":role}
        ref,_=self.append("我把棉布裁成了四块方形。",ctx=c)
        raw=self.raw(ref,c)[0]
        key=raw["memory_id"]
        self.assertEqual(raw["scope"],"project")
        self.vectorize({**c,"origin":"worker"})
        for ctx in ({**c,"project_id":"archive"},{**c,"user_id":"visitor"},self.ctx):
            self.assertNotIn(key,self.visible(ctx))
        backup=manage("backup",id=role,revision=second["revision"])["path"]
        tables=(("active_docs","key"),("active_fts","key"),("memory_vectors","memory_id"),("memory_source_keys","key"))
        with closing(sqlite3.connect(Path(backup)/"memory.sqlite3")) as db:
            self.assertEqual(db.execute("SELECT DISTINCT role FROM versions").fetchall(),[(role,)])
            for table,col in tables:
                self.assertTrue(db.execute(f"SELECT 1 FROM {table} WHERE role=? AND {col}=?",(role,key)).fetchone())
        state=manage("switch",id=self.ctx["role_id"],revision=second["revision"])
        token=manage("warn",id=role,revision=state["revision"])["token"]
        manage("delete",id=role,token=token,name="第二个角色")
        with self.store._transaction(True) as db:
            for table,_ in (*tables,("versions","key"),("heads","key")):
                self.assertFalse(db.execute(f"SELECT 1 FROM {table} WHERE role=?",(role,)).fetchone())
            with self.assertRaises(sqlite3.IntegrityError):
                db.execute("INSERT INTO roles VALUES (?,0)",(role,))

    def test_I10f_backfill_is_idempotent_and_legacy_fails_closed(self):
        with patch.object(user_records,"stage"):
            allowed,_=self.append(BODY)
            private,_=self.append("这是一条非公开的完整发言。",public=False)
            muted,_=self.append("我家木桌左边有一只陶碗。")
        self.save([change("feedback","b",dict(target=muted,user_id="u",mute=True))])
        self.assertEqual(user_records.backfill_user_records(self.s,self.worker(),legacy_public_refs=[private]),
                         {"added":1,"check_vectors":True})
        self.assertEqual(len(self.raw(allowed)),1)
        self.assertFalse(self.raw(private) or self.raw(muted))
        before=self.store.current_epoch(self.ctx)
        for _ in range(2):
            self.assertEqual(user_records.backfill_user_records(self.s,self.worker()),{"added":0,"check_vectors":False})
        self.assertEqual(before,self.store.current_epoch(self.ctx))

        # These old formal cards have never had an utterance index. A retry
        # must not reconstruct the retired or currently muted detail.
        with patch.object(user_records,"stage"):
            refs = {state:self.append("外廊的几盏灯已经擦干净了。"+state)[0]
                    for state in ("revoked","superseded","correct","mute","wrong")}
            proof, proof_turn = self.append("我在窗边摆上了旧唱片。",answer="The window overlooks the orchard.")
            unknown, unknown_turn = self.append("另一条历史发言缺少可核实的公开标志。")
        updates = []
        for state, ref in refs.items():
            source = {**self.ctx, "speaker":"user", "ref":ref, "user_event_ref":ref}
            mid = "prior-"+state
            formal = dict(role_id=self.ctx["role_id"],memory_id=mid,body="外廊的灯已经擦干净了。",
                          source=source,evidence_refs=[ref],kind="fact",storage="active",
                          status=state if state in ("revoked","superseded") else "current")
            if state=="correct":
                formal["action_history"]=[{"action":"correct","user_event_ref":"later"}]
            if state in ("mute","wrong"):
                updates.append(change("feedback","flag-"+state,dict(target=mid,user_id="u",**{state:True})))
            updates.append(change("memories",mid,formal))
        for info in (proof_turn, unknown_turn):
            turn_key=info["turn_ref"]
            old=self.store.records(self.ctx,"turns")[turn_key].copy()
            old.pop("user_record_public")
            updates.append(change("turns",turn_key,old))
        self.save(updates)
        originals={k:v for k,v in self.all_heads().items() if k.startswith("prior-")}
        self.assertEqual(user_records.backfill_user_records(self.s,self.worker())["added"],1)
        self.assertEqual(len(self.raw(proof)),1)
        self.assertFalse(self.raw(unknown))
        self.assertTrue(all(not self.raw(ref) for ref in refs.values()))
        self.assertEqual({k:self.all_heads()[k] for k in originals},originals)
        self.save([change("feedback","flag-mute",dict(target="prior-mute",user_id="u",mute=False))])
        self.assertEqual(user_records.backfill_user_records(self.s,self.worker())["added"],1)
        self.assertEqual(len(self.raw(refs["mute"])),1)
        self.assertEqual(user_records.backfill_user_records(self.s,self.worker())["added"],0)
