import json
import logging
import threading
import uuid
from dataclasses import dataclass, replace
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from ..ledger.recall_request import RecallPlan
from collections import OrderedDict, defaultdict
from copy import copy, deepcopy
from pathlib import Path

from .common import DEFAULT_POLICY, Problem, change, digest, instant, require, safe_component, stable_id, utcnow

INPUTS = {
    "permission.check": (), "ledger.privacy": ("text",), "ledger.sync_index": (), "ledger.star_graph": (), "ledger.prepare_cue": ("text",),
    "ledger.append_annotation": ("op_id","job_id","annotations"),
    "ledger.record_external_tool": ("op_id","text","source_domain"),
    "ledger.ingest_turn": ("op_id","text"), "ledger.forget_entity": ("op_id","entity_key"),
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


@dataclass(frozen=True, slots=True)
class _TurnPlan:
    key: tuple[str, str, str]
    owner: str
    ref: str | None
    anchor: int
    backend: str | None
    generation: int
    governance: int
    plan: "RecallPlan"
    intent: str | None = None

    def __getitem__(self, name):
        # conversation.prepare and legacy consumers use mapping-style access.
        return getattr(self, name)

    @property
    def text(self):
        return self.plan.text

    def summary(self):
        return dict(plan_version=self.plan.version, plan_digest=self.plan.digest,
                    history_dependency=self.plan.history_dependency)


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
        if self.retrieval_arm=="hybrid":
            self.store.model_space=self.embedding.space
            from persona_memory.retrieval.local_embedding import LedgerEncoder
            self.store.embedder=LedgerEncoder(self.embedding)
        self.workspace = Path(workspace)
        self.workspace.mkdir(parents=True, exist_ok=True)
        self.store.workspace = self.workspace
        self.store.managed = "LONGTEMPS_AUTH_FILE" in os.environ
        self.clock = clock or utcnow
        self.capacity = {"high_water":12,"low_water":9} if small_library else {}
        self.instance = uuid.uuid4().hex
        self.events = OrderedDict()
        self._pending_plans = OrderedDict()
        self.turn_permissions = {}
        self.blocked_turns = set()
        self.recall_jobs = {}
        self.lock = threading.RLock()
        self.catalog_lock = threading.RLock()
        self.permission_generation = defaultdict(int)
        self._cache_authority = {}
        self._session_revision = defaultdict(int)
        self._closed = False
        self._inflight = 0
        self.last_trace = []
        self.role_catalog = None
        from .runtime_authority import watch
        self._watch_stop=watch(self) if self.store.managed else None
        # Load static foreground code before advertising a ready service. No role data or model is read.
        from persona_memory.persona.api import render_profile
        from . import conversation, inner_life, router

    def close(self):
        with self.lock:
            if self._closed:
                return
            self._closed=True
            if self._watch_stop:self._watch_stop.set()
            pending=self._inflight
        if not pending:
            self._release()

    def _release(self):
        self.store.close()
        if getattr(self,"media_temp",None):
            self.media_temp.cleanup()

    def __enter__(self):
        return self

    def __exit__(self, *_):
        self.close()

    def handle(self,envelope):
        with self.lock:
            if self._closed:
                return dict(type="response",contract="1.0",request_id=envelope.get("request_id")
                            if isinstance(envelope,dict) else None,ok=False,
                            error=dict(code="unavailable",message="服务已关闭",retryable=False))
            self._inflight+=1
        try:
            return self._handle(envelope)
        finally:
            with self.lock:
                self._inflight-=1
                release=self._closed and not self._inflight
            if release:
                self._release()

    def _handle(self, envelope):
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
            if method == "health":
                result = {"service":"persona_memory", "ready":True}
            else:
                ctx = self.context(supplied, method)
                from persona_memory.ledger.audience_privacy import permissions
                ctx.update(permissions(ctx,p))
                if method.startswith("job.") or method=="ledger.append_annotation":
                    ctx["manual"]=supplied.get("manual") is True
                    if method=="job.prepare" and ctx["manual"]:
                        require(p.get("reason")=="manual","非手动领取","denied")
                ctx["request_hash"] = digest([method, {k:ctx[k] for k in
                    ("role_id","session_id","turn_id","origin","paragraph_boundary","audience_context","local_judgment") if k in ctx}, p])
                if method in ("job.complete","ledger.append_annotation"):
                    ctx["request_hash"]=digest([ctx["request_hash"],ctx["user_id"],ctx.get("manual",False)])
                from . import runtime_authority
                with runtime_authority.bind(supplied, method):
                    if (method not in ("role.manage","ledger.sync_index") and not method.startswith("ledger.")
                            or method in ("ledger.append_annotation","ledger.prepare_cue","ledger.privacy")):
                        self._bind_sources(ctx,supplied)
                    generation=self._bind_permissions(ctx,method,p)
                    if method=="ledger.prepare_cue" and not runtime_authority.external_enabled():
                        p={**p,"allow_external":False}
                    if ctx["origin"]=="main":
                        ctx["_generation"]=generation
                        ctx["_backend"]=runtime_authority.recall_backend() or p.get("recall_backend")
                        if method == "ledger.privacy":
                            ctx["_plan_for_turn"] = self._plan_for_turn
                        if method == "turn.prepare" and (ctx["_backend"] or self._has_plan(ctx)):
                            with self.store._transaction() as db:
                                ctx["_delivery"] = self._plan_for_turn(db, ctx, p["user_text"], p["user_event_ref"])
                        if method in ("memory.query","recall.prepare","ledger.prepare_cue"):
                            denied=self._check_delivery(ctx,method,p)
                            if denied is not None:
                                return {**reply,"ok":True,"result":denied}
                    result=self._run_request(method,ctx,p,generation)
            return {**reply, "ok":True, "result":result}
        except Exception as exc:
            from .runtime_authority import RuntimeDenied
            if (isinstance(exc,RuntimeDenied) and request.get("method")=="ledger.sync_index"
                    and isinstance(request.get("context"),dict) and request["context"].get("origin")=="worker"):
                from ..ledger.index_status import blocked
                return {**reply,"ok":True,"result":blocked({})}
            code = "denied" if isinstance(exc,PermissionError) else getattr(exc, "code", None)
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
        if method.startswith("ledger."):
            require(origin==("worker" if method in ("ledger.star_graph", "ledger.sync_index", "ledger.append_annotation") else "main"),"账本调用来源未授权","denied")
        internal = method in ("permission.check","ledger.star_graph", "ledger.sync_index", "ledger.append_annotation") or method.startswith(("job.","embedding.","regression.")) or method in ("emotion.settle","maintenance.run","lab.preview","lab.replay","reply.basis","project.backfill","role.manage","emotion.refresh")
        require((internal and origin == "worker") or (not internal and origin != "worker"),
                "调用来源不符合方法约定", "denied")
        c = {k:ctx[k] for k in ("role_id","session_id","turn_id","origin")}
        c.update((key, ctx[key]) for key in ("audience_context", "local_judgment", "paragraph_boundary") if key in ctx)
        c.update(project_fields(ctx.get("project_id"), ctx.get("project_name")))
        c.update(at=instant(self.clock()).isoformat(), instance_id=self.instance)
        c["user_id"] = ctx.get("user_id", "local-user")
        from .conversation import topics
        c["topic_catalog"] = topics()
        return c

    def _bind_sources(self,c,supplied):
        from ..store.source_governance import version
        from .runtime_authority import generation
        role,sid=c["role_id"],c["session_id"]
        with self.store._transaction() as db:
            stamp=version(db,role)
        if "governance" in supplied and supplied["governance"]!=stamp:
            raise PermissionError("source permission changed")
        c["governance"]=stamp
        identity=(generation(),stamp)
        with self.lock:
            previous=self._cache_authority.get((role,sid))
            if previous and previous!=identity:
                self._evict_session(role,sid)
            self._cache_authority[role,sid]=identity

    def _evict_session(self,role,sid):
        for key in list(self._pending_plans):
            if key[:2] == (role,sid):
                self._pending_plans.pop(key)
                self.blocked_turns.add(key)
                self.permission_generation[key] += 1
        for k in list(self.events):
            if k[:2]==(role,sid):
                if self.events[k].get("turn_plan"):
                    self.blocked_turns.add(k)
                self.events.pop(k).clear()
                self.permission_generation[k]+=1
        self.recall_jobs={k:v for k,v in self.recall_jobs.items()
                          if v[0]!=sid or v[3]["role_id"]!=role}
        self._session_revision[role,sid]+=1

    def _bind_permissions(self,c,method,p):
        from persona_memory.ledger.audience_privacy import permissions, audience_privacy
        from persona_memory.ledger.lexicon import capture_allowed
        key=(c["role_id"],c["session_id"],c["turn_id"])
        if c["origin"]=="worker":
            if method != "ledger.sync_index":
                require(c["audience_context"]=="private" and c["local_judgment"]=="ok","权限不足","denied")
            return
        # The DB read never holds the event cache lock. Merge again after acquiring
        # the handoff gate so a concurrent restriction cannot be overwritten.
        with self.store.ledger_index.send_gate.hold():
            with self.lock:
                old=self.turn_permissions.get(key)
            if old:
                c.update(permissions(c,old))
                c["paragraph_boundary"]=old["paragraph_boundary"] and c["paragraph_boundary"]
            auth={k:c[k] for k in ("audience_context","local_judgment","paragraph_boundary")}
            locked=auth["audience_context"]!="private" or auth["local_judgment"]!="ok"
            if not locked and (not method.startswith("ledger.") or method in ("ledger.privacy","ledger.prepare_cue")):
                from persona_memory.ledger.audience_privacy import restricts_utterance
                text=p.get("text" if method.startswith("ledger.") else "user_text","")
                locked=not capture_allowed(text) or restricts_utterance(text)
            with self.lock:
                self.turn_permissions[key]=auth
                if locked:
                    self.blocked_turns.add(key)
                if locked or old and old!=auth:
                    self.permission_generation[key]+=1
                    self._session_revision[key[:2]]+=1
                    if self._pending_plans.pop(key,None) or self.events.get(key,{}).get("turn_plan"):
                        self.blocked_turns.add(key)
                    state=self.events.pop(key,None)
                    if state is not None:
                        state.clear()
                    self.recall_jobs={k:v for k,v in self.recall_jobs.items()
                                      if v[0]!=key[1] or v[3]["role_id"]!=key[0]}
                if key in self.blocked_turns and not method.startswith("ledger."):
                    raise PermissionError("turn denied")
                return self.permission_generation[key]

    def _has_plan(self,c):
        key = c["role_id"], c["session_id"], c["turn_id"]
        with self.lock:
            return key in self._pending_plans or bool(self.events.get(key, {}).get("turn_plan"))

    def _plan_for_turn(self, db, c, text, ref=None):
        from ..ledger.recall_request import plan_recall
        from ..ledger.rpc import recall_gate
        from ..store.source_governance import version
        key = c["role_id"], c["session_id"], c["turn_id"]
        stamp = version(db, key[0])
        require(isinstance(text,str) and stamp == c["governance"], "来源已改变", "denied")
        with self.lock:
            require(key not in self.blocked_turns and self.permission_generation[key] == c["_generation"],
                    "权限已改变", "denied")
            binding = self.events.get(key, {}).get("turn_plan") or self._pending_plans.get(key)
            if binding is None:
                binding = _TurnPlan(key, c["user_id"], ref, int(instant(c["at"]).timestamp()),
                                    c["_backend"], c["_generation"], stamp, plan_recall(text))
                self._pending_plans[key] = binding
                if len(self._pending_plans) > 1024:
                    expired, _ = self._pending_plans.popitem(last=False)
                    self.blocked_turns.add(expired)
                    self.permission_generation[expired] += 1
            require(binding.owner == c["user_id"] and binding.text == text and
                    binding.governance == stamp and binding.generation == c["_generation"] and
                    (not ref or not binding.ref or binding.ref == ref) and
                    (not c["_backend"] or not binding.backend or binding.backend == c["_backend"]),
                    "回合计划不匹配", "denied")
        if binding.intent is None:
            # VERIFY may consult authorized records. Never hold the event lock over a read.
            gate = recall_gate(db,c,text,plan=binding.plan,anchor=binding.anchor)
            with self.lock:
                current = self.events.get(key, {}).get("turn_plan") or self._pending_plans.get(key)
                require(current and current.plan is binding.plan, "回合已失效", "denied")
                if current.intent is None:
                    current = replace(current,intent=gate)
                    self._pending_plans[key] = current
                binding = current
        if ref is not None:
            binding = replace(binding,ref=ref,backend=binding.backend or c["_backend"])
        return binding

    def _check_delivery(self,c,method,p):
        key=c["role_id"],c["session_id"],c["turn_id"]
        with self.lock:
            state=self.events.get(key,{})
            binding=state.get("delivery")
            if method == "ledger.prepare_cue" and not binding:
                binding = state.get("turn_plan")
            standalone = not self.store.managed and not c.get("_backend") and not c.get("_delivery")
            restricted = c["audience_context"] != "private" or c["local_judgment"] != "ok"
            if not binding and standalone and key not in self._pending_plans and (
                    key not in self.blocked_turns or restricted and method == "ledger.prepare_cue"):
                return None  # Standalone Python callers without a host contract.
            require(binding and binding["key"]==key and state["origin"]=="main"
                    and state["owner"]==c["user_id"] and state["ref"]==p.get("user_event_ref")
                    and binding.generation==c["_generation"] and binding.governance==c["governance"]
                    and binding.ref==state["ref"] and key not in self.blocked_turns
                    and binding["backend"]==(c.get("_backend") or binding["backend"]),
                    "事件未授权","denied")
        if method=="ledger.prepare_cue":
            require(binding.backend in (None,"ledger") and p["text"]==binding.text
                    and p.get("recall_mode")=="hybrid","回忆来源不匹配","denied")
            require(all(p.get(k,binding.anchor)==binding.anchor for k in ("valid_at","recorded_at")),
                    "回合时点不匹配","denied")
            c["_delivery"] = binding
            self.store.verify_event(c,binding.ref)
        else:
            if binding["backend"]!="legacy" or binding["intent"]=="QUIET":
                return {"public_items":[]} if method=="memory.query" else {"job":None}

    def _run_request(self,method,c,p,generation):
        if generation is None:
            result=self.dispatch(method,c,p)
            if method=="job.prepare" and self.store.managed:
                result={**result,"governance":c["governance"]}
            if method.startswith("job.") and isinstance(result,dict) and result.get("job"):
                from ..store.source_governance import version
                with self.store._transaction() as db:
                    if version(db,c["role_id"])!=c.get("governance"):
                        raise PermissionError("sources changed")
            return result
        key=c["role_id"],c["session_id"],c["turn_id"]
        session=key[:2]
        def allowed():
            from .runtime_authority import check
            check()
            with self.lock:
                return not self._closed and self.permission_generation[key]==generation
        if method.startswith("ledger.") or method=="telemetry.record":
            if not allowed():
                raise PermissionError("permission changed")
            result=self.dispatch(method,c,p,authorized=allowed)
            if method in ("ledger.prepare_cue","ledger.privacy"):
                if method=="ledger.prepare_cue" and c.get("_delivery"):
                    self._check_delivery(c,method,p)
                from ..store.source_governance import version
                with self.store._transaction() as db:
                    if version(db,key[0])!=c["governance"]:
                        raise PermissionError("sources changed")
            if not allowed():
                raise PermissionError("permission changed")
            return result

        def same_job(row):
            return row[0]==key[1] and row[3]["role_id"]==key[0]
        # Each handler mutates its own private working copy. No live references
        # can be cleared under it or published after the session advances.
        with self.lock:
            if not allowed():
                raise PermissionError("permission changed")
            revision=self._session_revision[session]
            view=copy(self)
            view.events=OrderedDict((k,deepcopy(v)) for k,v in self.events.items() if k[:2]==session)
            view.recall_jobs={k:deepcopy(v) for k,v in self.recall_jobs.items() if same_job(v)}
            view._authorized=allowed
            previous=self.last_trace
        result=view.dispatch(method,c,p)
        with self.store._transaction() as db:
            check_persisted_role(db,key[0])
            from ..store.source_governance import version
            if version(db,key[0])!=c.get("governance"):
                raise PermissionError("sources changed")
        if method in ("turn.prepare","memory.query","recall.prepare"):
            # Re-read persisted session privacy after slow work (including peer writes).
            self._bind_permissions(c,method,p)
        with self.lock:
            if not allowed():
                raise PermissionError("permission changed")
            require(self._session_revision[session]==revision,"会话已更新","conflict")
            self._session_revision[session]+=1
            for k in list(self.events):
                if k[:2]==session and k not in view.events:
                    if self.events[k].get("turn_plan"):
                        self.blocked_turns.add(k)
                    self.events.pop(k).clear()
                    self.permission_generation[k]+=1
            for k,state in view.events.items():
                self.events[k]=state
            while len(self.events)>1024:
                expired, state = self.events.popitem(last=False)
                if state.get("turn_plan"):
                    self.blocked_turns.add(expired)
                    self.permission_generation[expired] += 1
            self.recall_jobs={k:v for k,v in self.recall_jobs.items() if not same_job(v)}
            self.recall_jobs.update(view.recall_jobs)
            if method == "turn.prepare" and c.get("_delivery"):
                self._pending_plans.pop(key,None)
                result = {**result, **c["_delivery"].summary()}
            if view.last_trace is not previous:
                self.last_trace=view.last_trace
            if getattr(view,"media_temp",None) is not None:
                self.media_temp=view.media_temp
        return result

    def dispatch(self, method, c, p, *, authorized=None):
        if method=="role.manage":
            from .role_catalog import RoleCatalog, RoleFilesBusy
            with self.catalog_lock:
                if self.role_catalog is None:
                    catalog=RoleCatalog(self,c["role_id"])
                    with self.lock:
                        self.role_catalog=catalog
                try:
                    result=self.role_catalog.call(p)
                    if p.get("action")=="delete":
                        role=p["id"]
                        with self.lock:
                            for key in list(self.events):
                                if key[0]==role:
                                    self.events.pop(key).clear()
                            for key in list(self._pending_plans):
                                if key[0]==role:
                                    self._pending_plans.pop(key)
                            for key in self.turn_permissions:
                                if key[0]==role:
                                    self.permission_generation[key]+=1
                            self.recall_jobs={k:v for k,v in self.recall_jobs.items() if v[3]["role_id"]!=role}
                    return result
                except RoleFilesBusy as error:
                    raise OSError("role files in use") from error
        with self.store._transaction() as db:
            check_persisted_role(db,c["role_id"])
        if method.startswith("ledger."):
            from persona_memory.ledger.rpc import dispatch
            return dispatch(self.store,method,c,p,_authorized=authorized)
        if method == "permission.check":
            return {"governance":c["governance"]}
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

    def commit(self,c,op,snap,changes,*,refs=(),exports=(),checks=(),result=None,refresh_mood=True,network_links=(),correction_metric=None,validator_downgrades=0,regression_case=None,annotation_request=None):
        body = {"op_id":op,"expected_epoch":snap["epoch"],"preconditions":list(checks),
                "changes":changes,"evidence_refs":list(dict.fromkeys(refs)),
                "export_keys":list(exports),"request_hash":c["request_hash"],"rpc_result":result or {}}
        if correction_metric:body["correction_metric"]=correction_metric
        if regression_case:body["regression_case"]=regression_case
        if validator_downgrades:body["validator_downgrades"]=validator_downgrades
        if network_links:body["network_links"]=list(network_links)
        if annotation_request:
            body["annotation_request"]=annotation_request
        if hasattr(self,"_authorized") or annotation_request:
            with self.store.ledger_index.send_gate.hold():
                if hasattr(self,"_authorized") and not self._authorized():
                    raise PermissionError("permission changed")
                receipt = self.store.commit(c,body)
        else:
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
                row = self.store._visible_current(db,c["role_id"],"memories",ids[i],live_only=True) or {}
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
        identity=tuple(c.get(k) for k in ("audience_context","local_judgment","paragraph_boundary"))
        if state and state.get("permission_identity")!=identity:
            state.clear()
            self.events.pop(k,None)
            state=None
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
            state["permission_identity"]=identity
            self.events[k] = state
            if len(self.events)>1024:
                self.events.popitem(last=False)
        if not completing and c.get("_delivery"):
            binding = c["_delivery"]
            require(binding.backend in (None,"ledger","legacy") and binding.key == k
                    and binding.ref == state["ref"] and binding.text == state["text"]
                    and state.setdefault("turn_plan",binding)==binding, "回合策略已改变","denied")
            if binding.backend:
                state["delivery"] = binding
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
                from .runtime_authority import check
                check()
                receipt = publish(job,snapshot,self.workspace)
                receipt["lease_token"] = job["lease_token"]
                self.store.ack_export(receipt)
                count += 1
