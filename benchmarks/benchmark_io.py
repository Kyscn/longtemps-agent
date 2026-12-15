"""Pinned public inputs, native bridge transport, and crash-safe usage accounting."""
import ast
import hashlib
import json
import math
import os
import re
import sqlite3
import subprocess
import threading
import time
import urllib.error
import urllib.request
from contextlib import closing
from decimal import Decimal
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
QWEN = "qwen-flash"
JUDGE = "deepseek-v4.1-flash-1017"
EMBED = "qwen3-embedding:0.6b"
BASE = "https://dashscope.aliyuncs.com/compatible-mode/v1"
OFFICIAL = ("https://raw.githubusercontent.com/xiaowu0162/LongMemEval/"
            "9e0b455f4ef0e2ab8f2e582289761153549043fc/src/evaluation/evaluate_qa.py")
OFFICIAL_HASH = "ecce9c4c79dc89d99534ac17b383a5cbb5b9f0c69ee98adaf0684742e3d95251"
LOCKED = """
0862e8bf c8c3f81d 118b2229 c19f7a0b d52b4f67
8cf51dda 352ab8bd 1d4da289 89527b6b eaca4986
6b7dfb22 8a2466db 95228167 07b6f563 fca70973
gpt4_6ed717ea gpt4_f420262c gpt4_7bc6cf22 c8090214 8077ef71
f685340e 07741c44 affe2881 c4ea545c a2f3aa27
gpt4_a56e767c 80ec1f4f 6456829e efc3f7c2 46a3abf7
60bf93ed_abs 0ddfec37_abs 0862e8bf_abs 2133c1b5_abs gpt4_70e84552_abs
""".split()
PROBE = LOCKED[::5]


def raw(obj):
    return json.dumps(obj, ensure_ascii=False, separators=(",", ":")).encode()


def digest(blob):
    return hashlib.sha256(blob).hexdigest()


def save(path, obj):
    tmp = path.with_suffix(path.suffix + ".tmp")
    with tmp.open("w", encoding="utf8") as f:
        json.dump(obj, f, ensure_ascii=False, indent=2)
        f.flush()
        os.fsync(f.fileno())
    os.replace(tmp, path)


def read(path):
    return json.loads(path.read_text(encoding="utf-8-sig"))


CLOCK_VERSION = "dataset-civil+08:00/chronological-v2"
CACHE_VERSION = "ollama-exact-five-v1"


def protocol_manifest():
    files = [p for p in (ROOT/"persona_memory").rglob("*") if p.is_file() and
             p.suffix in {".py",".sql",".json",".md"}]
    files.extend((ROOT/"dsh"/"dist"/"host").glob("*.js"))
    files.extend(p for p in Path(__file__).parent.iterdir() if p.suffix in {".py",".mjs"})
    hashes = {p.relative_to(ROOT).as_posix(): digest(p.read_bytes()) for p in sorted(files)}
    sha = subprocess.check_output(["git","-C",str(ROOT),"rev-parse","HEAD"],text=True).strip()
    manifest = dict(baseline_git_sha=sha, files=hashes, official_evaluator_sha256=OFFICIAL_HASH,
                    extract_model=QWEN, answer_model=QWEN, judge_model=JUDGE, embedding_model=EMBED,
                    enable_thinking=False, clock_protocol=CLOCK_VERSION, vector_cache=CACHE_VERSION,
                    endpoint=BASE, answer_max_tokens=512)
    return dict(**manifest,sha256=digest(raw(manifest)))


def bind_protocol(home, manifest):
    signature = home/"protocol.json"
    if signature.exists():
        if read(signature) != manifest:
            raise StopRun("protocol signature mismatch")
    elif any(p.name not in {"run.lock","validation","official_evaluate_qa.py"} for p in home.iterdir()):
        raise StopRun("existing run has no protocol signature")
    else:
        save(signature,manifest)


def dataset(path, subset):
    doc = read(path)
    rows = [x["s_cleaned"] for x in doc["questions"]] if isinstance(doc, dict) else doc
    by_id = {r["question_id"]: r for r in rows}
    if len(rows) != len(by_id):
        raise ValueError("duplicate question ID")
    if subset == "full500" and len(rows) != 500:
        raise ValueError("full500 requires the official S corpus")
    if subset == "full500" and (sum(q.endswith("_abs") for q in by_id)!=30 or not set(LOCKED)<=by_id.keys()):
        raise ValueError("unexpected S corpus IDs or abstention count")
    ids = {"probe7": PROBE, "locked35": LOCKED, "full500": list(by_id)}[subset]
    return [by_id[k] for k in ids]


def pairs(messages):
    user = None
    for m in messages:
        if m["role"] == "user":
            if user is not None:
                yield user, ""
            user = m["content"]
        elif m["role"] == "assistant":
            yield user or "", m["content"]
            user = None
        else:
            raise ValueError("unexpected speaker")
    if user is not None:
        yield user, ""


def official_prompt(path):
    if not path.exists():
        with urllib.request.urlopen(OFFICIAL, timeout=30) as response:
            data = response.read()
        if digest(data) != OFFICIAL_HASH:
            raise ValueError("upstream evaluator changed")
        path.write_bytes(data)
    data = path.read_bytes()
    if digest(data) != OFFICIAL_HASH:
        raise ValueError("wrong official evaluator digest")
    tree = ast.parse(data)
    tree.body = [n for n in tree.body if isinstance(n, ast.FunctionDef) and n.name == "get_anscheck_prompt"]
    scope = {"__builtins__": {"NotImplementedError": NotImplementedError}}
    exec(compile(tree, "official-evaluator", "exec"), scope)
    return scope["get_anscheck_prompt"]


def bridge(packet, handler=None):
    env = {k: os.environ[k] for k in ("PATH", "SYSTEMROOT", "WINDIR", "TEMP", "TMP") if k in os.environ}
    with subprocess.Popen(["node", str(Path(__file__).with_name("host_bridge.mjs"))],
                          stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True, encoding="utf8",
                          env={**env, "TZ": "Asia/Hong_Kong", "PYTHONDONTWRITEBYTECODE": "1"}) as proc:
        try:
            def send(obj):
                proc.stdin.write(json.dumps(obj, ensure_ascii=False) + "\n")
                proc.stdin.flush()
            send(packet)
            for line in proc.stdout:
                msg = json.loads(line)
                if msg["type"] == "done":
                    return msg["result"]
                if msg["type"] == "failure":
                    raise RuntimeError(msg["message"])
                send(handler(msg))
            raise RuntimeError("host bridge terminated before receipt")
        finally:
            if proc.poll() is None:
                proc.terminate()


class StopRun(RuntimeError):
    pass


class NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *args):
        return None


def price_units(model, n, m):
    # Integer units of 1e-8 CNY. Busy-hour list price is a conservative ceiling.
    if model == JUDGE:
        return 200*n + 800*m
    inp, out = (15, 150) if n <= 128000 else (60, 600) if n <= 256000 else (120, 1200)
    return inp*n + out*m


class Ledger:
    def __init__(self, home, budget, secret, base=BASE, transport=None, cloud_concurrency=2):
        if base.rstrip("/").removesuffix("/chat/completions") != BASE:
            raise ValueError("this priced protocol requires the Beijing DashScope endpoint")
        self.path = home / "usage.sqlite3"
        self.limit = int(Decimal(str(budget))*100_000_000)
        self.secret = secret
        self.transport = transport or self.post
        if not 1 <= cloud_concurrency <= 3:
            raise ValueError("cloud concurrency out of range")
        self.channel = threading.BoundedSemaphore(cloud_concurrency)
        self.condition = threading.Condition()
        self.active = {}
        self.retry_after = 0.0
        self.cancelled = threading.Event()
        with closing(sqlite3.connect(self.path)) as db:
            db.execute("""CREATE TABLE IF NOT EXISTS calls(
                id INTEGER PRIMARY KEY,q TEXT,arm TEXT,kind TEXT,label TEXT,hash TEXT,
                state TEXT,reserved INTEGER,cost INTEGER,input_tokens INTEGER,output_tokens INTEGER,
                seconds REAL,receipt TEXT)""")
            db.commit()
            if db.execute("SELECT 1 FROM calls WHERE state IN (\x27pending\x27,\x27invalid\x27) LIMIT 1").fetchone():
                raise StopRun("unsettled reservation or invalid receipt")

    def post(self, payload):
        request = urllib.request.Request(BASE+"/chat/completions", data=payload, headers={
            "Authorization": "Bearer "+self.secret, "Content-Type": "application/json"})
        with urllib.request.build_opener(NoRedirect()).open(request, timeout=180) as resp:
            return resp.read()

    def call(self, q, arm, kind, label, messages, tools=None):
        model = JUDGE if kind == "judge" else QWEN
        limit = {"extract": 4096, "answer": 512, "judge": 16}[kind]
        req = dict(model=model, enable_thinking=False, temperature=0, max_tokens=limit, messages=messages)
        if tools:
            req.update(tools=[{"type":"function","function":x} for x in tools],
                       tool_choice={"type":"function","function":{"name":"return_json_object"}})
        body = raw(req)
        if self.secret and self.secret.encode() in body:
            raise StopRun("credential matched request")
        key = (q, arm, kind, label, digest(body))
        bound = len(body)+128*len(messages)+1024
        reserve = price_units(model, bound, limit)
        with self.channel, closing(sqlite3.connect(self.path,timeout=60)) as db:
            for attempt in range(4):
                with self.condition:
                    while key in self.active.values() and not self.cancelled.is_set():
                        self.condition.wait()
                    if self.cancelled.is_set():
                        raise StopRun("unsettled reservation or campaign halted")
                    delay = self.retry_after - time.monotonic()
                    while delay > 0:
                        self.condition.wait(delay)
                        if self.cancelled.is_set():
                            raise StopRun("unsettled reservation or campaign halted")
                        delay = self.retry_after - time.monotonic()
                    db.execute("BEGIN IMMEDIATE")
                    old = db.execute("SELECT receipt FROM calls WHERE (q,arm,kind,label,hash)=(?,?,?,?,?) AND state='settled'",key).fetchone()
                    if old:
                        db.rollback()
                        return json.loads(old[0])
                    pending = dict(db.execute("SELECT id,reserved FROM calls WHERE state='pending'"))
                    if pending.keys() - self.active.keys():
                        self.cancelled.set()
                        raise StopRun("unsettled reservation")
                    spent, = db.execute("SELECT coalesce(sum(cost),0) FROM calls").fetchone()
                    if spent + sum(pending.values()) + reserve > self.limit:
                        raise StopRun("budget reservation would exceed cap")
                    idx = db.execute("INSERT INTO calls(q,arm,kind,label,hash,state,reserved) VALUES(?,?,?,?,?,'pending',?)",(*key,reserve)).lastrowid
                    db.commit()
                    self.active[idx] = key
                start = time.monotonic()
                try:
                    data = self.transport(body)
                    return self.settle(db,idx,data,model,kind,bound,limit,start)
                except urllib.error.HTTPError as error:
                    if not 400 <= error.code < 500:
                        self.cancelled.set()
                        raise StopRun("provider error with unsettled reservation") from None
                    state = {400:"bad_request",401:"authentication",403:"forbidden",429:"rate_limited"}.get(error.code,"client_error")
                    if error.code == 400 and re.search(rb"context.length|maximum context|range of input length|input.{0,16}too long",error.read(8192),re.I):
                        state = "context_length_exceeded"
                    db.execute("UPDATE calls SET state=?,cost=0 WHERE id=?",(state,idx))
                    db.commit()
                    if state == "rate_limited" and attempt < 3:
                        with self.condition:
                            self.retry_after = max(self.retry_after,time.monotonic()+2**attempt)
                        continue
                    if state != "context_length_exceeded":
                        self.cancelled.set()
                    raise StopRun(state) from None
                except urllib.error.URLError as error:
                    import socket
                    if isinstance(error.reason,(socket.gaierror,ConnectionRefusedError)):
                        db.execute("UPDATE calls SET state='not_sent',cost=0 WHERE id=?",(idx,))
                        db.commit()
                    self.cancelled.set()
                    raise StopRun("provider connection failed") from None
                except BaseException:
                    self.cancelled.set()
                    raise
                finally:
                    with self.condition:
                        self.active.pop(idx,None)
                        self.condition.notify_all()

    def settle(self,db,idx,data,model,kind,bound,limit,start):
        if self.secret and self.secret.encode() in data:
            raise StopRun("credential matched provider response")
        result = json.loads(data)
        choice = result["choices"][0]
        usage = result["usage"]
        n, m = usage["prompt_tokens"], usage["completion_tokens"]
        if not all(type(v) is int and v >= 0 for v in (n,m)) or n>bound or m>limit:
            raise StopRun("usage exceeds reservation or invalid usage")
        cost = price_units(model,n,m)
        record = dict(text=choice["message"].get("content") or "", tool_calls=choice["message"].get("tool_calls") or [],
                      finish_reason=choice["finish_reason"], model=result["model"], request_id=result.get("id"),
                      usage=usage, enable_thinking=False, cost_cny=cost/1e8)
        valid = result["model"] == model and not choice["message"].get("reasoning_content") and not (
            usage.get("completion_tokens_details") or {}).get("reasoning_tokens")
        db.execute("UPDATE calls SET state=?,cost=?,input_tokens=?,output_tokens=?,seconds=?,receipt=? WHERE id=?",
                   ("settled" if valid else "invalid",cost,n,m,time.monotonic()-start,json.dumps(record),idx))
        db.commit()
        if not valid:
            self.cancelled.set()
            raise StopRun("provider model or reasoning mismatch")
        if kind=="extract" and not record["tool_calls"]:
            self.cancelled.set()
        return record
