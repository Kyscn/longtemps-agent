"""Offline encoder controls. No case metadata or corpus fitting."""
from hashlib import sha256
from math import hypot
import re
from threading import Event
from unicodedata import normalize

DIM = 384
CONCEPTS = (
    ("遗失", "丢掉", "弄丢", "找不着", "不见了"),
    ("修复", "补好", "修理", "修缮", "修好"),
    ("归还", "还给", "奉还", "送还"),
    ("搬迁", "迁居", "搬家", "乔迁"),
    ("自行车", "单车", "脚踏车"),
    ("雨伞", "雨具", "遮雨", "撑伞"),
    ("赠送", "礼物", "赠品", "馈赠"),
    ("寄存", "存放", "保管", "收纳"),
    ("预约", "预订", "订座"),
    ("火车", "列车", "铁路"),
)


def vector(text):
    text = normalize("NFKC", text).casefold()
    out = [0.] * DIM
    for i, words in enumerate(CONCEPTS):
        if any(w in text for w in words):
            out[i] = 7.
    for token in re.findall(r"[a-z0-9]+|[一-鿿]+", text):
        for n in (1, 2, 3):
            for j in range(len(token)-n+1):
                digest = sha256(token[j:j+n].encode()).digest()
                index = int.from_bytes(digest[:4], "big") % (DIM-16)
                out[16+index] += (1 if digest[4] & 1 else -1) * (.4 if n == 1 else .8)
    if not any(out):
        out[15] = 1.
    norm = hypot(*out)
    return [v/norm for v in out]


class Encoder:
    version = "1"

    def __init__(self, mode="det_fake"):
        self.name = mode
        self.model_space = "bench-" + mode + "-v1"
        self.entered, self.release = Event(), Event()
        self.calls = []

    def encode(self, texts):
        self.calls.append(list(texts))
        if self.name == "slow_blocking":
            self.entered.set()
            if not self.release.wait(12):
                raise TimeoutError("missing release")
        if self.name == "failing":
            raise TimeoutError("offline control")
        if self.name == "ollama":
            import http.client
            import json
            conn = http.client.HTTPConnection("127.0.0.1", 11434, timeout=10)
            try:
                conn.request("POST", "/api/embed", json.dumps(dict(model="bge-m3", input=texts)),
                             {"Content-Type": "application/json"})
                return json.loads(conn.getresponse().read())["embeddings"]
            finally:
                conn.close()
        return [vector(t) for t in texts]

    __call__ = encode


def make(mode):
    return None if mode == "none" else Encoder(mode)
