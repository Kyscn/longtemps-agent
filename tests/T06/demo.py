"""从空业务目录演示六区、进程中断、恢复及旧任务回执。"""

import argparse
import json
from pathlib import Path
import sys
import tempfile

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from persona_memory.workspaces.api import publish, read_initial
from t06_cases import (
    ARCHIVED, CANDIDATE, CURRENT_PROFILE, INITIAL, REGULAR, ROLE, bodies, crash,
    memory_case, migration_case, profile_case, supporting_records, task,
)


def demo(root):
    root.mkdir(parents=True, exist_ok=True)
    if any(root.iterdir()):
        raise ValueError(f"请传入新的业务目录，现有目录包含文件：{root}")
    role = root / "角色资料" / ROLE
    notes = []

    def send(pair, expect="written"):
        receipt = publish(*pair, root)
        if receipt["result"] != expect:
            raise RuntimeError(f"期望 {expect}，实际回执：{receipt}")
        notes.append({"action": "publish", "receipt": receipt})
        return receipt

    first = "这位虚构角色留意日常饮食。"
    send(task("initial_profile", "initial", 1, INITIAL, {"text": first}))
    send(profile_case(1))
    for pair in supporting_records():
        send(pair)
    send(memory_case(1))
    first_text = (role / REGULAR).read_text(encoding="utf-8")
    send(memory_case(2))
    stop = crash(root, memory_case(3), "after_replace")
    if stop.returncode != 73:
        raise RuntimeError(stop.stderr.decode(errors="replace") or f"意外退出：{stop.returncode}")
    at_stop = bodies(role)
    if set(at_stop) != {CANDIDATE, ARCHIVED}:
        raise RuntimeError(f"未观测到两处正文并存：{at_stop}")
    notes.append({"action": "process_exit_after_replace", "exit_code": stop.returncode,
                  "current_files_before_retry": at_stop})
    send(memory_case(3))
    send(migration_case(False))
    if bodies(role) != [ARCHIVED]:
        raise RuntimeError("重放后应只剩一份存封正文")
    archived_text = (role / ARCHIVED).read_text(encoding="utf-8")
    notes.append({"action": "after_retry", "current_files": bodies(role)})
    send(memory_case(4))
    send(migration_case(True))
    send(memory_case(2), "obsolete")
    if bodies(role) != [REGULAR]:
        raise RuntimeError("确认后应只剩一份常规正文")

    # 生成文件的外部改件和手写源文件分别演示，两者都能取回原始字节。
    (role / CURRENT_PROFILE).write_text("我手改了虚构的生成短句。", encoding="utf-8")
    send(profile_case(2), "conflict")
    initial = role / INITIAL
    initial.write_bytes("手稿更新：喜欢口味清淡。\r\n".encode("utf-8"))
    send(task("initial_profile", "initial", 2, INITIAL, {"text": first}, old=INITIAL), "conflict")
    if "手稿更新" not in read_initial(root, ROLE)["text"]:
        raise RuntimeError("用户手稿内容缺失")
    notes.append({"action": "complete", "current_files": bodies(role),
                  "initial_source_hash": read_initial(root, ROLE)["source_hash"]})
    report = {
        "source": "共享虚构样例与人工构造的已提交快照；真实本地文件系统",
        "role_directory": f"角色资料/{ROLE}",
        "initial_memory_file": first_text, "archived_memory_file": archived_text,
        "sequence": notes,
        "business_files": sorted(p.relative_to(role).as_posix() for p in role.rglob("*")
                                 if p.is_file()),
    }
    path = root / "发布演示证据.json"
    path.write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    return path


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root", type=Path, help="新的空业务目录；缺省时新建临时目录并保留")
    args = parser.parse_args()
    root = args.root or Path(tempfile.mkdtemp(prefix="T06-demo-"))
    print(demo(root).resolve())
