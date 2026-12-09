"""Loopback-only embedding and revision-scoped SQLite cache for authorized rows."""
import hashlib
import http.client
import json
import math
import os
import struct
import time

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


class LocalEmbedding:
    def __init__(self, *, online_query_only=False):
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

    def _success(self):
        self.provider = "ollama"
        self.consecutive_failures = 0
        self.last_error_code = None
        self.retry_at = 0

    def _failure(self, error):
        self.provider = "unavailable"
        self.consecutive_failures += 1
        self.last_error_code = type(error).__name__
        self.retry_at = time.monotonic() + (3, 8, 15)[min(self.consecutive_failures, 3)-1]

    def health(self, store, ctx):
        space = self.identity or ("ollama", MODEL, DIM, SCHEMA)
        return {"provider":self.provider, "model":MODEL, "prewarmed":self.prewarmed,
                "consecutive_failures":self.consecutive_failures, "fallback_count":self.fallback_count,
                "last_error_code":self.last_error_code, "missing_vectors":store.missing_vector_documents(ctx,space,count_only=True)}

    def sync_space(self, value):
        if (not isinstance(value,list) or len(value)!=4 or value[0]!="ollama"
                or not isinstance(value[1],str) or not value[1].startswith(MODEL+"@")
                or len(value[1])>180 or value[2:]!=[DIM,SCHEMA]):
            raise ValueError("invalid embedding space")
        self.identity = tuple(value)
        self.refresh_at = time.monotonic()+30
        self.prewarmed = True
        self._success()
        return {"ready":True}

    def request(self, path, body=None, timeout=1):
        conn = http.client.HTTPConnection("127.0.0.1", 11434, timeout=timeout)
        try:
            conn.request("POST" if body is not None else "GET", path,
                         body=json.dumps(body, ensure_ascii=False).encode() if body is not None else None,
                         headers={"Content-Type":"application/json"})
            response = conn.getresponse()
            if response.status != 200:
                raise ValueError("local embedding unavailable")
            return json.loads(response.read())
        finally:
            conn.close()

    def space(self, timeout=None):
        if time.monotonic() >= self.refresh_at:
            try:
                tags = self.request("/api/tags", timeout=self.space_timeout if timeout is None else timeout)["models"]
            except (OSError, http.client.HTTPException):
                if self.identity is None:
                    raise
                self.refresh_at = time.monotonic()+10
                return self.identity
            digest = next((r["digest"] for r in tags if r["name"] == MODEL), None)
            if not digest:
                raise ValueError("embedding model missing")
            self.identity = ("ollama", MODEL+"@"+digest, DIM, SCHEMA)
            self.refresh_at = time.monotonic()+30
        return self.identity

    def prewarm(self, *, timeout=15.0):
        start = time.monotonic()
        self.refresh_at = 0
        try:
            space = self.space(timeout=min(timeout, 2.0))
            self.encode(["预热"], timeout)
            self.prewarmed = True
            self._success()
            result = {"ready":True, "provider":"ollama", "model_space":list(space)}
        except MODEL_ERRORS as error:
            self.prewarmed = False
            self._failure(error)
            result = {"ready":False, "provider":"unavailable", "model_space":None}
        return {**result, "elapsed_ms":(time.monotonic()-start)*1000}

    def encode(self, texts, timeout):
        values = self.request("/api/embed", {"model":MODEL,"input":texts,"keep_alive":"30m"}, timeout)["embeddings"]
        if len(values) != len(texts):
            raise ValueError("embedding batch length")
        unit = []
        for v in values:
            if len(v) != DIM or not all(isinstance(x,(int,float)) and math.isfinite(x) for x in v):
                raise ValueError("invalid embedding")
            norm = math.hypot(*v)
            if not norm or not math.isfinite(norm):
                raise ValueError("empty embedding")
            unit.append([x/norm for x in v])
        self._success()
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
        space=self.identity or ("ollama",MODEL,DIM,SCHEMA)
        provider="unavailable"
        saved=0
        if time.monotonic()>=self.retry_at:
            try:
                space=self.space()
                provider="ollama"
            except MODEL_ERRORS as error:
                self._failure(error)
        if provider=="ollama":
            rows=store.missing_vector_documents(ctx,space,limit=max_docs)
            for offset in range(0,len(rows),batch_size):
                if offset:
                    time.sleep(.005)
                batch=rows[offset:offset+batch_size]
                texts=[embedding_text(m) for m in batch]
                try:
                    vectors=self.encode(texts,60)
                except MODEL_ERRORS as error:
                    self._failure(error)
                    provider="unavailable"
                    break
                keys=[(*space,ctx["role_id"],m["memory_id"],m["revision"],hashlib.sha256(text.encode()).hexdigest())
                      for m,text in zip(batch,texts,strict=True)]
                _,inserted=self._save_batch(store,keys,vectors,background_role=ctx["role_id"])
                saved+=inserted
        if provider=="ollama":
            self._success()
        remaining=store.missing_vector_documents(ctx,space,count_only=True)
        return {"saved":saved,"remaining":remaining,"provider":provider}

    def similarities(self, store, role, query, rows):
        if not rows:
            if self.online_query_only:
                return self._lexical(query,[],query_only=True,deferred_backfill=0)
            return {}, {"provider":"none","misses":0}
        docs = [(r["memory"], embedding_text(r["memory"])) for r in rows]
        deferred = len(docs)
        if time.monotonic() >= self.retry_at:
            try:
                space = self.space()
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
                        scores = document_scores(q)
                        return scores, {"provider":"ollama","model_space":space,"misses":deferred,
                                        "hits":len(vectors),"query_only":True,"deferred_backfill":deferred}
                    return self._lexical(query,docs,query_only=True,deferred_backfill=deferred)
                q, = self.encode([QUERY_INSTRUCTION+query], self.query_timeout)
                deadline = time.monotonic() + self.doc_budget
                for offset in range(0,len(missing),8):
                    chunk = missing[offset:offset+8]
                    try:
                        remaining = deadline-time.monotonic()
                        if remaining <= 0:
                            raise TimeoutError("document embedding budget")
                        result = self.encode([text for _,text in chunk], remaining)
                    except MODEL_ERRORS as error:
                        if not vectors:
                            raise
                        self._failure(error)
                        break
                    encoded,_ = self._save_batch(store,[key for key,_ in chunk],result)
                    vectors.update(encoded)
                return document_scores(q), {
                    "provider":"ollama","model_space":space,"misses":len(missing),"hits":len(keys)-len(missing),
                    "partial_missing":len(keys)-len(vectors)}
            except MODEL_ERRORS as error:
                self._failure(error)
        return self._lexical(query,docs,**({"query_only":True,"deferred_backfill":deferred} if self.online_query_only else {}))

    def _lexical(self,query,docs,**diagnostics):
        if docs:
            self.fallback_count += 1
        encoding = CharacterNgrams().encode([query,*[t for _,t in docs]])
        q = _unit_vector(encoding[0])
        return {m["memory_id"]:sum(q.get(k,0)*w for k,w in _unit_vector(v).items())
                for (m,_),v in zip(docs,encoding[1:])}, {"provider":"character-ngrams","fallback":True,**diagnostics}
