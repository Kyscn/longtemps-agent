"""Load the packaged handbook by content, including edits made in a running service."""
from functools import lru_cache
from hashlib import sha256
from pathlib import Path

_DIRECTORY = Path(__file__).parent
_NAMES = frozenset({"affect", "consolidation_scoring", "retrieval_curation"})


@lru_cache(maxsize=12)
def _decode(data: bytes) -> tuple[str, str]:
    return data.decode("utf-8"), sha256(data).hexdigest()


def version(name: str) -> tuple[str, str]:
    if name not in _NAMES:
        raise ValueError("Unknown skill name")
    return _decode((_DIRECTORY / (name + ".md")).read_bytes())


def load_skill(name: str) -> str:
    return version(name)[0]


def skill_digest(name: str) -> str:
    return version(name)[1]
