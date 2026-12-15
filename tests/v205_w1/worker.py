"""Launched with -I -S inside a clean git archive."""
import json
from pathlib import Path
import sys
from tempfile import TemporaryDirectory


def main():
    version, mode = sys.argv[1:]
    root = Path.cwd().resolve()
    sys.path[:0] = [str(root), str(Path(__file__).resolve().parent),str(Path(__file__).resolve().parents[1]/"v205_bench")]

    def offline(event, args):
        if event == "socket.connect" and not (mode=="ollama" and args[1]==("127.0.0.1",11434)):
            raise PermissionError("offline")

    sys.addaudithook(offline)
    from adapter import run
    import persona_memory
    assert Path(persona_memory.__file__).resolve().is_relative_to(root)
    out, times = {}, {}
    for case in json.loads(sys.stdin.buffer.read()):
        with TemporaryDirectory(dir=root) as tmp:
            out[case["id"]] = run(case,Path(tmp)/"source.sqlite",mode,times)
    sys.stdout.buffer.write(json.dumps([out,times],ensure_ascii=False,allow_nan=False).encode())


if __name__ == "__main__":
    main()
