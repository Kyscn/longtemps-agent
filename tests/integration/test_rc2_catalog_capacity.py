"""Librarian visibility and worker archive authority through the ordinary service."""
from datetime import datetime,timedelta
import unittest
from unittest.mock import patch

from persona_memory.app.common import change,stable_id
from persona_memory.app.demo import context
from persona_memory.app.librarian import catalog_subject
import test_media_families as fixture


class CatalogAndCapacityTests(unittest.TestCase):
    setUp=fixture.MediaFamilyTests.setUp
    ref=fixture.MediaFamilyTests.ref
    prepare=fixture.MediaFamilyTests.prepare
    capture=fixture.MediaFamilyTests.capture
    chart=fixture.MediaFamilyTests.chart
    rows=fixture.MediaFamilyTests.rows

    def head(self,key):
        return self.story.service.store.attachment_head(self.story.worker,key)

    def library(self,user="local-user"):
        lobby=dict(context("lobby-"+user),user_id=user)
        sid=self.story.rpc("session.egg",lobby,{"action":"enter","op_id":"enter-"+user})["egg_session_id"]
        return dict(context(sid,1,"egg"),user_id=user)

    def edit(self,ctx,items):
        store=self.story.service.store
        c={**ctx,"at":self.story.at.isoformat()}
        epoch=store.current_epoch(c)
        return store.commit(c,{"op_id":stable_id("test",epoch,items),"expected_epoch":epoch,"changes":items})

    def test_catalog_inventory_and_specific_entity_end_to_end(self):
        self.story.at=datetime.fromisoformat("2026-12-02T05:54:00+00:00")
        self.prepare([self.ref("港口来信.txt","0.4.2-rc.14 在港口给猫留了棉毯。".encode())])
        uploaded=self.capture()["memory_id"]
        self.story.append(self.owner,"chat/1","附件给你。","收到了。")
        ctx=self.library()
        broad=["长期记忆里有什么？","长期记忆里有哪些条目？","长期记忆里有几条记录？","长期记忆里有多少份资料？",
               "长期记忆里有哪些关于猫的记录？","长期记忆里有几条关于 0.4.2-rc.14 的记录？",
               "长期记忆里有关于什么的记录吗？","长期记忆里有关于的信息吗？","馆藏里有什么内容？","长期记忆里有附件吗？"]
        for i,text in enumerate(broad):
            with self.subTest(text=text):
                self.assertEqual(catalog_subject(text),"")
                ctx={**ctx,"turn_id":f"inventory/turn-{i}"}
                ref=f"inventory/{i}"
                with patch("persona_memory.app.librarian.located",side_effect=AssertionError("unexpected forced lookup")):
                    result=self.story.prepare(ctx,ref,text)
                self.assertFalse(result.get("egg_verified_answer"))
                if i<3:
                    materials=[m["content"] for m in result["egg_job"]["messages"] if m.get("source")=="active_item"]
                    self.assertIn("港口来信",str(materials))
                result=self.story.rpc("egg.library",ctx,{"user_event_ref":ref,"shelf":"documents","action":"search","query":"猫"})
                self.assertTrue(result["documents"])
        for i,(q,want) in enumerate([("长期记忆里有关于猫的记录吗？","猫"),("长期记忆里有猫吗？","猫"),
                                     ("「猫」在长期记忆里吗？","猫"),("0.4.2-rc.14在长期记忆里吗","0.4.2-rc.14"),
                                     ("查一下 0.4.2-rc.14 在哪个工作区里","0.4.2-rc.14")]):
            with self.subTest(text=q):
                self.assertEqual(catalog_subject(q),want)
                ctx={**ctx,"turn_id":f"specific/turn-{i}"}
                actual=self.story.prepare(ctx,"specific/"+str(i),q)["egg_verified_answer"]
                for word in (want,"虚构项目","2026-12-02 13:54","本地时间"):self.assertIn(word,actual)

        visitor=self.library("other-user")
        foreign=self.story.prepare(visitor,"visitor/1","长期记忆里有什么？")
        self.assertNotIn("港口来信",str(foreign["egg_job"]["messages"]))
        flag=change("feedback",stable_id("feedback","local-user",uploaded),{"user_id":"local-user","target":uploaded,"mute":True})
        self.edit(self.story.worker,[flag])
        current={**ctx,"turn_id":"inventory/hidden"}
        withheld=self.story.prepare(current,"inventory/hidden","长期记忆里有哪些条目？")
        self.assertNotIn("港口来信",str(withheld["egg_job"]["messages"]))

    def test_archive_shelf_family_owner_time_and_source_controls(self):
        self.story.at=datetime.fromisoformat("2026-12-02T05:54:00+00:00")
        self.chart()
        keys=[self.mid,*self.head(self.mid)["chunk_ids"]]
        target=keys[-1]
        worker=self.story.worker
        self.edit(worker,[change("memories",target,{**self.rows()[target],"storage":"archived"})])
        def shelves(c):
            ref="list-"+c["user_id"]
            self.story.prepare(c,ref,"长期记忆里有哪些条目？")
            def get(shelf,key=None):
                action={"id":key,"action":"read"} if key else {"query":fixture.VERSION,"action":"search"}
                return self.story.rpc("egg.library",c,{"user_event_ref":ref,"shelf":shelf,**action})["documents"]
            return get
        get=shelves(self.library())
        visible=get("archive")
        self.assertTrue(visible)
        for key in keys:
            item=get("archive",key)[0]
            self.assertIn("视觉模型识别",item["text"])
            self.assertIn(fixture.VERSION,item["text"])
            self.assertIn("13:54",item["sources"][0]["at"])
            if key!=self.mid:self.assertIn(self.head(key)["body"],item["text"])
        self.assertEqual(get("documents"),[])
        self.assertEqual(shelves(self.library("other-user"))("archive"),[])
        for flag in ("mute","wrong"):
            for source in (target,"chat/1"):
                fk=stable_id("feedback","local-user",source)
                value={"user_id":"local-user","target":source}
                self.edit(worker,[change("feedback",fk,{**value,flag:True})])
                self.assertEqual(get("archive"),[])
                self.edit(worker,[change("feedback",fk,{**value,flag:False})])
                self.assertTrue(get("archive"))
        for unavailable in (None,{"missing":True},{"restricted":True}):
            with patch.object(self.story.service.store,"mood_witness",return_value=unavailable):
                self.assertEqual(get("archive"),[])

        specific=self.library("archive-reader")
        denied=self.story.prepare(specific,"archive/miss","查存封记忆中的「海港评测」附件")
        self.assertNotIn("13:54",str(denied.get("egg_verified_answer","")))
        c=self.library()
        c={**c,"turn_id":"archive/detail"}
        checked=self.story.prepare(c,"archive/detail","请查存封记忆中的「"+fixture.VERSION+"」，告诉我来源时间。")
        self.assertIn("存封附件",checked["egg_verified_answer"])
        self.assertIn("2026-12-02 13:54",checked["egg_verified_answer"])

    def test_worker_capacity_can_move_foreign_family_but_cannot_edit_or_restore_it(self):
        self.owner={**self.owner,"user_id":"other-user"}
        self.chart()
        keys=[self.mid,*self.head(self.mid)["chunk_ids"]]
        worker={**self.story.worker,"user_id":"local-user"}
        other={**self.owner,"origin":"main"}
        cross_main={**other,"user_id":"local-user"}
        row=self.rows()[keys[-1]]
        store=self.story.service.store
        def denied(ctx,items):
            epoch=store.current_epoch(ctx)
            with self.assertRaisesRegex(ValueError,"无权|归属"):self.edit(ctx,items)
            self.assertEqual(store.current_epoch(ctx),epoch)
        for c in (worker,cross_main):
            for flag in ("mute","wrong"):
                denied(c,[change("feedback",stable_id("feedback","other-user",keys[-1]),
                                 {"user_id":"other-user","target":keys[-1],flag:True})])
            denied(c,[{"collection":"memories","key":keys[-1],"operation":"retire"}])
            denied(c,[change("memories",keys[-1],{**row,"body":"非法改写"})])
            denied(c,[change("memories",keys[-1],{**row,"storage":"archived"})])
        self.story.at+=timedelta(days=1200)
        self.story.service.capacity.update(capacity_mode="count",high_water=2,low_water=1,max_moves=1)
        r=self.story.maintain()
        self.assertEqual(r["moved"],1)
        self.assertTrue(all(self.head(k)["storage"]=="archived" for k in keys))
        for c in (worker,cross_main):
            denied(c,[change("memories",self.mid,{**self.head(self.mid),"storage":"active"})])
        self.edit(other,[change("memories",self.mid,{**self.head(self.mid),"storage":"active"})])
        self.assertTrue(all(self.head(k)["storage"]=="active" for k in keys))

    def test_orphan_archive_and_atomic_rejection_of_forged_worker_changes(self):
        self.owner={**self.owner,"user_id":"other-user"}
        self.chart()
        worker={**self.story.worker,"user_id":"local-user","at":self.story.at.isoformat()}
        owner={**self.owner,"at":worker["at"]}
        key=self.head(self.mid)["chunk_ids"][0]
        row=self.head(key)
        store=self.story.service.store
        mig=change("migrations",stable_id("move",key,row["revision"]),{"reason":"容量整理","memory_id":key,"at":worker["at"]})
        for payload in ({"body":"篡改"},{"attachment":{**row["attachment"],"source_user":"local-user"}},
                        {"status":"revoked"},{"attachment_hidden":True}):
            move=change("memories",key,{**row,"storage":"archived","archive_reason":"容量整理","archived_at":worker["at"],**payload})
            with self.assertRaises(ValueError):self.edit(worker,[mig,move])
            self.assertEqual(self.head(key)["storage"],"active")
            self.assertNotIn(mig["key"],store.records(worker,"migrations"))
        # Model an existing orphan with a missing parent using a normal owner write.
        orphan={**row,"parent_id":"media-absent"}
        self.edit(owner,[change("memories",key,orphan)])
        self.edit(owner,[change("memories",key,{**self.head(key),"storage":"archived"})])
        self.assertEqual(self.head(key)["storage"],"archived")
        self.assertEqual(self.head(self.mid)["storage"],"active")
