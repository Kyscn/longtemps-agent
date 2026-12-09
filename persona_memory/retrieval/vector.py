"""Optional local vector retrieval across an already authorized pool of memories."""

from collections import Counter
from collections.abc import Mapping
from hashlib import sha256
import json
import math
import re
from time import perf_counter
import unicodedata


class CharacterNgrams:
    """Offline lexical control. A local embedding encoder can replace this provider."""

    name = "character-ngrams"
    version = "1"

    def encode(self, texts):
        vectors = []
        for text in texts:
            features = Counter()
            normalized = unicodedata.normalize("NFKC", text).casefold()
            for word in re.findall(r"[^\W_]+", normalized):
                if len(word) == 1:
                    features[word] += 1
                features.update(word[i:i + 2] for i in range(len(word) - 1))
            vectors.append(features)
        return vectors


def _query_text(spec):
    if spec.get("query_text"):
        return spec["query_text"]
    parts = []
    for key in ("entities", "topics", "scene_cues"):
        parts.extend(spec.get(key) or [])
    for key in ("must", "must_not"):
        parts.extend(str(item["value"]) for item in spec.get(key, []) if "value" in item)
    if spec.get("asked_key"):
        parts.append(spec["asked_key"])
    return " ".join(parts)


def _document_text(memory):
    parts = [memory.get("body", "")]
    for entity in memory.get("entities") or []:
        if isinstance(entity, Mapping):
            parts.append(entity.get("name") or entity.get("key"))
            aliases = entity.get("aliases") or []
            parts.extend([aliases] if isinstance(aliases, str) else aliases)
        else:
            parts.append(entity)
    parts.extend(memory.get("topics") or [])
    for attr in memory.get("attributes") or []:
        if attr.get("value") is not None:
            value = str(attr["value"])
            parts.append("不" + value if attr.get("polarity") == "denied" else value)
    return " ".join(filter(None, parts))


def embedding_text(memory):
    if not memory.get("canonical_text") and not memory.get("tags"):
        return memory.get("body") or _document_text(memory)
    return " ".join(filter(None,[memory.get("canonical_text"),_document_text(memory),*memory.get("tags",[])]))


def _projection(spec, authorized_rows):
    docs = {}
    roles = set()
    for row in authorized_rows:
        memory = row.get("memory", row)
        roles.add(memory.get("role_id"))
        key = (memory["memory_id"], memory["revision"])
        doc = embedding_text(memory) if memory.get("canonical_text") or memory.get("tags") else _document_text(memory)
        if key in docs and docs[key] != doc:
            raise ValueError("conflicting vector documents for the same memory revision")
        docs[key] = doc
    if len(roles) > 1:
        raise ValueError("vector pool must be scoped to one role")
    keys = sorted(docs)
    query = _query_text(spec)
    # Fingerprint only inputs to this experiment. Never include text in diagnostics.
    projection = [spec, next(iter(roles), None), [[*key, docs[key]] for key in keys]]
    encoded = json.dumps(projection, ensure_ascii=False, separators=(",", ":"), sort_keys=True)
    return keys, query, [docs[key] for key in keys], sha256(encoded.encode()).hexdigest()


def _unit_vector(vector):
    if isinstance(vector, Mapping):
        items = vector.items()
    else:
        items = enumerate(vector)
    weights = {key: float(value) for key, value in items}
    if not all(math.isfinite(value) for value in weights.values()):
        raise ValueError("non-finite vector component")
    magnitude = math.hypot(*weights.values())
    if not magnitude:
        return {}
    return {key: value / magnitude for key, value in weights.items() if value}


def search(spec, authorized_rows, *, enabled=True, provider=None, limit=12, min_similarity=0.15):
    """Return {(id, revision): cosine}, plus JSON diagnostics for a paired replay.

    The caller supplies scoped rows. An encoder can only return vectors for the
    supplied texts, never memories, IDs or search results. Its encode(texts)
    returns dense or sparse vectors, or {"vectors": ..., "usage": {"input_tokens": N}}.
    No token estimate is substituted for missing usage from an injected encoder.
    """
    started = perf_counter()
    if type(limit) is not int or limit < 0:
        raise ValueError("limit must be a non-negative integer")
    if not 0 <= min_similarity <= 1:
        raise ValueError("min_similarity must be within [0, 1]")
    encoder = CharacterNgrams() if provider is None else provider
    keys, query, documents, fingerprint = _projection(spec, authorized_rows)
    hits = {}
    metrics = {
        "enabled": enabled, "provider": encoder.name, "provider_version": encoder.version,
        "input_sha256": fingerprint, "authorized_documents": len(keys), "limit": limit,
        "min_similarity": min_similarity, "encoded_texts": 0, "encoded_characters": 0,
        "embedding_input_tokens": 0, "encode_ms": 0.0,
    }
    if enabled and limit and keys and query.strip():
        texts = [query, *documents]
        encode_start = perf_counter()
        result = encoder.encode(texts)
        metrics["encode_ms"] = (perf_counter() - encode_start) * 1000
        metrics["encoded_texts"] = len(texts)
        metrics["encoded_characters"] = sum(map(len, texts))
        if isinstance(result, Mapping):
            vectors = list(result["vectors"])
            usage = result.get("usage", {}).get("input_tokens")
            if usage is not None and (type(usage) is not int or usage < 0):
                raise ValueError("invalid embedding token usage")
            metrics["embedding_input_tokens"] = usage
        else:
            vectors = list(result)
            metrics["embedding_input_tokens"] = 0 if isinstance(encoder, CharacterNgrams) else None
        if len(vectors) != len(texts):
            raise ValueError("encoder must return exactly one vector per input")
        sparse = isinstance(vectors[0], Mapping)
        if any(isinstance(v, Mapping) != sparse for v in vectors):
            raise ValueError("encoder mixed sparse and dense vectors")
        if not sparse and any(len(v) != len(vectors[0]) for v in vectors):
            raise ValueError("inconsistent dense vector dimensions")
        query_vector = _unit_vector(vectors[0])
        ranked = []
        for key, vector in zip(keys, vectors[1:]):
            unit = _unit_vector(vector)
            cosine = min(1.0, sum(value * unit.get(k, 0.0) for k, value in query_vector.items()))
            if cosine > 0 and cosine >= min_similarity:
                ranked.append((key, cosine))
        ranked.sort(key=lambda pair: (-pair[1], pair[0]))
        hits = dict(ranked[:limit])
    metrics["hit_count"] = len(hits)
    metrics["elapsed_ms"] = (perf_counter() - started) * 1000
    return hits, metrics
