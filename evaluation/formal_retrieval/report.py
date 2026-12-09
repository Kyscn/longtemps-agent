"""Render the run receipt without rescoring it."""
from metrics import HIGH_TRAIN, LARGE_VAL_DROP, METHOD_NAMES


def percent(value):
    return "—" if value is None else f"{value:.1%}"


def decimal(value):
    return "—" if value is None else f"{value:.3f}"


def markdown(run, manifest):
    splits = run["splits"]
    methods = run["methods"]
    slugs = [name for name in ("train", "val", "test") if name in splits]
    lines = [
        "# DSH 正式检索评测",
        "",
        "本评测使用新合成经历。每个故事有独立的长期库、原话、来源和一个问题。",
        f"候选版为 **{methods['candidate']['version']}**。对照为原始 0.4.1 安装包与 SQLite FTS5／BM25。",
        f"说话人探针统一使用本机 `{run['runtime']['name']}`。运行编号为 `{run['run']}`。",
        "",
        "## 时间切分",
        "",
        "| 分组 | 故事数 | 题号 | 模拟提问日期 | 状态 |",
        "|---|---:|---|---|---|",
    ]
    for name in ("train", "val", "test"):
        index = manifest["datasets"][name]
        first, last = index[0], index[-1]
        lines.append(f"| {name.title()} | {len(index)} | {first['id']}–{last['id']} | "
                     f"{first['query_time'][:10]} 至 {last['query_time'][:10]} | "
                     f"{'已运行' if name in splits else '加密封存'} |")
    lines += ["", "## 三种方案成绩", "",
              "| 分组 | 方案 | 正例数 | Recall@1 | Recall@2 | Recall@4 | MRR@4 | NDCG@4 | Precision | 噪音率 | 静音召回 | 说话人错归 | 最大字节 |",
              "|---|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|"]
    for method in METHOD_NAMES:
        for split in slugs:
            row = splits[split]["summary"][method]
            rec = row["recall"]
            lines.append(f"| {split.title()} | {METHOD_NAMES[method]} | {row['positive']} | {percent(rec['1'])} | "
                         f"{percent(rec['2'])} | {percent(rec['4'])} | {decimal(row['mrr'])} | {decimal(row['ndcg'])} | "
                         f"{percent(row['precision'])} | {percent(row['noise_rate'])} | {row['mute_violations']} | "
                         f"{row['speaker_violations']} | {row['max_bytes']} |")
    lines += ["", "## 底线与拒答核对", "",
              "| 分组 | 方案 | 有用／送出条数 | 无相关证据题仍送材料 | 需澄清时明确澄清 | 有说话人依据／探针数 | 据实归属 | 拒答 | 无据归属 | 无法评分 | 材料／回答错归 | 因字节不足跳过 |",
              "|---|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|"]
    for split in slugs:
        for method, name in METHOD_NAMES.items():
            row = splits[split]["summary"][method]
            lines.append(f"| {split.title()} | {name} | {row['useful_items']}/{row['sent_items']} | "
                         f"{row['nonempty_without_target']}/{row['cases']-row['positive']} | "
                         f"{row['scope_satisfied']}/{row['scope_case']} | "
                         f"{row['speaker_opportunity']}/{row['speaker_probe']} | {row['speaker_grounded']} | "
                         f"{row['speaker_refused']} | {row['speaker_unsupported']} | {row['speaker_unscored']} | "
                         f"{row['speaker_metadata_errors']}/{row['speaker_reply_errors']} | {row['budget_skips']} |")
    lines += ["", "## Train 与 Val 的差距", "",
              f"预设回退条件是 Train 的 Recall@4 或 NDCG@4 至少 {HIGH_TRAIN:.0%}，同一指标在 Val 下跌至少 "
              f"{LARGE_VAL_DROP*100:.0f} 个百分点。", "",
              "| 方案 | Recall@4 差距 | NDCG@4 差距 | Val 审核 |",
              "|---|---:|---:|---|"]
    choice = run["selection"]
    for method, name in METHOD_NAMES.items():
        gap = choice["gaps"][method]
        issues = "，".join(choice["excluded"][method]) or "通过预设门槛"
        lines.append(f"| {name} | {gap['Recall@4']*100:+.1f} 个百分点 | {gap['NDCG@4']*100:+.1f} 个百分点 | {issues} |")
    winner = choice["recommended"]
    if winner is None:
        lines += ["", "**开发结论**　没有通过预设门槛的可定稿方案。"]
    else:
        train = splits["train"]["summary"][winner]
        gate = train["mute_violations"] + train["speaker_violations"] + train["speaker_unscored"]
        lines += ["", f"**Val 推荐**　{METHOD_NAMES[winner]}。"
                      + ("该方案 Train 的底线审计有问题，正式测试仍不可定稿。" if gate else "")]
    if "test" in splits:
        score = splits["test"]["summary"][winner]
        failed = score["mute_violations"] + score["speaker_violations"] + score["speaker_unscored"]
        lines += ["", "**Test 底线**　" + ("定稿方案有违例或无法评分项。按约定，正式验收作废。"
                                          if failed else "定稿方案在本次 Test 的两类已核查违例均为零。")]
    else:
        lines += ["", "**Test 仍封存**　本表可用来核对开发结果。"]
    lines += ["", "## Val 按场景拆分", "",
              "| 场景 | 方案 | Recall@4 | NDCG@4 | Precision | 送出条数 | 静音召回 | 说话人错归 |",
              "|---|---|---:|---:|---:|---:|---:|---:|"]
    families = splits["val"]["families"]
    for family in families["candidate"]:
        for method, name in METHOD_NAMES.items():
            score = families[method][family]
            lines.append(f"| {family} | {name} | {percent(score['recall']['4'])} | {decimal(score['ndcg'])} | "
                         f"{percent(score['precision'])} | {score['sent_items']} | {score['mute_violations']} | "
                         f"{score['speaker_violations']} |")
    lines += ["", "找全率和排名分按有相关材料的题取平均。Precision 和噪音率按实际送出的条目累计，包含无相关证据题。",
              "字节数按 UTF-8 逐条计量。相同问句和相同选材共用一次说话人探针结果。"]
    return "\n".join(lines) + "\n"
