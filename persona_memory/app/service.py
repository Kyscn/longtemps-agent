import json
import logging
import threading
import uuid
from collections import OrderedDict
from pathlib import Path

from .common import DEFAULT_POLICY, Problem, change, digest, instant, require, safe_component, stable_id, utcnow

INPUTS = {
    "embedding.sync": ("model_space",), "embedding.prewarm": (), "embedding.backfill": (),
    "telemetry.record": ("metric_key",),
    "job.status": (),
    "reply.basis": ("session","message"),
    "regression.list": (), "regression.replay": (),
    "egg.library": ("user_event_ref","action","shelf"),
    "job.memory_lookup": ("job_id","query"),
    "job.files": ("job_id","action"),
    "attachment.capture": ("user_event_ref","index"),
    "attachment.annotate": ("user_event_ref","index","basis","note"),
    "attachment.derivative": ("user_event_ref","index","format"),
    "emotion.settle": ("user_event_ref", "job_id", "completed_at"),
    "emotion.propose": ("user_event_ref", "job_id", "output"),
    "emotion.refresh": (),
    "role.manage": ("action",),
    "lab.preview": (),
    "lab.replay": (),
    "project.backfill": ("sessions",),
    "health": (), "turn.prepare": ("user_event_ref", "user_text", "recent_public"),
    "turn.append": ("op_id", "user_event_ref", "user_text", "assistant_event_ref", "assistant_text", "completed_at"),
    "memory.query": ("user_event_ref", "query"),
    "memory.action": ("op_id", "action", "user_event_ref", "target_hint"),
    "job.prepare": ("purpose",), "job.complete": ("op_id", "job_id", "output"),
    "job.rescue_blocked": ("op_id","job_id"),
    "job.validation_failed": ("op_id", "job_id", "attempt", "code", "diagnostic"),
    "job.habit_failed": ("op_id", "job_id", "code", "diagnostic"),
    "job.subconscious_failed": ("op_id", "job_id", "code", "diagnostic"),
    "session.transition": ("op_id", "user_event_ref", "intent", "target_hint"),
    "session.egg": ("action",),
    "recall.prepare": ("user_event_ref", "query"), "recall.complete": ("op_id", "job_id", "output"),
    "clarification.presented": ("op_id", "question_ref", "visible_event_ref"),
    "maintenance.run": ("reason",),
}


def check_persisted_role(db, role):
    from .role_catalog import _has_table
    if _has_table(db,"pm_characters"):
        row = db.execute("SELECT state FROM pm_characters WHERE id=?", (role,)).fetchone()
        require(row and row[0]=="live", "角色已删除", "denied")


class Service:
    def __init__(self, db, workspace, clock=None, *, small_library=False):
        from persona_memory.retrieval.local_embedding import LocalEmbedding
        import os
        self.retrieval_arm = os.environ.get("PERSONA_MEMORY_RETRIEVAL_ARM","hybrid")
        if self.retrieval_arm not in ("hybrid","lexical"):
            raise ValueError("unknown retrieval arm")
        query_only = os.environ.get("PERSONA_MEMORY_ONLINE_QUERY_ONLY", "").strip().lower() in ("1","true","yes")
        self.embedding = LocalEmbedding(online_query_only=query_only)
        from .hot_memory import HotMemoryStore
        if str(db) != ":memory:":
            Path(db).parent.mkdir(parents=True, exist_ok=True)
        self.store = HotMemoryStore(str(db))
        self.workspace = Path(workspace)
        self.workspace.mkdir(parents=True, exist_ok=True)
        self.clock = clock or utcnow
        self.capacity = {"high_water":12,"low_water":9} if small_library else {}
        self.instance = uuid.uuid4().hex
        self.events = OrderedDict()
        self.recall_jobs = {}
        self.lock = threading.RLock()
        self.last_trace = []
        self.role_catalog = None
        # Load static foreground code before advertising a ready service. No role data or model is read.
        from persona_memory.persona.api import render_profile
        from . import conversation, inner_life, router

    def close(self):
        self.store.close()
        if getattr(self,"media_temp",None):
            self.media_temp.cleanup()

    def __enter__(self):
        return self

    def __exit__(self, *_):
        self.close()

    def handle(self, envelope):
        request = envelope if isinstance(envelope, dict) else {}
        rid = request.get("request_id")
        reply = {"type":"response", "contract":"1.0", "request_id":rid if isinstance(rid,str) else None}
        try:
            require(request.get("type") == "request" and request.get("contract") == "1.0",
                    "协议或消息类型不正确")
            require(isinstance(rid, str) and rid, "缺少请求标识")
            method, p, supplied = request.get("method"), request.get("payload"), request.get("context")
            require(isinstance(method, str) and method in INPUTS, "未知方法")
            require(isinstance(p,dict) and isinstance(supplied,dict) and
                    all(key in p for key in INPUTS[method]), "请求缺少必要字段")
            with self.lock:
                if method == "health":
                    result = {"service":"persona_memory", "ready":True}
                else:
                    ctx = self.context(supplied, method)
                    ctx["request_hash"] = digest([method, {k:ctx[k] for k in
                        ("role_id","session_id","turn_id","origin")}, p])
                    result = self.dispatch(method, ctx, p)
            return {**reply, "ok":True, "result":result}
        except Exception as exc:
            code = getattr(exc, "code", None)
            if code not in {"invalid_input","conflict","denied","not_found","unavailable"}:
                if isinstance(exc, (ValueError, KeyError, TypeError)):
                    code = "invalid_input"
                else:
                    code = "unavailable"
                    logging.exception("处理请求失败 %s", request.get("method"))
            # 不将带有证据、候选或模型原文的异常送回公开请求。
            messages = {"invalid_input":"输入或模型提案未通过校验","conflict":"记录已更新，请重新准备",
                        "denied":"此请求未获授权","not_found":"没有对应的当前事项",
                        "unavailable":"服务暂时不可用"}
            error = {"code":code,"message":messages[code],"retryable":code in ("conflict","unavailable")}
            if isinstance(request.get("context"),dict) and request["context"].get("origin") == "worker" and code == "invalid_input":
                if request.get("method")=="job.complete":
                    from persona_memory.consolidation.projection import SchemaError
                    category=getattr(exc,"category", "retryable_format" if isinstance(exc,(SchemaError,json.JSONDecodeError)) else "semantic_rejected")
                    error["validation_kind"]=category
                    error["diagnostic"]=str(exc)[:256] if category=="retryable_format" else "来源或提案无法核实"
            return {**reply, "ok":False, "error":error}

    def context(self, ctx, method):
        from persona_memory.provenance import project_fields
        require(safe_component(ctx.get("role_id")) and safe_component(ctx.get("session_id")),
                "角色或会话无效")
        require(isinstance(ctx.get("turn_id"),str) and bool(ctx["turn_id"]), "回合无效")
        origin = ctx.get("origin")
        require(origin in ("main","egg","worker"), "未知来源")
        internal = method.startswith(("job.","embedding.","regression.")) or method in ("emotion.settle","maintenance.run","lab.preview","lab.replay","reply.basis","project.backfill","role.manage","emotion.refresh")
        require((internal and origin == "worker") or (not internal and origin != "worker"),
                "调用来源不符合方法约定", "denied")
        c = {k:ctx[k] for k in ("role_id","session_id","turn_id","origin")}
        c.update(project_fields(ctx.get("project_id"), ctx.get("project_name")))
        c.update(at=instant(self.clock()).isoformat(), instance_id=self.instance)
        c["user_id"] = ctx.get("user_id", "local-user")
        from .conversation import topics
        c["topic_catalog"] = topics()
        return c

    def dispatch(self, method, c, p):
        if method == "role.manage":
            from .role_catalog import RoleCatalog
            if self.role_catalog is None:
                self.role_catalog = RoleCatalog(self,c["role_id"])
            return self.role_catalog.call(p)
        if self.role_catalog is not None:
            self.role_catalog.check_live(c["role_id"])
        else:
            with self.store._transaction() as db:
                check_persisted_role(db,c["role_id"])
        if method == "embedding.sync":
            return self.embedding.sync_space(p["model_space"])
        if method == "embedding.prewarm":
            return self.embedding.prewarm()
        if method == "embedding.backfill":
            return self.embedding.backfill(self.store,c,batch_size=p.get("batch_size",8),max_docs=p.get("max_docs"))
        if method=="egg.library":
            from .librarian import read
            return read(self,c,p)
        if method=="reply.basis":
            from .reply_basis import panel
            return panel(self,c,p)
        if method.startswith("regression."):
            from .regression_capture import case_list, replay
            return (case_list if method == "regression.list" else replay)(self,c,p)
        if method=="lab.replay":
            from .replay import week
            return week()
        if method=="job.memory_lookup":
            from .situation import memory_lookup
            return memory_lookup(self,c,p)
        if method=="job.files":
            from .worker_files import browse
            return browse(self,c,p)
        if method == "project.backfill":
            from persona_memory.provenance import project_fields
            require(isinstance(p["sessions"],list),"会话来源应为列表")
            bindings, ambiguous = {}, set()
            for row in p["sessions"]:
                require(isinstance(row,dict) and safe_component(row.get("session_id")), "来源会话标识无效")
                sid = row["session_id"]
                location = project_fields(row.get("project_id"),row.get("project_name"))
                if not location:
                    continue
                if sid in bindings and bindings[sid]["project_id"] != location["project_id"]:
                    ambiguous.add(sid)
                bindings[sid] = location
            return self.store.backfill_projects(c,{k:v for k,v in bindings.items() if k not in ambiguous})
        from . import conversation
        if method=="turn.prepare":
            return conversation.prepare(self,c,p)
        from . import jobs, extract_retry, maintenance, modes
        if method=="telemetry.record":
            from .telemetry import record
            return record(self,c,p)
        if method=="job.status":
            return jobs.queue_status(self,c)
        if method.startswith("attachment."):
            from . import attachments
            if method=="attachment.annotate" and "captured_ids" in p:
                c = self._annotation_context(c,p)
            handler = {"attachment.capture":attachments.capture,"attachment.annotate":attachments.annotate,
                       "attachment.derivative":attachments.derivative}[method]
            try:
                return handler(self,c,p)
            except Exception as exc:
                if getattr(exc,"code",None)!="conflict" or method=="attachment.derivative":
                    raise
                return handler(self,c,p)
        if method == "emotion.settle":
            from .inner_life import settle_async
            return settle_async(self,c,p)
        if method == "emotion.propose":
            from .inner_life import propose
            return propose(self,c,p)
        if method == "emotion.refresh":
            from .inner_life import refresh_clock
            return refresh_clock(self,c)
        if method == "lab.preview":
            from .lab import preview
            return preview(self,c,p)
        handlers = {"turn.append":conversation.append,
                    "memory.query":conversation.query, "memory.action":conversation.action,
                    "clarification.presented":conversation.presented,
                    "job.rescue_blocked":extract_retry.block_rescue,"job.prepare":jobs.prepare, "job.complete":jobs.complete, "job.validation_failed":extract_retry.report,
                    "job.habit_failed":lambda s,c,p: jobs.profile_failed(s,c,p,"habit"),
                    "job.subconscious_failed":lambda s,c,p: jobs.profile_failed(s,c,p,"subconscious"),
                    "session.transition":modes.transition, "session.egg":modes.egg_route, "recall.prepare":modes.prepare,
                    "recall.complete":modes.complete, "maintenance.run":maintenance.run}
        durable = "op_id" in p and method != "recall.complete"
        if durable:
            require(isinstance(p["op_id"], str) and p["op_id"], "操作标识无效")
            old = self.store.rpc_receipt(c,p["op_id"],c["request_hash"])
            if old:
                return self.replay_result(method,old)
        try:
            result = handlers[method](self, c, p)
            if method == "maintenance.run":
                from .hot_memory import refresh_snapshot
                refresh_snapshot(self,c)
            if method=="job.prepare":
                from .inner_life import govern_job
                return govern_job(self,c,result)
            return result
        except Exception as exc:
            # A second stdio process may have committed this operation since our first lookup.
            if durable and getattr(exc,"code",None)=="conflict":
                old = self.store.rpc_receipt(c,p["op_id"],c["request_hash"])
                if old:
                    return self.replay_result(method,old)
            raise

    @staticmethod
    def replay_result(method,receipt):
        result = dict(receipt.get("rpc_result") or {})
        if method == "turn.append":
            result["duplicate"] = True
        if "epoch" in result:
            result["epoch"] = receipt["epoch"]
        return result

    def snapshot(self,c):
        snap = self.store.role_snapshot(c)
        snap.update(role_id=c["role_id"], session_id=c["session_id"], user_id=c["user_id"],at=c["at"])
        policies = snap.get("policies", {})
        policy = next((v for v in reversed(list(policies.values()))
                       if v.get("status","current") in ("current","published","active")), {})
        snap["policy"] = {**DEFAULT_POLICY, **policy, **self.capacity}
        c["policy"] = snap["policy"]
        return snap

    def rows(self,c):
        cursor = None
        while True:
            page = self.store.scan_active(c,cursor,256)
            yield from page["rows"]
            cursor = page["next_cursor"]
            if cursor is None:
                return

    def commit(self,c,op,snap,changes,*,refs=(),exports=(),checks=(),result=None,refresh_mood=True,network_links=(),correction_metric=None,validator_downgrades=0,regression_case=None):
        body = {"op_id":op,"expected_epoch":snap["epoch"],"preconditions":list(checks),
                "changes":changes,"evidence_refs":list(dict.fromkeys(refs)),
                "export_keys":list(exports),"request_hash":c["request_hash"],"rpc_result":result or {}}
        if correction_metric:body["correction_metric"]=correction_metric
        if regression_case:body["regression_case"]=regression_case
        if validator_downgrades:body["validator_downgrades"]=validator_downgrades
        if network_links:body["network_links"]=list(network_links)
        receipt = self.store.commit(c,body)
        if refresh_mood and any(w["collection"] == "memories" or (w["collection"],w["key"]) == ("profiles","current")
                                for w in changes):
            from .inner_life import refresh_saved
            refresh_saved(self,c["role_id"])
        public = dict(result or {})
        if "epoch" in public:
            public["epoch"] = receipt["epoch"]
        return public

    def _annotation_context(self,c,p):
        """Reopen only attachments already captured for this live foreground event."""
        ids, ref = p["captured_ids"], p["user_event_ref"]
        require(c["origin"]=="main" and isinstance(ids,list), "附件来源无效", "denied")
        indexes = [p["index"]]
        if p.get("basis")=="同次上传字幕":
            indexes.append(p.get("subtitle_index"))
        refs = [None]*len(ids)
        with self.store._transaction() as db:
            host = db.execute("""SELECT instance FROM host_events WHERE role=? AND user_id=? AND session=?
                                 AND origin='main' AND turn_id=? AND event_ref=? AND state='current'""",
                              (c["role_id"],c["user_id"],c["session_id"],c["turn_id"],ref)).fetchone()
            require(host and host[0], "用户回合已失效", "denied")
            for i in indexes:
                require(type(i) is int and 0<=i<len(ids) and isinstance(ids[i],str), "未登记的附件", "denied")
                row = self.store._current(db,c["role_id"],"memories",ids[i],live_only=True) or {}
                item = row.get("attachment") or {}
                require(item.get("source_user")==c["user_id"] and item.get("sha256") and
                        ids[i]==stable_id("media",c["role_id"],c["session_id"],ref,i,item["sha256"]),
                        "附件不属于当前用户回合", "denied")
                refs[i] = item
        event = {"origin":"main","ref":ref,"owner":c["user_id"],"attachment_owner":c["user_id"],"attachment_refs":refs}
        return {**c,"instance_id":host[0],"_captured_annotation":event}

    def event(self,c,ref=None,*,visible_receipt=False):
        state = c.get("_captured_annotation") or self.events.get((c["role_id"],c["session_id"],c["turn_id"]))
        require(state and state["origin"] == c["origin"] and
                (ref is None or state["ref"] == ref), "没有当前用户事件", "denied")
        require(state.get("owner",c["user_id"]) == c["user_id"], "当前回合所属用户不符", "denied")
        self.store.verify_event(c,state["ref"],visible_receipt=visible_receipt)
        return state

    def register(self,c,p,*,completing=False):
        k = (c["role_id"],c["session_id"],c["turn_id"])
        state = self.events.get(k)
        require(isinstance(p["user_text"],str) and isinstance(p["user_event_ref"],str)
                and p["user_event_ref"], "用户事件无效")
        require(not state or state.get("owner",c["user_id"]) == c["user_id"], "当前回合所属用户不符", "denied")
        project = self.store.begin_event(c,p["user_event_ref"],p["user_text"],completing=completing,
                                         received_at=p.get("user_spoken_at") or c["at"])
        if state:
            require((state["text"],state["ref"],state["origin"]) ==
                    (p["user_text"],p["user_event_ref"],c["origin"]), "事件不一致", "conflict")
        else:
            if completing:
                return {**project,"ref":p["user_event_ref"],"text":p["user_text"],"origin":c["origin"],
                        "at":p["completed_at"],"seen":[]}
            # 宿主只可继续该会话最新用户事件，旧轮引用不能重新领取权限。
            for old in list(self.events):
                if old[:2] == k[:2]:
                    del self.events[old]
            self.recall_jobs = {key:v for key,v in self.recall_jobs.items()
                                if v[0] != c["session_id"] or v[3]["role_id"] != c["role_id"]}
            at = c["at"]
            if c["origin"] == "main" and p.get("user_spoken_at") is not None:
                at = instant(p["user_spoken_at"]).isoformat()
            state = {**project,"owner":c["user_id"],"ref":p["user_event_ref"],"text":p["user_text"],"origin":c["origin"],
                     "at":at,"seen":[],"used_items":0,"used_tokens":0}
            self.events[k] = state
            if len(self.events)>1024:
                self.events.popitem(last=False)
        return state

    def export(self,role_id):
        from persona_memory.workspaces.api import publish
        count = 0
        while True:
            jobs = self.store.lease_exports(role_id,64)
            if not jobs:
                from .inner_life import refresh_saved
                refresh_saved(self,role_id)
                return count
            for job in jobs:
                snapshot = self.store.snapshot_for_export(job)
                receipt = publish(job,snapshot,self.workspace)
                receipt["lease_token"] = job["lease_token"]
                self.store.ack_export(receipt)
                count += 1
