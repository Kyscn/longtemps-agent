"""Optional configured-model replay, restricted to the two checked-in fictional cases."""
import json
from pathlib import Path
import sys


ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))

from evaluation.service_model import ConfiguredModel
from persona_memory.persona.api import plan_action, profile_job, publish_profile, render_profile


def read_json(path):
    return json.loads(path.read_text(encoding="utf-8"))


def parse_reply(text):
    text = text.strip()
    if text.startswith("```") and text.endswith("```"):
        text = text.split("\n", 1)[1][:-3]
    return json.loads(text)


def run():
    directory = ROOT / "交接" / "T05"
    fixture = read_json(directory / "动态印象配对.json")
    table = read_json(ROOT / "persona_memory" / "retrieval" / "topics.json")
    model = ConfiguredModel.from_environment()
    report = {"model": model.name, "route": "DSH" if model.dsh else "configured",
              "output_token_limit": {"main":4096, "profile":640},
              "sampling": "provider defaults", "calls": []}
    report_path = directory / "模型实测.json"
    pilot_path = directory / "模型实测_640上限.json"
    pilot = read_json(pilot_path)["calls"] if pilot_path.exists() else []

    def generate(case_id, kind, messages, **labels):
        record = {"case": case_id, "task": kind, **labels, "messages": messages}
        report["calls"].append(record)
        # Reuse the two completed worker outputs from the identical registered
        # fictional jobs. Foreground arms always use independent fresh calls.
        result = next((r for r in pilot if kind == "profile" and r["case"] == case_id
                       and r["task"] == kind and r["model"] == model.name
                       and r["messages"] == messages and r["finish"]["kind"] == "stop"), None)
        if result is None:
            result = model.generate(messages, purpose="t05-fiction", max_tokens=report["output_token_limit"][kind])
        else:
            record["source_report"] = pilot_path.name
        for field in ("model", "text", "usage", "elapsed_ms", "first_token_ms", "finish"):
            if field in result:
                record[field] = result[field]
        return record

    def save():
        report_path.write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")

    for case in fixture["cases"]:
        case_id = case["case_id"]
        fixed = fixture["fixed"]
        rows = [{"role_id":fixed["role_id"], "ref":e["ref"], "text":e["user"], "at":e["at"],
                 "origin":"main", "speaker":"user", "session_id":"pair-learn", "turn_id":e["ref"]}
                for e in case["public_history"]]
        view = {"role_id":fixed["role_id"], "epoch":0, "at":fixed["at"], "topic_table":table,
                "evidence":{r["ref"]:r for r in rows}, "memories":{},
                "profiles":{"current":{"revision":1,"initial_ref":"fictional-manuscript",
                                       "initial_text":fixed["initial_text"],"entries":[]}}}
        job = profile_job(rows, view, "habit")
        worker = generate(case_id, "profile", job["messages"])
        try:
            output = parse_reply(worker["text"])
            cs = publish_profile({**output, "job_id":job["job_id"], "expected_epoch":0,
                                  "profile_kind":"habit"}, rows, view)
            worker["verified"] = "published" if cs["changes"] else "no_change"
            for ch in cs["changes"]:
                view.setdefault(ch["collection"], {})[ch["key"]] = ch["value"]
            view["epoch"] += int(bool(cs["changes"]))
        except (KeyError, ValueError, TypeError) as exc:
            worker["verified"] = "rejected"
            worker["validation_error"] = str(exc)
        save()
        for phase, arms in case["generated_inputs"].items():
            as_of = case["withdrawal"]["at"] if phase == "after_withdrawal" else fixed["at"]
            if phase == "after_withdrawal" and view["profiles"]["current"]["entries"]:
                entry = view["profiles"]["current"]["entries"][0]
                turn = case["withdrawal"]
                event = dict(rows[0], ref=turn["ref"], session_id="pair-change", turn_id=turn["ref"],
                             text="请撤回“" + entry["text"].rstrip("。") + "”这个习惯。", at=turn["at"])
                view["ctx"] = event
                view["evidence"][event["ref"]] = event
                update = plan_action({"op_id":"live-withdrawal", "action":"revoke", "target_id":entry["entry_id"],
                                      "user_event_ref":event["ref"]}, view, turn["at"])
                if update["state"] != "ready":
                    raise ValueError("Generated habit withdrawal did not resolve")
                for ch in update["changeset"]["changes"]:
                    view[ch["collection"]][ch["key"]] = ch["value"]
                view["epoch"] += 1
            for arm, data in arms.items():
                head = view["profiles"]["current"]
                if arm == "baseline":
                    head = {**head,"entries":[e for e in head["entries"] if e.get("scope") != "habit"]}
                rendered = render_profile({**view, "profiles":{**view["profiles"], "current":head}}, as_of)
                messages = [{"role":"system","content":rendered["text"]},
                            {"role":"user","content":data["user_text"]}]
                if data["public_items"] or data["recent_public"] or data["rule_topics"]:
                    raise ValueError("This replay expects an otherwise empty, new fictional session")
                generate(case_id, "main", messages, phase=phase, arm=arm)
                save()
    return report


if __name__ == "__main__":
    finished = run()
    print(f"{finished['model']} completed {len(finished['calls'])} fictional requests")
