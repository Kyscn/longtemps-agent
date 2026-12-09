"""Rehearse a fixed week through the public RPC and real SQLite/export code."""
from datetime import datetime,timedelta
from pathlib import Path
from tempfile import TemporaryDirectory
from time import perf_counter

from .demo import Story,context,creation


def week():
    start=datetime(2026,12,7,12).astimezone()
    steps=[]
    with TemporaryDirectory(prefix="dsh-week-") as directory:
        story=Story(Path(directory))
        def step(day,key,title,action):
            story.at=start+timedelta(days=day-1,minutes=len(steps))
            before=perf_counter()
            try:
                passed,detail=action()
            except (RuntimeError,ValueError,KeyError,OSError) as exc:
                passed,detail=False,"本地回放未完成此步骤。"+str(exc)[:160]
            steps.append({"day":day,"id":key,"title":title,"detail":detail,"passed":bool(passed),
                          "ms":round((perf_counter()-before)*1000,1)})

        def talk(text,project="纸鸢",sid="studio",role="role-a",answer=None):
            ref=f"week-{story.counter}"
            ctx=dict(context(sid,story.counter),role_id=role,project_id=project,project_name=project)
            data=story.rpc("turn.prepare",ctx,{"user_event_ref":ref,"user_text":text,"recent_public":[],
                           "with_inner_state":True,"allow_direct_answer":True})
            response=answer or (data.get("followup") or {}).get("question") or data.get("exact_answer") or "我听到了。"
            story.rpc("turn.append",ctx,{"op_id":"append-"+ref,"user_event_ref":ref,"user_text":text,
                      "assistant_event_ref":ref+"-reply","assistant_message_id":ref+"-message",
                      "assistant_text":response,"completed_at":story.at.isoformat()})
            return data,ref

        def profiles():
            for role,name in (("role-a","青禾"),("role-b","青墨")):
                worker=dict(story.worker,role_id=role)
                story.rpc("job.prepare",worker,{"purpose":"profile"})
                text="我叫"+name+"。"
                (story.workspace/"角色资料"/role/"人设/初始设定/初始人设.md").write_text(text,encoding="utf8")
                job=story.rpc("job.prepare",worker,{"purpose":"profile"})["job"]
                story.rpc("job.complete",worker,{"op_id":"publish-"+job["job_id"],"job_id":job["job_id"],
                          "output":{"fields":{"text":text,"directions":[]},"evidence_refs":job["source_refs"]}})
                story.rpc("maintenance.run",worker,{"reason":"manual"})
            p,_=talk("我周三要去面试。")
            return p["roleplay_active"] and "青禾" in p["profile_text"],"青禾在纸鸢项目听到周三面试的计划。"

        fact="苔桥展厅插件验收的编号定为「0846」。"
        pending={}
        def queue():
            _,pending["ref"]=talk(fact,sid="gallery")
            pending["job"]=story.job("extract",source_session_id="gallery")
            return story.rpc("job.status",story.worker,{})["pending"]==2,"两轮原话已保存，提取任务尚未提交时关闭服务。"

        def recover():
            story.restart()
            job=story.job("extract",source_session_id="gallery")
            proposal=creation(pending["ref"],fact,"fact",fact,[("苔桥展厅插件验收","acceptance_number","0846")],entities=["苔桥展厅插件验收"])
            story.complete(job,{"proposals":[proposal]})
            story.extract("studio",[])
            story.maintain()
            story.restart()
            story.maintain()
            file,meta=story.memory_file("0846")
            status=story.rpc("job.status",story.worker,{})
            ok=(file.startswith("长期记忆") and meta["source"]["project_name"]=="纸鸢" and
                status["pending"]==status["pending_exports"]==0 and status["long_term"]==1)
            return ok,"重开服务后完成整理，再次重启时仍只有一份正文。来源项目为纸鸢，编号含前导零。"

        def isolation():
            p,_=talk("苔桥展厅的验收编号是什么？只报编号。","松石","other-role","role-b")
            ok="青墨" in p["profile_text"] and not p.get("followup") and "0846" not in str(p)
            return ok,"青墨无法查到青禾的编号和面试计划。"

        def retrieve():
            p,_=talk("苔桥展厅的验收编号是什么？只报编号。","夜航","lookup")
            return (p.get("verified_answer") or {}).get("value")=="0846","在夜航项目的新对话查纸鸢项目的验收编号，预期为 0846。"

        def greeting(text,expect,project="松石",sid="rest"):
            p,ref=talk(text,project,sid)
            ask=p.get("followup")
            if expect and ask:
                receipt=story.rpc("reply.basis",story.worker,{"session":sid,"message":ref+"-message"})
                return (ask["topic"]=="面试" and any(i["project"] in ("纸鸢","松石") and "面试" in i["quote"]
                        for i in receipt["items"])),"回访只询问结果，回复依据能打开当时的原话和项目。"
            return bool(ask)==expect,"本轮收到回访建议。" if ask else "本轮没有主动追问。"

        def reschedule():
            talk("面试改到周五了。","松石","rest")
            plans=story.service.store.records(story.worker,"followups")
            return any(r["due"]=="2026-12-11" and not r.get("asked_at") for r in plans.values()),"原计划改到周五，前一次回访不占用新日期。"

        def decline():
            talk("我不想聊面试了。","松石","rest")
            return any(r["status"]=="muted" for r in story.service.store.records(story.worker,"followups").values()),"记录了停止主动追问的意愿。"

        try:
            step(1,"plan","保存两个独立角色和一项计划",profiles)
            step(1,"queue","留下待整理的事实",queue)
            step(2,"recover","重启后写出长期记忆正文",recover)
            step(2,"isolation","核对另一角色的记忆边界",isolation)
            step(3,"cross-project","跨项目找回长期记忆",retrieve)
            step(4,"task","处理具体任务时不追问面试",lambda:greeting("帮我检查一段代码。",False))
            step(4,"ask","闲聊时回访并核对出处",lambda:greeting("终于忙完了。",True))
            step(4,"repeat","同一天的新对话不重复追问",lambda:greeting("你好。",False,sid="rest-new"))
            step(4,"reschedule","接收改期消息",reschedule)
            step(5,"waiting","改期当天不抢先询问结果",lambda:greeting("晚上好。",False))
            step(6,"later","改期过后再次回访",lambda:greeting("我回来了。",True))
            step(6,"decline","接收停止回访的要求",decline)
            step(7,"silent","在另一项目尊重停止回访",lambda:greeting("晚上好。",False,"夜航","end"))
        finally:
            story.service.close()
    return {"version":"0.4.2-rc.3","fixture":"week-1","steps":steps,"passed":sum(r["passed"] for r in steps)}
