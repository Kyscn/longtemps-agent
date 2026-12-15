"""Loopback-only embedding and revision-scoped SQLite cache for authorized rows."""
import hashlib
import http.client
import json
import math
import os
import struct
import time
from threading import RLock
from types import MappingProxyType

from .vector import CharacterNgrams, embedding_text, _unit_vector


MODEL = "qwen3-embedding:0.6b"
DIM = 1024
SCHEMA = 1
MODEL_ERRORS = (OSError, ValueError, KeyError, TypeError, OverflowError, struct.error, http.client.HTTPException)
QUERY_INSTRUCTION = "Instruct: 根据用户的问题检索含有答案的中文个人记忆。\nQuery: "


def _seconds(name, default):
    try:
        value = float(os.environ.get(name, default))
        return value if math.isfinite(value) and value > 0 else default
    except ValueError:
        return default


class ModelChanged(ValueError):
    """The accepted encoding belongs to an obsolete configuration."""


_STAGES = frozenset(("tags", "send", "http_status", "json_decode", "batch_length",
                     "dimension", "nonfinite", "zero_norm", "normalize", "model_changed"))
_COUNTS = ("http_status", "content_length", "expected_batch", "actual_batch",
           "vector_index", "expected_dim", "actual_dim")


def diagnostic_fields(error):
    """Never copy arbitrary provider strings or nested values into a trace."""
    data = getattr(error, "diagnostic", None)
    if type(data) not in (dict, MappingProxyType):
        return {}
    safe = {k: data[k] for k in ("stage", "reason")
            if type(data.get(k)) is str and data[k] in _STAGES}
    safe.update({k: data[k] for k in _COUNTS if type(data.get(k)) is int and data[k] >= 0})
    if safe:
        safe["error_type"] = type(error).__name__
    return safe


def diagnosed(error, stage, *, reason=None, **details):
    data = {k: v for k, v in details.items() if k in _COUNTS and type(v) is int and v >= 0}
    data.update(stage=stage, reason=reason or stage, error_type=type(error).__name__)
    error.diagnostic = MappingProxyType(data)
    return error


class EmbeddingResponse:
    def __init__(self,model,batch,revision,generation,conn=None,result=None):
        self.model,self.batch=model,batch
        self.revision,self.generation=revision,generation
        self.conn,self.result=conn,result

    def compute(self):
        from ..app.runtime_authority import check
        try:
            check()
            raw=self.model._read(self.conn) if self.conn else self.result
            check()
            values=self.model._decode(self.batch,raw,self.revision,self.generation)
            check()
            return values
        finally:
            if self.conn:
                self.conn.close()


class LedgerEncoder:
    """Send under the authority gate. The response is consumed outside it."""
    def __init__(self,model):
        self.model=model

    def __call__(self,texts):
        return self.model.encode(texts,self.model.query_timeout)

    def accept(self,batch,*,space=None,passage=True):
        from ..app.runtime_authority import check
        model=self.model
        body={"model":MODEL,"input":list(batch),"keep_alive":"30m"}
        timeout=model.passage_timeout if passage else model.query_timeout
        with model._guard:
            if space is not None and not model.is_current_space(space):
                raise diagnosed(ModelChanged("model changed before send"), "model_changed")
            args=model,batch,model._identity_revision,model._generation
            check()
            if model.request==model._wire_request:
                return EmbeddingResponse(*args,conn=model._send("/api/embed",body,timeout))
            # A caller-provided synchronous transport owns the complete handoff.
            return EmbeddingResponse(*args,result=model.request("/api/embed",body,timeout))


class LocalEmbedding:
    def __init__(self, *, online_query_only=False):
        self._guard=RLock()
        self._generation=0  # ordering of health/configuration updates
        self._identity_revision=0  # changes only on model replacement
        self.passage_timeout=_seconds("PERSONA_MEMORY_EMBED_PASSAGE_TIMEOUT",60.0)
        self.online_query_only = online_query_only
        self.retry_at = 0
        self.identity = None
        self.refresh_at = 0
        self.prewarmed = False
        self.provider = "uninitialized"
        self.consecutive_failures = self.fallback_count = 0
        self.last_error_code = None
        self.query_timeout = _seconds("PERSONA_MEMORY_EMBED_QUERY_TIMEOUT", 3.5 if online_query_only else 5.0)
        self.doc_budget = _seconds("PERSONA_MEMORY_EMBED_DOC_BUDGET", 12.0)
        self.space_timeout = _seconds("PERSONA_MEMORY_EMBED_SPACE_TIMEOUT", 1.0)

    def _success(self, generation=None):
        with self._guard:
            if generation is not None and self._generation!=generation:
                return
            self.provider = "ollama"
            self.consecutive_failures = 0
            self.last_error_code = None
            self.retry_at = 0

    def _failure(self, error, generation=None):
        with self._guard:
            if generation is not None and self._generation!=generation:
                return
            self.provider = "unavailable"
            self.consecutive_failures += 1
            self.last_error_code = type(error).__name__
            self.retry_at = time.monotonic() + (3, 8, 15)[min(self.consecutive_failures, 3)-1]

    def health(self, store, ctx):
        with self._guard:
            space=self.identity or ("ollama",MODEL,DIM,SCHEMA)
            info=dict(provider=self.provider,model=MODEL,prewarmed=self.prewarmed,
                      consecutive_failures=self.consecutive_failures,fallback_count=self.fallback_count,
                      last_error_code=self.last_error_code)
        info["missing_vectors"]=store.missing_vector_documents(ctx,space,count_only=True)
        return info

    def sync_space(self, value):
        if (not isinstance(value,list) or len(value)!=4 or value[0]!="ollama"
                or not isinstance(value[1],str) or not value[1].startswith(MODEL+"@")
                or len(value[1])>180 or value[2:]!=[DIM,SCHEMA]):
            raise ValueError("invalid embedding space")
        with self._guard:
            self._generation+=1
            self._set_identity(tuple(value))
            self.refresh_at = time.monotonic()+30
            self.prewarmed = True
            self._success()
            return {"ready":True}

    def _authorized_request(self, *args, **kwargs):
        from ..app.runtime_authority import check
        check()
        result = self.request(*args, **kwargs)
        check()
        return result

    def _set_identity(self,value):
        if value!=self.identity:
            self._identity_revision+=1
            self.identity=value

    @staticmethod
    def _send(path,body,timeout):
        conn=http.client.HTTPConnection("127.0.0.1",11434,timeout=timeout)
        try:
            conn.request("POST" if body is not None else "GET",path,
                         body=json.dumps(body,ensure_ascii=False).encode() if body is not None else None,
                         headers={"Content-Type":"application/json"})
            return conn
        except BaseException as error:
            if isinstance(error, MODEL_ERRORS):
                diagnosed(error, "tags" if path == "/api/tags" else "send")
            conn.close()
            raise

    @staticmethod
    def _read(conn):
        try:
            response=conn.getresponse()
            if response.status!=200:
                raise diagnosed(ValueError("local embedding unavailable"), "http_status",
                                http_status=response.status, content_length=getattr(response, "length", None))
            body = response.read()
            try:
                return json.loads(body)
            except MODEL_ERRORS as error:
                diagnosed(error, "json_decode", http_status=response.status, content_length=len(body))
                raise
        except (OSError, http.client.HTTPException) as error:
            diagnosed(error, "send")
            raise
        finally:
            conn.close()

    def request(self,path,body=None,timeout=1):
        return self._read(self._send(path,body,timeout))

    _wire_request=request

    def space(self, timeout=None):
        with self._guard:
            if time.monotonic()<self.refresh_at:
                return self.identity
            generation=self._generation
        try:
            tags=self._authorized_request("/api/tags",timeout=self.space_timeout if timeout is None else timeout)["models"]
            digest=next((r["digest"] for r in tags if r["name"]==MODEL),None)
        except (OSError,http.client.HTTPException) as error:
            diagnosed(error, "tags", reason="send")
            with self._guard:
                if self.identity is None:
                    raise
                if self._generation==generation:
                    self.refresh_at=time.monotonic()+10
                return self.identity
        except MODEL_ERRORS as error:
            details = diagnostic_fields(error)
            details.pop("stage", None)
            diagnosed(error, "tags", **details)
            raise
        with self._guard:
            if self._generation==generation:
                if not digest:
                    raise diagnosed(ValueError("embedding model missing"), "tags")
                self._generation+=1
                self._set_identity(("ollama",MODEL+"@"+digest,DIM,SCHEMA))
                self.refresh_at=time.monotonic()+30
            return self.identity

    def prewarm(self, *, timeout=None):
        start=time.monotonic()
        if timeout is None:
            timeout=_seconds("PERSONA_MEMORY_EMBED_PREWARM_TIMEOUT",60.0)
        def remaining():
            left=timeout-(time.monotonic()-start)
            if not math.isfinite(left) or left<=0:
                raise TimeoutError("embedding prewarm budget")
            return left
        with self._guard:
            self.refresh_at=0
            self.prewarmed=False
            generation=self._generation
        try:
            space=self.space(timeout=min(remaining(),2.0))
            with self._guard:
                # A concurrent sync or completed warmup superseded discovery.
                # Report its space, without claiming this attempt validated it
                # or allowing a stale failure to mark the new provider unhealthy.
                if self.prewarmed and generation!=self._generation:
                    return dict(ready=False,provider=self.provider,model_space=list(self.identity),
                                elapsed_ms=(time.monotonic()-start)*1000)
                generation=self._generation
                revision=self._identity_revision
            sample="春分前后，太阳直射赤道附近，地球上大部分地区的白昼和黑夜长度接近。"
            for batch in (["预热"],[sample],[f"示例{i}。{sample}" for i in range(8)]):
                vectors=self.encode(batch,remaining())
                if len(vectors)!=len(batch) or any(len(v)!=DIM or not math.isclose(math.hypot(*v),1.) for v in vectors):
                    raise ValueError("invalid prewarm vectors")
                with self._guard:
                    if revision!=self._identity_revision or self.identity!=space:
                        raise diagnosed(ModelChanged("model changed during prewarm"), "model_changed")
            with self._guard:
                remaining()
                if revision!=self._identity_revision or self.identity!=space:
                    raise diagnosed(ModelChanged("model changed before ready"), "model_changed")
                self.prewarmed=True
                self._success(generation)
                result=dict(ready=True,provider="ollama",model_space=list(space))
        except MODEL_ERRORS as error:
            with self._guard:
                if generation==self._generation:
                    self.prewarmed=False
                    self._failure(error)
                result=dict(ready=False,provider="unavailable",model_space=None)
        return {**result,"elapsed_ms":(time.monotonic()-start)*1000}

    def is_current_space(self, space):
        """Compare cached configuration only. Never discover a model here."""
        with self._guard:
            return self.identity is None or str(self.identity)==space

    def _snapshot_generation(self, space):
        with self._guard:
            if self.identity and self.identity!=space:
                raise diagnosed(ValueError("model changed after discovery"), "model_changed")
            return self._generation

    def encode(self, texts, timeout):
        with self._guard:
            revision,generation=self._identity_revision,self._generation
        result=self._authorized_request("/api/embed",{"model":MODEL,"input":texts,"keep_alive":"30m"},timeout)
        return self._decode(texts,result,revision,generation)

    def _decode(self,texts,result,revision,generation):
        stage = "batch_length"
        details = dict(expected_batch=len(texts))
        try:
            values=result["embeddings"]
            details["actual_batch"] = len(values)
            if len(values) != len(texts):
                raise ValueError("embedding batch length")
            unit = []
            for i,v in enumerate(values):
                stage = "dimension"
                details = dict(vector_index=i, expected_dim=DIM)
                details["actual_dim"] = len(v)
                if len(v) != DIM:
                    raise ValueError("invalid embedding")
                stage = "nonfinite"
                if not all(isinstance(x,(int,float)) and math.isfinite(x) for x in v):
                    raise ValueError("invalid embedding")
                norm = math.hypot(*v)
                if not norm or not math.isfinite(norm):
                    stage = "zero_norm" if not norm else "nonfinite"
                    raise ValueError("empty embedding")
                stage = "normalize"
                unit.append([x/norm for x in v])
        except MODEL_ERRORS as error:
            diagnosed(error, stage, **details)
            raise
        with self._guard:
            if revision!=self._identity_revision:
                raise diagnosed(ModelChanged("model changed during encoding"), "model_changed")
            self._success(generation)
        return unit

    def _save_batch(self,store,keys,vectors,*,background_role=None):
        packed={}
        inserted=0
        blobs=[(key,struct.pack("<"+str(DIM)+"f",*v)) for key,v in zip(keys,vectors,strict=True)]
        if getattr(store, "read_only", False):
            return {key:struct.unpack("<"+str(DIM)+"f",blob) for key,blob in blobs}, 0
        with store._transaction(True) as db:
            if background_role is not None:
                from persona_memory.app.service import check_persisted_role
                check_persisted_role(db,background_role)
            for key,blob in blobs:
                if key[5] in store._restricted(db,key[4])[0]:
                    continue
                updated=db.execute("INSERT OR IGNORE INTO memory_vectors SELECT ?,?,?,?,?,?,?,?,? WHERE EXISTS "
                           "(SELECT 1 FROM active_docs WHERE role=? AND key=? AND revision=? AND status='current' "
                           "AND coalesce(json_extract(value,'$.attachment_hidden'),0)=0)",
                           (*key,blob,key[4],key[5],key[6]))
                inserted+=updated.rowcount
        if background_role is None:
            packed={key:struct.unpack("<"+str(DIM)+"f",blob) for key,blob in blobs}
        return packed,inserted

    def backfill(self,store,ctx,*,batch_size=8,max_docs=None):
        if type(batch_size) is not int or not 1<=batch_size<=16:
            raise ValueError("batch_size 应在 1 到 16 之间")
        if max_docs is not None and (type(max_docs) is not int or max_docs<0):
            raise ValueError("max_docs 应为非负整数")
        with self._guard:
            space=self.identity or ("ollama",MODEL,DIM,SCHEMA)
            generation=self._generation
            ready=time.monotonic()>=self.retry_at
        provider="unavailable"
        saved=0
        if ready:
            try:
                space=self.space()
                generation=self._snapshot_generation(space)
                provider="ollama"
            except MODEL_ERRORS as error:
                self._failure(error,generation)
        if provider=="ollama":
            rows=store.missing_vector_documents(ctx,space,limit=max_docs)
            for offset in range(0,len(rows),batch_size):
                if offset:
                    time.sleep(.005)
                with store._transaction() as db:
                    hidden=store._restricted(db,ctx["role_id"])[0]
                batch=[row for row in rows[offset:offset+batch_size] if row["memory_id"] not in hidden]
                if not batch: continue
                texts=[embedding_text(m) for m in batch]
                try:
                    vectors=self.encode(texts,60)
                    self._snapshot_generation(space)
                except MODEL_ERRORS as error:
                    self._failure(error,generation)
                    provider="unavailable"
                    break
                keys=[(*space,ctx["role_id"],m["memory_id"],m["revision"],hashlib.sha256(text.encode()).hexdigest())
                      for m,text in zip(batch,texts,strict=True)]
                _,inserted=self._save_batch(store,keys,vectors,background_role=ctx["role_id"])
                saved+=inserted
        if provider=="ollama":
            self._success(generation)
        remaining=store.missing_vector_documents(ctx,space,count_only=True)
        return {"saved":saved,"remaining":remaining,"provider":provider}

    def similarities(self, store, role, query, rows):
        if not rows:
            if self.online_query_only:
                return self._lexical(query,[],query_only=True,deferred_backfill=0)
            return {}, {"provider":"none","misses":0}
        docs = [(r["memory"], embedding_text(r["memory"])) for r in rows]
        deferred = len(docs)
        with self._guard:
            generation=self._generation
            ready=time.monotonic()>=self.retry_at
        if ready:
            try:
                space = self.space()
                generation=self._snapshot_generation(space)
                keys = [(*space,role,m["memory_id"],m["revision"],hashlib.sha256(text.encode()).hexdigest()) for m,text in docs]
                vectors = {}
                with store._transaction() as db:
                    for key in keys:
                        rec = db.execute("SELECT embedding FROM memory_vectors WHERE (provider,model_id,dim,doc_schema_version,role,memory_id,revision,text_sha256)=(?,?,?,?,?,?,?,?)",key).fetchone()
                        if rec:
                            vectors[key] = struct.unpack("<"+str(DIM)+"f",rec[0])
                def document_scores(q):
                    scores = {}
                    for row, key in zip(rows, keys):
                        vec = vectors.get(key)
                        if vec is not None:
                            row["_mmr_vector"] = vec
                        scores[key[5]] = sum(a*b for a,b in zip(q,vec)) if vec is not None else 0.0
                    return scores
                missing = [(k, t) for k,(_,t) in zip(keys,docs) if k not in vectors]
                deferred = len(missing)
                if self.online_query_only:
                    if vectors:
                        q, = self.encode([QUERY_INSTRUCTION+query], self.query_timeout)
                        self._snapshot_generation(space)
                        scores = document_scores(q)
                        return scores, {"provider":"ollama","model_space":space,"misses":deferred,
                                        "hits":len(vectors),"query_only":True,"deferred_backfill":deferred}
                    return self._lexical(query,docs,query_only=True,deferred_backfill=deferred)
                q, = self.encode([QUERY_INSTRUCTION+query], self.query_timeout)
                self._snapshot_generation(space)
                deadline = time.monotonic() + self.doc_budget
                for offset in range(0,len(missing),8):
                    chunk = missing[offset:offset+8]
                    try:
                        remaining = deadline-time.monotonic()
                        if remaining <= 0:
                            raise TimeoutError("document embedding budget")
                        result = self.encode([text for _,text in chunk], remaining)
                        self._snapshot_generation(space)
                    except MODEL_ERRORS as error:
                        if not vectors:
                            raise
                        self._failure(error,generation)
                        break
                    encoded,_ = self._save_batch(store,[key for key,_ in chunk],result)
                    vectors.update(encoded)
                return document_scores(q), {
                    "provider":"ollama","model_space":space,"misses":len(missing),"hits":len(keys)-len(missing),
                    "partial_missing":len(keys)-len(vectors)}
            except MODEL_ERRORS as error:
                self._failure(error,generation)
        return self._lexical(query,docs,**({"query_only":True,"deferred_backfill":deferred} if self.online_query_only else {}))

    def _lexical(self,query,docs,**diagnostics):
        if docs:
            with self._guard:
                self.fallback_count += 1
        encoding = CharacterNgrams().encode([query,*[t for _,t in docs]])
        q = _unit_vector(encoding[0])
        return {m["memory_id"]:sum(q.get(k,0)*w for k,w in _unit_vector(v).items())
                for (m,_),v in zip(docs,encoding[1:])}, {"provider":"character-ngrams","fallback":True,**diagnostics}
