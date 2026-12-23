"""Show a note and its original source after a service restart. No model required."""
import sys
import tempfile
from pathlib import Path

if sys.version_info < (3, 12):
    raise SystemExit("Please use Python 3.12 or newer.")
sys.dont_write_bytecode = True
sys.path.insert(0, str(Path(__file__).resolve().parent / "runtime"))
from rt.service import RuntimeService

SENTENCE = "下次出门，提醒我带上蓝色笔记本。"


def checked(result):
    if not result.get("ok"):
        raise RuntimeError(result.get("error"))
    return result


def main():
    with tempfile.TemporaryDirectory(prefix="longtemps-demo-") as store:
        with RuntimeService(store) as runtime:
            session = checked(runtime.load_role("neutral_ref", "demo", write_mode="sync"))
            turn = checked(runtime.chat_turn(session["session_id"], SENTENCE))
            if turn["write"]["state"] != "COMMITTED":
                raise RuntimeError("Note was not committed.")
            print("1  写入原句  ", SENTENCE)

        with RuntimeService(store) as runtime:
            session = checked(runtime.load_role("neutral_ref", "demo", open_mode="open_existing"))
            sid = session["session_id"]
            view = checked(runtime.inspect_view(sid, ["active_cues"]))
            note, = view["sections"]["active_cues"]
            print("2  重开服务后读到便签  ", note["text"])
            trace = checked(runtime.trace_source(sid, note["ref"]))
            source = trace["claims"][0]["sources"][0]
            if source["type"] != "raw" or source["excerpt"] != SENTENCE:
                raise RuntimeError("Source verification failed.")
            print("3  追溯到的原话  ", source["excerpt"])
    print("PASS  模拟读写已结束，临时库已清理。")


if __name__ == "__main__":
    main()
