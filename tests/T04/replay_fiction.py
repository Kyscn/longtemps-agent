"""Reproduce T04 handoff data. The optional model probe sends only fictional public text."""

import argparse
import json
from pathlib import Path
import sys


PROTOTYPE = Path(__file__).resolve().parents[2]
if __name__ == "__main__":
    sys.path.insert(0, str(PROTOTYPE))

from persona_memory.retrieval.api import build_query, prefetchable, select, serialize_public_item
from test_selection_ranking import AT, FIXTURE, OPTIONS, restaurant_replay
from test_vector_selection import vector_replay


def model_pair(run):
    from evaluation.service_model import ConfiguredModel

    model = ConfiguredModel.from_environment()
    instruction = "只依据以下虚构材料回答问题。用一句中文回答，无法确定时只回答“材料不足”。"
    pair = {}
    for group, items in (("without_material", []), ("with_material", run["selection"]["public_items"])):
        user = run["user_text"] + "\n已有材料\n" + "".join(map(serialize_public_item, items))
        messages = [{"role": "system", "content": instruction}, {"role": "user", "content": user}]
        response = model.generate(messages, purpose="fictional_retrieval_check", max_tokens=512)
        usage = response.get("usage") or {}
        prompt = usage.get("prompt_tokens")
        if response.get("provider") == "deepseek-account" and isinstance(usage.get("total_tokens"), int):
            prompt = usage["total_tokens"] - usage["completion_tokens"]
        pair[group] = {"request": messages, "provider": response.get("provider"), "model": response.get("model"),
                       "text": response["text"], "usage": usage, "input_including_cache": prompt,
                       "first_token_ms": response.get("first_token_ms"), "elapsed_ms": response.get("elapsed_ms")}
    before, after = (pair[k]["input_including_cache"] for k in ("without_material", "with_material"))
    pair["observed_input_delta"] = after - before if before is not None and after is not None else None
    return pair


def topic_probe():
    from evaluation.service_model import ConfiguredModel
    from persona_memory.persona.api import render_profile
    from persona_memory.policy.api import score

    topic = "算法与数据结构"
    rule = {**FIXTURE["memory"], "memory_id": "fiction-algorithm", "kind": "agreement",
            "agreement_mode": "standing", "topics": [topic], "applicable_topics": [topic],
            "entities": [], "attributes": [], "body": "以后讲算法时先举例，直到我改口。",
            "rule_action": "讲算法时先举例。", "source": {"ref": "fiction/algorithm"}}
    table = json.loads((PROTOTYPE / "persona_memory/retrieval/topics.json").read_text("utf-8"))
    published = render_profile({"role_id": rule["role_id"], "profiles": {}, "topic_table": table,
                                "memories": {rule["memory_id"]: rule}}, AT)
    allowed = published["rule_topics"]
    model = ConfiguredModel.from_environment()
    examples = []
    for question in ("红黑树怎么旋转？", "今天晚饭要点哪道菜？"):
        messages = [
            {"role": "system", "content": "为虚构对话选择本轮需要读取的约定话题。"
             '只返回 JSON 对象 {"topics": [...]}。从公开目录选直接相关的话题，无关时返回空数组。'},
            {"role": "user", "content": json.dumps({"公开目录": allowed, "本轮问题": question}, ensure_ascii=False)},
        ]
        response = model.generate(messages, purpose="fictional_topic_slots", max_tokens=512)
        text = response["text"].strip()
        if text.startswith("```") and text.endswith("```"):
            text = text.split("\n", 1)[-1].rsplit("```", 1)[0]
        slots = json.loads(text)
        if not isinstance(slots, dict) or not isinstance(slots.get("topics"), list):
            raise ValueError("the model did not provide a topics array")
        if not all(isinstance(key, str) and key in allowed for key in slots["topics"]):
            raise ValueError("the model returned an unpublished topic")
        spec = build_query(question, {"topics": slots["topics"], "at": AT}, [])
        result = select(spec, [], [{"memory": rule, "score": score(rule, FIXTURE["policy"], AT)}],
                        [], {}, OPTIONS)
        examples.append({"request": messages, "model": response.get("model"), "provider": response.get("provider"),
                         "raw_reply": response["text"], "usage": response.get("usage"), "spec": spec,
                         "prefetch_eligible": prefetchable(spec), "public_items": result["public_items"],
                         "grade_trace": result["trace"]["candidates"]})
    return {"published_rule_topics": allowed, "examples": examples}


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--model", action="store_true", help="send the two fictional venue requests to the configured model")
    mode.add_argument("--topics", action="store_true", help="check model topic selection on two fictional questions")
    parser.add_argument("--save", action="store_true", help="save JSON to the T04 handoff directory")
    args = parser.parse_args()
    if args.topics:
        data = topic_probe()
        filename = "虚构话题选取实录.json"
    else:
        meal = restaurant_replay()
        data = {"restaurant": meal, "vector": vector_replay()}
        filename = "离线检索实录.json"
        if args.model:
            data["model_pair"] = model_pair(meal)
            filename = "虚构模型配对与检索实录.json"
    payload = json.dumps(data, ensure_ascii=False, indent=2, allow_nan=False)
    if args.save:
        output = PROTOTYPE / "交接" / "T04" / filename
        output.write_text(payload + "\n", encoding="utf-8")
        print(output)
    else:
        print(payload)
