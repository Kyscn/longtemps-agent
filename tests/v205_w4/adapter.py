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
        if mask != "base":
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
        from persona_memory.ledger import inventory_core

        class Control(inventory_core.InventoryPolicy):
            def issue(self,certificate,bounds):
                # Closed-world control only in this isolated interpreter. Do not
                # mutate a verdict, trace or delivered text after the run.
                if not self.certified and bounds==(0,0) and all(vars(certificate).values()):
                    return "ExactCount"
                return super().issue(certificate,bounds)

        if mask!="11111":
            inventory_core.DEFAULT_POLICY = Control(*(bit=="1" for bit in mask),
                page_size=inventory_core.DEFAULT_POLICY.page_size if mask[0]=="1" else 192)
    os.environ["W2"] = "candidate"
    results, times = {}, {}
    for case in json.loads(sys.stdin.buffer.read()):
        with TemporaryDirectory(dir=root) as tmp:
            entry = results[case["id"]] = run(case, Path(tmp)/"source.sqlite", mode, times)
            if case["category"]=="inventory" and mask!="base":
                inv=entry["trace"]["inventory"]
                assert entry["proof_ids"]==inv["delivered_proof_ids"]
                assert entry["trace"].get("query_texts",0)<=1
                assert all(x["line"] in entry["text"] for x in inv["delivered"])
    sys.stdout.buffer.write(json.dumps([results, times], allow_nan=False).encode())
