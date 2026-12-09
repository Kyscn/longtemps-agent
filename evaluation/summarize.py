"""Build the handoff tables and minimal failures from captured, fictional observations."""
from collections import Counter
from pathlib import Path
import json
import random

from .replay import save

OUT = Path(__file__).resolve().parents[1] / "交接/T09"


def get(file):
    return json.loads((OUT / file).read_text(encoding="utf-8"))


def ratio(counter):
    return f'{counter["hits"]}/{counter["n"]}'


def blind(prefix, key, baseline):
    file = OUT / f"review-{prefix}.json"
    if not file.is_file():
        return "等待独立评审。"
    votes = Counter()
    for item in get(file.name)["items"]:
        choice = item["preferred"]
        if choice in ("A", "B"):
            arm = key[item["id"]][choice]
            votes[arm if isinstance(arm, str) else arm["period"]] += 1
        else:
            votes[choice] += 1
    names = ("off", "on") if baseline == "off" else ("week", "month")
    deltas = [-1] * votes[names[0]] + [1] * votes[names[1]] + [0] * (votes["tie"] + votes["neither"])
    rng = random.Random(17)
    draws = sorted(sum(rng.choices(deltas, k=len(deltas))) / len(deltas) for _ in range(500))
    return (f"{names[0]} 优先 {votes[names[0]]}，{names[1]} 优先 {votes[names[1]]}，平手 {votes['tie']}，"
            f"双方均未达标 {votes['neither']}。后者净优胜率为 {sum(deltas)/len(deltas):+.1%}，"
            f"题级 bootstrap 95% 区间 {draws[12]:+.1%} ～ {draws[487]:+.1%}。")


def minimal_failures(doc):
    for row in doc["rows"]:
        if row["answer_used"] is not False:
            continue
        yield {"id": row["qid"], "day": row["day"], "arm": row["arm"],
               "input": row["question"], "sent_material": row["materials"],
               "expected": {"evidence_ids": row["expected_ids"], "missing_terms": row.get("missing")},
               "actual": row["reply"]["text"], "error_stage": row["error_stage"],
               "scope": "T09 配对实验；正常链路责任按 gates.json 另行归属",
               "reproduce": f'python -m evaluation.replay --suite {doc["suite"]} --seed 17 --backend paired-model --cached-only --only retrieval --qid {row["qid"]} --output 交接/T09/repro.json'}


def main():
    smoke, held = get("model-smoke.json"), get("model-holdout.json")
    lines = ["# T09 独立配对评测", "",
             f"底模为 {smoke['model']}。材料全部虚构，冻结语料由模型草拟，人工复核待办。随机种子 17。"
             "同一问题在五个虚拟日期独立重建快照，每个时点执行一批容量计划。真实 Service 回放则从同一个数据库连续推进时间。",
             "", "## 0a 的 39 道冒烟题", "",
             "每个条件有 195 个题日，含 160 个有目标证据的题日。候选、前四、入模列用此分母。"
             "答对列要求答案满足冻结的词项条件，有目标时还须实送证据。人工语义评分未计入此列。",
             "", "| 条件 | 候选 | 前四 | 入模 | 有依据答对 | 逐题输入 token 合计 | 本地检索 P95 毫秒 |",
             "| --- | ---: | ---: | ---: | ---: | ---: | ---: |"]
    for arm in ("A","B","C","D","C+floor","C+unprotected","C+proactive_p2"):
        a = smoke["by_arm"][arm]
        values = " | ".join(ratio(a[k]) for k in ("candidate_hit","top4_hit","sent_hit","answer_used"))
        lines.append(f"| {arm} | {values} | {a['logical_token_cost_including_reuse']['prompt_tokens']:,} | {a['local_retrieval_ms_p95']:.3f} |")
    lines.extend(["", "A 为相关档排序。B 在同一候选、同档内按权重排序。C 增加真实 T01 迁移计划与主动范围，"
                  "排序取 T04 的证据相关档，候选池与上下文组装由评测器控制。D 注入当前获准且有效的整库，"
                  "其输入 token 单列。单变量对照分别启用封顶最低分、关闭近期保护、开放一个有线索的 P2 席位。"
                  "输入 token 按逐题材料对应的服务方响应计，包含相同输入的复用。", "",
                  "四道同档排序题各有六个同属性候选，明确首选固定排在第六个输入位置。A/B 的得失体现了此构造。"
                  "各类别、每个日期、逐题送入文本、原始答复、模型首字延迟和配对变化清单均在 model-smoke.json。", "",
                  "### 按提问时的年龄分开比较", "",
                  "| 比较 | 分组 | 独立题 | 配对题日 | 新增／丢失 | 正确率差的题级 bootstrap 95% 区间 |",
                  "| --- | --- | ---: | ---: | ---: | --- |"])
    def pair_table(doc, metrics):
        for comparison, groups in doc["paired_grounded"].items():
            for group in metrics:
                r = groups[group]
                ci = r["cluster_bootstrap_95"]
                interval = "无该组样本" if ci is None else f"{ci[0]:+.1%} ～ {ci[1]:+.1%}"
                lines.append(f"| {comparison} | {group} | {r['unique_questions']} | {r['pairs']} | "
                             f"{len(r['gains'])}／{len(r['losses'])} | {interval} |")
    pair_table(smoke, ("recent", "cross_season"))
    e = smoke["extraction"]
    lines.extend(["", "### 抽取与成长", "",
         f"36 条原话分别独立抽取三次，共 108 个真实请求。各次的类型与原子对应关系三次一致 {e['type_stable_3_of_3']}/36。"
         f"逐次完整匹配 {e['exact_runs']}/108，类型及内容匹配 {e['type_correct']}/{e['gold_atoms']} 个参考原子。"
         f"漏抽 {e['missed']} 个，多抽 {e['excess_atoms']} 个，正例中输出数超过预期 {e['over_split']} 次。"
         f"{e['invalid_output']} 个回复无法解析；在已匹配原子中，将预测类型和参考类型分别送入相同的容量夹具，"
         f"{e['wrong_migration']}/{e['migration_comparable']} 次改变了被迁条目。",
         "", "6 组成长消融固定先前相处史、全新会话、公开材料及顺序，只开关当前印象。"
             "360 token 匿名判读结果为 " + blind("growth", smoke["growth_key"], "off"),
         "", "## 0b 的 100 道独立留出题", "",
         "四个实验各 25 题。前三项在第 0、45、90、180、365 天各执行一次。周／月成长比较第 7 天与第 90 天的两段回答，"
         "第 7 天不提供以后的反馈。问句、评分、阈值见数据清单。", "",
         "| 比较 | 分组 | 独立题 | 配对题日 | 新增／丢失 | 正确率差的题级 bootstrap 95% 区间 |",
         "| --- | --- | ---: | ---: | ---: | --- |"])
    pair_table(held, ("all", "recent", "cross_season"))
    lines.extend(["", "向量对照使用 T04 自带的字符 n 元组稀疏向量和余弦相似度，基础候选使用题目公开的查询槽位。"
                  "这 25 道改写题的实体与话题槽位为空，槽位基线和字符向量补召回均未命中目标。"
                  "token 容量采用 han-word-v1、body-v1 与 520/400 水位，条数容量为 12/9。"
                  "实体暂缓组特意设置了可替代迁出的重复来源。表内区间仅反映这些合成问题的题间差异。",
                  "", "周／月 360 token 匿名评审结果为 " + blind("holdout", held["blind_key"], "week")])
    if (OUT/"vector-sqlite.json").is_file():
        v = get("vector-sqlite.json")
        lines.extend(["", f"对同一批向量题再使用真实 Service 登记、SQLite 属性与全文索引、生产 T04 选材。"
                      f"关闭／启用字符向量时，实际送入目标分别为 {v['hits']['off']}/{v['pairs']}、"
                      f"{v['hits']['on']}/{v['pairs']}。属性索引已能找到目标。该补测核对至选材，未另行发起前台调用。"
                      "预训练语义嵌入还没有本轮证据。详见 vector-sqlite.json。"])
    if held.get("interest_swap_equal_control"):
        tested = held["interest_swap_equal_control"]
        lines.append(f"\n两角色交换兴趣或采用相同兴趣，保持其余输入一致；两种公式共 {len(tested)} 次迁出判断，"
                     f"与共享容量例独立预期相符 {sum(x['pass'] for x in tested)} 次。")
    for fname, vote, label in (("long-growth.json","long-growth","off"),("long-holdout.json","long-holdout","week")):
        if (OUT/fname).is_file():
            d = get(fname)
            key = d.get("growth_key") or d["blind_key"]
            usage = next(iter(d["usage"].values()))
            lines.append(f"\n2,048 token 成长补测（{label} 对照）得到 {usage['unique_calls']} 个不同请求，"
                         f"其中 {usage['truncated_calls']} 个达到上限。" + blind(vote,key,label))
    lines.extend(["", "## 模型实测用量", "", "| 实验 | 用途 | 独立请求 | 输入 | 输出（含推理） | 截断 | 首字 P95 毫秒 |",
                  "| --- | --- | ---: | ---: | ---: | ---: | ---: |"])
    for f in ("model-smoke","model-holdout","long-growth","long-holdout"):
        if not (OUT/(f+".json")).is_file():
            continue
        for purpose, u in get(f+".json")["usage"].items():
            lines.append(f"| {f} | {purpose} | {u['unique_calls']} | {u['usage']['prompt_tokens']:,} | "
                         f"{u['usage']['completion_tokens']:,} | {u['truncated_calls']} | {u['first_token_ms_p95']:.0f} |")
    lines.extend(["", "同一题的同一公开输入复用真实答复以保持成对可比，三次抽取各自独立发起。"
                  "表中用量来自所保留的供应方响应，早期诊断及中断重试未计入。所有时间推进使用虚拟时钟，"
                  "模型请求和服务事务均在本轮实际执行。匿名评审由独立模型完成，人工签核仍待进行。",
                  "", "逐题失败最小输入、预期、实际和复跑命令在 failures.json。正常服务及宿主的逐项责任和重现见 gates.json。"])
    (OUT/"评测报告.md").write_text("\n".join(lines)+"\n", encoding="utf-8")
    save(OUT/"failures.json", list(minimal_failures(smoke)) + list(minimal_failures(held)))


if __name__ == "__main__":
    main()
