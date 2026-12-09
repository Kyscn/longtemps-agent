"""Public, label-free requests. The offline responder is a deliberately simple control."""
import hashlib
import json
import re


ANSWER_PROMPT = "你与一名虚构用户对话。按当前有效习惯和有依据的材料回答问题。无法确定时请澄清或说明不清楚。只输出你对用户说的话。"
EXTRACT_PROMPT = ('从虚构用户本次原话中抽取可单独记忆的事实、偏好、约定和经历。区分前文、引导应和、猜测和临时要求。'
                  '返回 JSON 对象 {"items":[{"kind":"fact|preference|agreement|event",'
                  '"evidence":"逐字引用本次原话","value":"最短核心值","kind_candidates":[]}]}。无条目返回空列表。')


def messages(system, payload):
    return [{"role": "system", "content": system},
            {"role": "user", "content": json.dumps(payload, ensure_ascii=False, separators=(",", ":"))}]


class Responder:
    def __init__(self, model=None, growth_cap=360):
        self.model = model
        self.growth_cap = growth_cap
        self.cache = {}
        self.calls = []

    def name(self):
        return getattr(self.model, "name", None) or ("configured" if self.model else "fixture-reader-v1")

    def generate(self, system, payload, purpose, fallback, *, reuse=True, max_tokens=360):
        if purpose in {"growth", "blind_growth"}:
            max_tokens = self.growth_cap
        request = messages(system, payload)
        digest = hashlib.sha256(json.dumps(request, ensure_ascii=False).encode()).hexdigest()
        if reuse and digest in self.cache:
            return {**self.cache[digest], "reused": True}
        if self.model:
            result = self.model.generate(request, purpose=purpose, max_tokens=max_tokens)
            usage = result.get("usage") or {}
            if (result.get("provider") == "deepseek-account"
                    and type(usage.get("total_tokens")) is int
                    and type(usage.get("completion_tokens")) is int):
                # Official total includes cached input. Older capture code exposed
                # inputTokens alone, which omits cached reads and writes.
                result = {**result, "usage": {**usage, "prompt_tokens":
                          usage["total_tokens"] - usage["completion_tokens"]}}
        else:
            result = {"text": fallback(payload), "usage": None, "first_token_ms": None,
                      "elapsed_ms": None, "model": self.name()}
        result = {**result, "reused": False, "request_sha256": digest}
        self.calls.append({k: v for k, v in {**result, "purpose": purpose}.items() if k != "text"})
        if reuse:
            self.cache[digest] = result
        return result


def echo_reply(payload):
    items = payload["materials"]
    if not items:
        return "我还不清楚，你能补充一点线索吗？"
    return items[0]["text"]


def fixture_extract(payload):
    text = payload["utterance"]
    items = []
    if not re.search(r"如果|假如|也许|[?？]|^(嗯|这次|没别的)", text):
        for phrase in re.split(r"[；;。]", text):
            if not phrase:
                continue
            if re.search(r"以后|咱们|我们一起", phrase):
                kind = "agreement"
            elif re.search(r"平时|通常|更喜欢|平日|每次", phrase):
                kind = "preference"
            elif re.search(r"现在|目前|名字|叫|名是|是|有", phrase):
                kind = "fact"
            else:
                kind = "event"
            items.append({"kind": kind, "evidence": phrase, "value": phrase, "kind_candidates": []})
    return json.dumps({"items": items}, ensure_ascii=False)


def decode_items(text):
    source = re.sub(r"^\s*```(?:json)?\s*|\s*```\s*$", "", text.strip())
    try:
        found = json.loads(source)["items"]
        if not isinstance(found, list) or any(not isinstance(x, dict) or
                x.get("kind") not in ("event", "fact", "preference", "agreement")
                or not all(isinstance(x.get(k), str) and x[k] for k in ("evidence", "value"))
                for x in found):
            raise ValueError("items schema")
        return found, None
    except (ValueError, TypeError, KeyError) as exc:
        return [], type(exc).__name__
