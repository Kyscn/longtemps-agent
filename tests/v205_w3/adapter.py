"""A fresh worker per policy, no expected answers or RPC policy switch."""
import json
import os
from pathlib import Path
import sys
from tempfile import TemporaryDirectory


def offline(event, args):
    if event == "socket.connect":
        raise PermissionError("offline experiment")


if __name__ == "__main__":
    sys.addaudithook(offline)
    root = Path.cwd()
    suites = Path(__file__).resolve().parents[1]
    sys.path[:0] = list(map(str, (root, suites/"v205_w2", suites/"v205_bench")))
    import adapter as frozen
    from adapter import run
    original = frozen.ask

    def measured(db,c,enc,*args,**kw):
        start = len(enc.calls) if enc else 0
        result = original(db,c,enc,*args,**kw)
        sizes = [len(batch) for batch in enc.calls[start:]] if enc else []
        assert not result["trace"].get("passage_embed_calls")
        if c["category"] != "inventory":
            assert sizes in ([], [1]), sizes
        if result["mode"] in ("RECALL_SILENT","COMPLY_SILENT"):
            assert not sizes
        result["batch_sizes"] = sizes
        return result

    frozen.ask = measured
    import persona_memory
    assert Path(persona_memory.__file__).is_relative_to(root)
    mask, mode = sys.argv[1:]
    if mask != "base":
        from persona_memory.ledger import evidence_unit
        policy = evidence_unit.RetrievalPolicy(*(bit == "1" for bit in mask))
        evidence_unit.DEFAULT_POLICY = policy
    os.environ["W2"] = "candidate"
    results, times = {}, {}
    for case in json.loads(sys.stdin.buffer.read()):
        with TemporaryDirectory(dir=root) as tmp:
            results[case["id"]] = run(case, Path(tmp)/"source.sqlite", mode, times)
    sys.stdout.buffer.write(json.dumps([results, times], allow_nan=False).encode())
