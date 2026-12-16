#!/usr/bin/env python3
"""Draw a review sample and score agreement (method.md §3.3 人工抽检).

Two modes:

  sample (default): stratified random sample of labelled episodes, must-include
  low-confidence rows, emits a review sheet (.md) plus a .json to fill in.
  score: read a filled review .json and report agreement — exact, off-by-one
  (差一档), mismatch — per field and per row.

The sample is seeded, so a re-run reproduces the same rows.

Usage:
  python scripts/sample_review.py labels.json --episodes episodes.json \
      --inventory inventory.json --out-sheet review.md --out-json review.json
  # fill `reviewer_*` fields in review.json, then:
  python scripts/sample_review.py --score review.json
"""
from __future__ import annotations

import argparse
import json
import random
import sys
from collections import Counter, defaultdict
from pathlib import Path

# 字段 → (类型, 取值顺序)。ordinal 的用于「差一档」判定。
FIELDS = {
    "human_kind": ("exact", None),
    "corr_type": ("exact", None),
    "self_check": ("ordinal", ["none", "ran", "ran_and_missed"]),
    "positive": ("exact", None),
    "beyond": ("exact", None),
    "effective": ("exact", None),
    "category": ("exact", None),
    "score": ("ordinal", [0, 1, 2]),
    "confidence": ("exact", None),
    "changed_plan": ("exact", None),
    "outcome": ("exact", None),
    "detail_level": ("ordinal", ["outcome", "local", "item"]),
    "evidence": ("ordinal", ["none", "criterion", "artifact", "artifact+criterion"]),
    "loop_mode": ("exact", None),
}

# 每种 human_kind 抽检时最该问的问题
QUESTIONS = {
    "constrain": "这条是 constrain（约束/收窄）还是 new（新任务）？如果是 constrain，Agent 之前有没有「验证过」这个范围（self_check）？",
    "correct": "人指出的是 Agent 的错，还是人补了一条 Agent 无从知道的外部信息（beyond 该是 B 还是 C）？self_check 看上一轮工具有没有跑过验证。",
    "new": "这条算开新任务（new，不进纠正库）吗？有没有其实是在纠正上一轮的输出？",
    "question": "这条是追问（question）还是隐含纠正？有没有改变目标/口径（changed_plan）？",
    "accept": "这条是接受（accept）吗？接受时有没有给细节（detail_level）？",
    "confirm": "这条是纯推进（confirm，不进分母）吗？",
    "other": "这条为什么不算协作输入？理由站得住吗？",
}


def load_json(path):
    with open(path, encoding="utf-8-sig") as f:
        return json.load(f)


def truthy(value):
    return str(value).strip().lower() in {"1", "true", "yes", "y", "是"}


def norm(value):
    if isinstance(value, str):
        return value.strip().lower() or None
    return value


def stratified_sample(labels, size, seed):
    """按会话分层抽样；小会话至少保底一条。"""
    rng = random.Random(seed)
    groups = defaultdict(list)
    for row in labels:
        groups[row.get("sid") or "all"].append(row)
    total = len(labels)
    picked = []
    for sid, rows in sorted(groups.items()):
        quota = max(1, round(size * len(rows) / total))
        picked.extend(rng.sample(rows, min(quota, len(rows))))
    if len(picked) > size:
        picked = rng.sample(picked, size)
    return picked


def build_sheet(sample, episodes, inventory, out_sheet, out_json):
    ep_index = {(e.get("sid"), e.get("seq")): e for e in episodes}
    titles = {}
    for doc in (inventory or {}).get("detail", []):
        titles[doc.get("session")] = doc.get("title")
    items = []
    for i, row in enumerate(sample, 1):
        ep = ep_index.get((row.get("sid"), row.get("seq")), {})
        items.append({
            "n": i,
            "sid": row.get("sid"),
            "seq": row.get("seq"),
            "session_title": titles.get(row.get("sid")),
            "user": ep.get("user", ""),
            "agent_before_tail": (ep.get("agent_before") or "")[-300:],
            "tools_before": ep.get("tools", [])[:6],
            "gap_hours": ep.get("gap_hours"),
            "labels": {k: row.get(k) for k in FIELDS},
            "questions": [QUESTIONS.get(norm(row.get("human_kind")), "这条标注站得住吗？")],
            "reviewer": {f"reviewer_{k}": None for k in FIELDS},
            "reviewer_verdict": None,
            "reviewer_note": None,
        })

    lines = ["# 人工抽检表", "",
             f"- 样本 {len(items)} 条（分层随机，seed 固定，可复现）",
             "- 每条给出：人说的原文、上一轮 Agent 输出尾部、我标的字段、要重点看的问题",
             "- 判定填在 `review.json` 的 `reviewer_*` 字段里（`reviewer_verdict`: "
             "`agree` / `off_by_one` / `mismatch`），然后跑 `--score`", ""]
    for item in items:
        labels = item["labels"]
        shown = " · ".join(f"{k}={labels[k]}" for k in
                           ("human_kind", "corr_type", "self_check", "positive", "beyond",
                            "effective", "detail_level", "evidence", "category", "score",
                            "confidence", "loop_mode") if labels.get(k) is not None)
        lines.append(f"## {item['n']}. `{str(item['sid'])[:8]}` seq={item['seq']}"
                     + (f" · {item['session_title']}" if item.get("session_title") else ""))
        lines.append("")
        lines.append(f"**人说的**：{item['user'][:400]}")
        if item["agent_before_tail"]:
            lines.append(f"**Agent 之前（尾部）**：{item['agent_before_tail'][-200:]}")
        if item["tools_before"]:
            lines.append(f"**上一轮工具**：{'；'.join(t[:50] for t in item['tools_before'][:4])}")
        if item.get("gap_hours"):
            lines.append(f"**距上一轮**：{item['gap_hours']} 小时")
        lines.append(f"**我标的**：{shown}")
        lines.append(f"**要看的**：{item['questions'][0]}")
        lines.append("**你的判定**：☐ 一致　☐ 差一档　☐ 不一致　→ 你的值：______")
        lines.append("")
    out_sheet.write_text("\n".join(lines), encoding="utf-8")
    out_json.write_text(json.dumps(items, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    return items


def score(items):
    per_field = {f: {"agree": 0, "off": 0, "mismatch": 0, "skip": 0} for f in FIELDS}
    verdicts = Counter()
    disagreements = []
    for item in items:
        row_worst = "agree"
        row_fields = []
        for field, (kind, order) in FIELDS.items():
            mine = norm(item["labels"].get(field))
            theirs = norm(item.get(f"reviewer_{field}"))
            if theirs is None or mine is None:
                per_field[field]["skip"] += 1
                continue
            if kind == "ordinal" and theirs in order and mine in order:
                delta = abs(order.index(theirs) - order.index(mine))
                outcome = "agree" if delta == 0 else ("off" if delta == 1 else "mismatch")
            elif kind == "exact":
                outcome = "agree" if theirs == mine else "mismatch"
            else:
                outcome = "agree" if theirs == mine else "mismatch"
            per_field[field][outcome] += 1
            row_outcome = "off_by_one" if outcome == "off" else outcome
            rank = {"agree": 0, "off_by_one": 1, "mismatch": 2}
            if rank[row_outcome] > rank[row_worst]:
                row_worst = row_outcome
            if outcome != "agree":
                row_fields.append(field)
                disagreements.append({"n": item["n"], "sid": str(item["sid"])[:8],
                                      "seq": item["seq"], "field": field,
                                      "mine": item["labels"].get(field),
                                      "reviewer": item.get(f"reviewer_{field}")})
        # 复核者可以整条否掉（如「这条不该进 B 表」），这种判决不落在单个字段上
        verdict = item.get("reviewer_verdict") or row_worst
        rank_verdict = {"agree": 0, "off_by_one": 1, "mismatch": 2}
        if rank_verdict.get(verdict, 0) > rank_verdict[row_worst] and not row_fields:
            disagreements.append({"n": item["n"], "sid": str(item["sid"])[:8],
                                  "seq": item["seq"], "field": "(整条)",
                                  "mine": "保留", "reviewer": item.get("reviewer_note") or verdict})
        verdicts[verdict] += 1

    total = len(items)
    judged = sum(verdicts.values())
    lines = ["# 抽检一致率", "",
             f"- 样本 {total} 条；逐条判定：" + "、".join(f"{k} {v}" for k, v in verdicts.most_common()),
             f"- **完全一致 {verdicts.get('agree', 0)} 条（{100.0 * verdicts.get('agree', 0) / judged:.1f}%）**"
             f"，差一档 {verdicts.get('off_by_one', 0)} 条，"
             f"不一致 {verdicts.get('mismatch', 0)} 条",
             f"- 分级一致（含差一档）{100.0 * (judged - verdicts.get('mismatch', 0)) / judged:.1f}%", ""]
    lines.append("| 字段 | 一致 | 差一档 | 不一致 | 未评 |")
    lines.append("|---|---|---|---|---|")
    for field, counts in per_field.items():
        done = counts["agree"] + counts["off"] + counts["mismatch"]
        if not done and not counts["skip"]:
            continue
        lines.append(f"| `{field}` | {counts['agree']} | {counts['off']} | "
                     f"{counts['mismatch']} | {counts['skip']} |")
    if disagreements:
        lines += ["", "## 分歧明细", ""]
        for d in disagreements:
            lines.append(f"- #{d['n']} `{d['sid']}` seq={d['seq']} `{d['field']}`："
                         f"我标 `{d['mine']}`，复核 `{d['reviewer']}`")
    summary = {
        "sample_size": total,
        "judged": judged,
        "verdicts": dict(verdicts),
        "exact_agreement": round(100.0 * verdicts.get("agree", 0) / judged, 1) if judged else None,
        "graded_agreement": (round(100.0 * (judged - verdicts.get("mismatch", 0)) / judged, 1)
                             if judged else None),
        "per_field": per_field,
        "disagreements": disagreements,
    }
    return "\n".join(lines), verdicts, summary


def main():
    parser = argparse.ArgumentParser(description=__doc__,
                                     formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("labels", nargs="?", help="标注结果 JSON")
    parser.add_argument("--episodes", type=Path)
    parser.add_argument("--inventory", type=Path)
    parser.add_argument("--size", type=int, default=10, help="抽样条数（默认 10）")
    parser.add_argument("--seed", type=int, default=20261216)
    parser.add_argument("--force", action="append", default=[],
                        help="强制纳入 sid:seq（标注敏感点、低置信等）")
    parser.add_argument("--out-sheet", type=Path)
    parser.add_argument("--out-json", type=Path)
    parser.add_argument("--score", type=Path, help="改算一致率：传入填好的 review.json")
    parser.add_argument("--score-out", type=Path, help="把一致率汇总写成 JSON（给 report.py 用）")
    parser.add_argument("--reviewer", default="人工抽检",
                        help="这次复核是谁做的（写进汇总，别把自检记成人工抽检）")
    args = parser.parse_args()

    if args.score:
        items = load_json(args.score)
        text, verdicts, summary = score(items)
        summary["reviewer"] = args.reviewer
        print(text)
        if args.score_out:
            args.score_out.write_text(json.dumps(summary, ensure_ascii=False, indent=2) + "\n",
                                      encoding="utf-8")
            print(f"\n汇总 -> {args.score_out}", file=sys.stderr)
        return 0

    if not args.labels or not args.episodes:
        print("抽样需要 labels 与 --episodes；算一致率用 --score。", file=sys.stderr)
        return 1
    labels = load_json(args.labels)
    episodes = load_json(args.episodes)
    inventory = load_json(args.inventory) if args.inventory else None
    if isinstance(episodes, dict):
        episodes = episodes.get("episodes", [])

    forced_keys = {tuple(x.split(":", 1)) for x in args.force if ":" in x}
    forced = [row for row in labels if (str(row.get("sid")), str(row.get("seq"))) in forced_keys]
    forced += [row for row in labels if norm(row.get("confidence")) == "low"]
    sample = stratified_sample(labels, max(args.size - len(forced), 1), args.seed)
    seen = {(str(r.get("sid")), str(r.get("seq"))) for r in sample}
    for row in forced:
        key = (str(row.get("sid")), str(row.get("seq")))
        if key not in seen:
            sample.append(row)
            seen.add(key)

    out_json = args.out_json or Path("review.json")
    out_sheet = args.out_sheet or Path("review.md")
    items = build_sheet(sample, episodes, inventory, out_sheet, out_sheet and out_json)
    print(f"抽检 {len(items)} 条 -> {out_sheet} / {out_json}", file=sys.stderr)
    print("填 reviewer_* 字段后跑：python scripts/sample_review.py --score " + str(out_json),
          file=sys.stderr)
    return 0


if __name__ == "__main__":
    sys.exit(main())
