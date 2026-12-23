import hashlib
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
PIN = 'd3a6a1a23c1eff737b9f63118f19fa3618fb851eeb95bc7abab60c2c5376d5ca'
VERSION = '3.2.0'
FORMAT = 32


def sha(b):
    return hashlib.sha256(b).hexdigest()


def require(condition):
    if not condition:
        raise RuntimeError('FROZEN_MISMATCH')


def safe(p):
    require(not p.is_symlink() and not p.is_junction())
    require(p.is_dir() or p.is_file() and p.stat().st_nlink == 1)


def check_version(version, fmt):
    require(version == VERSION and fmt == FORMAT)


def verify(root=ROOT):
    p = root/'provenance/frozen_upstream.json'
    safe(p.parent)
    safe(p)
    data = p.read_bytes()
    require(sha(data) == PIN)
    files = json.loads(data)
    require(len(files) == 18)
    for name, expected in files.items():
        p = root/name
        for parent in p.relative_to(root).parents:
            safe(root/parent)
        safe(p)
        b = p.read_bytes()
        require(len(b) == expected['size'] and sha(b) == expected['sha256'])
    engine = sorted(n for n in files if n.startswith('engine/'))
    require(sorted('engine/'+p.name for p in (root/'engine').iterdir()) == engine)
    require(not (root/'engine.py').exists())
    from engine import public_api, schema_v3
    for n in engine:
        mod = sys.modules[n[:-3].replace('/', '.')]
        require(Path(mod.__file__).resolve() == (ROOT/n).resolve())
    check_version(public_api.__version__, 32 if 'format INTEGER DEFAULT 32,' in schema_v3.DDL else None)
    return dict(engine=VERSION, format=FORMAT,
                engine_sha256=sha(''.join(files[n]['sha256'] for n in engine).encode()),
                prompt_sha256=files['contracts/prompts/v3_prompts.json']['sha256'])


VERSIONS = verify()
