"""Recoverable model requests for the frozen replay. Store only fictional trial results."""
from collections import Counter
from concurrent.futures import ThreadPoolExecutor, as_completed
import hashlib
import json
from pathlib import Path
from time import sleep


class BatchModel:
    def __init__(self, provider, directory, seed):
        self.provider = provider
        self.name = provider.name
        self.directory = Path(directory)
        self.directory.mkdir(parents=True, exist_ok=True)
        self.seed = seed
        self.requests = {}
        self.counts = Counter()
        self.collecting = True

    def generate(self, messages, *, purpose, max_tokens):
        spec = [self.name, self.seed, purpose, max_tokens, messages]
        base = json.dumps(spec, ensure_ascii=False, separators=(",", ":"))
        self.counts[base] += 1
        # Identical extraction requests on three trials must produce distinct calls.
        trial = self.counts[base] if purpose == "extract" else 1
        digest = hashlib.sha256(f"{trial}/{base}".encode()).hexdigest()
        path = self.directory / (digest + ".json")
        if self.collecting:
            self.requests[digest] = (messages, purpose, max_tokens)
            return {"text": '{"items":[]}', "model": self.name}
        return json.loads(path.read_text(encoding="utf-8"))

    def execute(self, workers, cached_only=False):
        from .replay import save
        from .service_model import ModelUnavailable
        def send(key):
            path = self.directory / (key + ".json")
            if path.exists():
                data = json.loads(path.read_text(encoding="utf-8"))
                if isinstance(data.get("text"), str) and (data["text"] or
                        data.get("finish", {}).get("kind") == "max-tokens"):
                    return
            if cached_only:
                raise FileNotFoundError(f"missing completed fictional observation {key}")
            messages, purpose, max_tokens = self.requests[key]
            for attempt in range(3):
                try:
                    reply = self.provider.generate(messages, purpose=purpose, max_tokens=max_tokens)
                    if not reply.get("text") and reply.get("finish", {}).get("kind") != "max-tokens":
                        raise ModelUnavailable("empty model output")
                    save(path, reply)
                    return
                except ModelUnavailable:
                    if attempt == 2:
                        raise
                    sleep(2 ** attempt)
        keys = list(self.requests)
        # A transport failure should surface before dispatching the remaining corpus.
        unobserved = next((k for k in keys if not (self.directory / (k + ".json")).exists()), None)
        if unobserved:
            send(unobserved)
        with ThreadPoolExecutor(max_workers=workers) as pool:
            futures = [pool.submit(send, k) for k in keys if k != unobserved]
            try:
                for future in as_completed(futures):
                    future.result()
            except BaseException:
                for future in futures:
                    future.cancel()
                raise
        self.collecting = False
        self.counts.clear()
