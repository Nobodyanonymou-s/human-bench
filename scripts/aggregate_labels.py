#!/usr/bin/env python3
"""Aggregate A/B/A-style/loop labels into the metrics.json type_label.py wants.

The labelling step (Agent 评) produces rows — one per human input or per
episode. This script turns them into the metrics document `type_label.py`
consumes and computes the raw rates the report template in
`references/method.md` §4 asks for, with the N next to every rate.

Rows are routed by the fields they carry, so one file can hold A, B, A-style
and loop labels at once — typically a copy of episodes.json with fields added:

  {"sid": "...", "seq": 12, "human_kind": "correct", "corr_type": "verification",
   "self_check": "ran_and_missed", "positive": "yes", "beyond": "B",
   "effective": true, "detail_level": "item", "evidence": "artifact",
   "category": "verification", "score": 2, "confidence": "high",
   "loop_mode": "inspector"}

Usage:
  python scripts/aggregate_labels.py labels.jsonl --episodes episodes.json -o metrics.json
  python scripts/aggregate_labels.py labels/ --episodes episodes.json --by-session --cohort median
"""
from __future__ import annotations

import argparse
import csv
import json
import statistics
import sys
from collections import Counter
from pathlib import Path

HERE = Path(__file__).resolve().parent
DEFAULT_CONFIG = HERE.parent / "data" / "type-config.json"

# method.md §2：只有这些 human_kind 进分母；寒暄/确认/纯执行/注入不进
CORRECTABLE = {"new", "correct", "question", "accept", "constrain"}
CORRECTIONS = {"correct", "constrain"}
TRUTHY = {"1", "true", "yes", "y", "是", "有"}
SELF_CHECK_VALUES = ("ran_and_missed", "ran", "none")
CATEGORIES = ("direction", "modeling", "tradeoff", "verification")


def load_config(path):
    with open(path, encoding="utf-8-sig") as f:
        return json.load(f)


def norm_value(value):
    if isinstance(value, str):
        return value.strip()
    return value


def truthy(value):
    if isinstance(value, bool):
        return value
    if value is None:
        return False
    text = str(value).strip().lower()
    return text.split("：")[0].split(":")[0].strip() in TRUTHY


def norm_key(key):
    return str(key).strip().lower().replace("-", "_")


def load_rows(path: Path):
    """Load label rows from JSON / JSONL / CSV, or every file in a directory."""
    if path.is_dir():
        rows = []
        for child in sorted(path.iterdir()):
            if child.is_file() and child.suffix.lower() in (".json", ".jsonl", ".csv"):
                rows.extend(load_rows(child))
        return rows
    suffix = path.suffix.lower()
    if suffix == ".csv":
        with path.open(encoding="utf-8-sig", newline="") as f:
            return [{norm_key(k): norm_value(v) for k, v in row.items()} for row in csv.DictReader(f)]
    with path.open(encoding="utf-8-sig") as f:
        text = f.read()
    if suffix == ".jsonl":
        docs = [json.loads(line) for line in text.splitlines() if line.strip()]
    else:
        docs = json.loads(text)
    if isinstance(docs, dict):
        for key in ("labels", "rows", "episodes", "data", "items"):
            if isinstance(docs.get(key), list):
                docs = docs[key]
                break
        else:
            docs = [docs]
    return [{norm_key(k): norm_value(v) for k, v in row.items()} for row in docs if isinstance(row, dict)]


def pick(row, *names, default=None):
    """First present key among aliases."""
    for name in names:
        value = row.get(norm_key(name))
        if value not in (None, ""):
            return value
    return default


def as_int(value):
    try:
        return int(float(value))
    except (TypeError, ValueError):
        return None


def rate(num, den):
    return round(100.0 * num / den, 1) if den else None


# ------------------------------------------------------------------ A 族

def a_family(rows):
    library = []
    excluded_style = 0
    for row in rows:
        kind = pick(row, "human_kind", "kind", default="")
        if not isinstance(kind, str) or kind.strip().lower() not in CORRECTIONS:
            continue
        corr_type = pick(row, "corr_type", "correction_type", default="")
        corr_type = corr_type.strip().lower() if isinstance(corr_type, str) else ""
        if corr_type == "style":
            excluded_style += 1
            continue
        self_check = pick(row, "self_check", "agent_check", default="none")
        self_check = self_check.strip().lower() if isinstance(self_check, str) else "none"
        if self_check not in SELF_CHECK_VALUES:
            self_check = "none"
        library.append({
            "sid": row.get("sid"),
            "seq": row.get("seq"),
            "self_check": self_check,
            "corr_type": corr_type or "unknown",
            "positive": truthy(pick(row, "positive")),
            "effective": truthy(pick(row, "effective", "is_effective")),
            "reverted": truthy(pick(row, "reverted", "rolled_back")),
            "codified": truthy(pick(row, "codified", "solidified")),
            "beyond": (pick(row, "beyond", default="") or "").strip().upper()[:1],
        })

    counts = Counter(item["self_check"] for item in library)
    n = len(library)
    beyond = Counter(item["beyond"] for item in library if item["beyond"] in {"A", "B", "C"})
    positive_n = sum(1 for item in library if item["positive"])
    effective_n = sum(1 for item in library if item["effective"])
    reverted_n = sum(1 for item in library if item["reverted"])
    codified_n = sum(1 for item in library if item["codified"])
    return {
        "counts": {code: counts.get(code, 0) for code in SELF_CHECK_VALUES},
        "n": n,
        "excluded_style": excluded_style,
        "corr_types": dict(Counter(item["corr_type"] for item in library).most_common()),
        "beyond": dict(beyond.most_common()),
        "raw": {
            "positive": positive_n, "effective": effective_n, "reverted": reverted_n,
            "codified": codified_n,
            "acceptance_rate": rate(positive_n, n),
            "effective_rate": rate(effective_n, n),
            "mis_correction_rate": rate(reverted_n, n),
            "codify_rate": rate(codified_n, n),
            "beyond_rate": rate(beyond.get("B", 0) + beyond.get("C", 0), n),
            "fallback_rate": rate(beyond.get("A", 0), n),
        },
    }


# ------------------------------------------------------------------ B 族

def b_family(rows):
    entries = []
    for row in rows:
        category = pick(row, "category", "b_category", default="")
        score = as_int(pick(row, "score", "b_score"))
        if not isinstance(category, str) or category.strip().lower() not in CATEGORIES:
            continue
        if score is None:
            continue
        confidence = pick(row, "confidence", default="")
        entries.append({
            "sid": row.get("sid"), "seq": row.get("seq"),
            "category": category.strip().lower(),
            "score": max(0, min(2, score)),
            "confidence": confidence.strip().lower() if isinstance(confidence, str) else "",
            "changed_plan": pick(row, "changed_plan", default=""),
            "outcome": pick(row, "outcome", default=None),
        })
    if not entries:
        return None
    means, per_category = {}, {}
    for category in CATEGORIES:
        scores = [e["score"] for e in entries if e["category"] == category]
        means[category] = round(sum(scores) / len(scores), 2) if scores else 0.0
        per_category[category] = {"n": len(scores),
                                  "low_confidence": sum(1 for e in entries
                                                        if e["category"] == category
                                                        and e["confidence"] == "low")}
    return {
        "n": len(entries),
        "means": means,
        "low_confidence": sum(1 for e in entries if e["confidence"] == "low"),
        "per_category": per_category,
        "outcomes": dict(Counter(str(e["outcome"]) for e in entries if e["outcome"]).most_common()),
        "pending_outcome": sum(1 for e in entries if not e["outcome"]),
        "changed_plan": dict(Counter(str(e["changed_plan"]) for e in entries).most_common()),
        "entries": entries,
    }


# ------------------------------------------------------------------ A-style

def a_style_family(rows, cfg):
    feedback_kinds = set(cfg["A_style"].get("feedback_kinds", []))
    tagged = []
    for row in rows:
        detail = pick(row, "detail_level", default="")
        if not isinstance(detail, str) or not detail.strip():
            continue
        kind = pick(row, "human_kind", "kind", default="")
        if isinstance(kind, str) and kind.strip() and kind.strip().lower() not in feedback_kinds:
            continue
        row = dict(row)
        row["detail_level"] = detail.strip()
        row["evidence"] = str(pick(row, "evidence", default="none") or "none").strip()
        tagged.append(row)
    if not tagged:
        return None
    sys.path.insert(0, str(HERE))
    import a_style
    return a_style.summarize(tagged, cfg)


# ------------------------------------------------------------------ loop

def loop_family(rows, explicit=None, loop_file=None, episodes=None):
    """loop 分布：逐条 `loop_mode` 按 episode 计票；整会话映射按该会话 episode 数加权。

    `--loop-file` 给的是「一个会话一个主模式」，直接数票会让 16 轮的会话和 1 轮的
    会话同权（SKILL.md §5.1 要求按 episode 数或真人轮数加权），所以拿 episodes 数当权重。
    """
    votes = Counter()
    weighting = "per_row"
    for row in rows:
        mode = pick(row, "loop_mode", "loop", "mode")
        if isinstance(mode, str) and mode.strip():
            votes[mode.strip().lower()] += 1
    if loop_file:
        mapping = json.loads(Path(loop_file).read_text(encoding="utf-8"))
        per_sid = Counter(e.get("sid") for e in (episodes or []) if e.get("sid"))
        if isinstance(mapping, dict):
            for sid, value in mapping.items():
                mode = value if isinstance(value, str) else (
                    value.get("mode") if isinstance(value, dict) else None)
                if not isinstance(mode, str) or not mode.strip():
                    continue
                votes[mode.strip().lower()] += per_sid.get(sid, 1)
                weighting = "episode_count" if per_sid else "session_count"
    if explicit:
        votes[explicit.strip().lower()] = max(votes[explicit.strip().lower()], 1)
    total = sum(votes.values())
    if not total:
        return None
    shares = {mode: round(100.0 * n / total, 1) for mode, n in votes.most_common()}
    mode = next(iter(shares))
    return {
        "mode": mode,
        "shares": shares,
        "n": total,
        "weighting": weighting,
        "majority": shares[mode] > 50.0,
        "mixed": len(shares) > 1 and shares[mode] <= 50.0,
        "dominant": f"dominant {mode}" if shares[mode] <= 50.0 else mode,
    }


# ------------------------------------------------------------------ 分母与整体

def denominators(rows, episodes=None):
    kinds = Counter()
    for row in rows:
        kind = pick(row, "human_kind", "kind", default="")
        kinds[kind.strip().lower() if isinstance(kind, str) else ""] += 1
    correctable = sum(n for kind, n in kinds.items() if kind in CORRECTABLE)
    corrections = sum(n for kind, n in kinds.items() if kind in CORRECTIONS)
    human_inputs = len(episodes) if episodes is not None else None
    # 标注行对不上任何 episode（seq 抄错、会话没导出）时会污染分子，必须报出来
    keys = {(e.get("sid"), e.get("seq")) for e in (episodes or [])
            if e.get("sid") is not None and e.get("seq") is not None}
    unmatched = [row for row in rows
                 if keys and row.get("sid") is not None and row.get("seq") is not None
                 and (row.get("sid"), row.get("seq")) not in keys]
    return {
        "human_inputs": human_inputs,
        "labeled": len(rows),
        "unlabeled": max(0, human_inputs - len(rows)) if human_inputs is not None else None,
        # 标注比 episode 还多：episodes 文件过期，或会话被 harness 清理掉了
        "labels_beyond_episodes": max(0, len(rows) - human_inputs) if human_inputs is not None else 0,
        "unmatched_labels": len(unmatched),
        "unmatched_samples": [{"sid": str(r.get("sid"))[:8], "seq": r.get("seq")} for r in unmatched][:5],
        "human_kinds": dict(kinds.most_common()),
        "correctable": correctable,
        "corrections": corrections,
        "correction_rate": rate(corrections, correctable),
    }


def cohort_thresholds(session_metrics):
    """Dr/An 中位数做相对阈值（SKILL.md §4 的 Dr/An 分型集中）。"""
    drs, ans = [], []
    for doc in session_metrics.values():
        dran = (doc.get("B_detail") or {}).get("Dr/An") or {}
        if dran.get("Dr") is not None:
            drs.append(dran["Dr"])
            ans.append(dran["An"])
    if len(drs) < 2:
        return None
    return {"dr_threshold": round(statistics.median(drs), 2),
            "an_threshold": round(statistics.median(ans), 2),
            "calibrated_on": len(drs), "method": "median"}


def b_type_doc(means, cfg, cohort=None, n=None):
    """Same Dr/An arithmetic as type_label.py, so the report can show it early."""
    pairs = cfg["B"]["pairs"]
    names = cfg["B"]["categories"]          # 码 -> 类目名：D=direction, T=tradeoff …
    dr = sum(means.get(names[c], 0.0) for c in pairs["Dr"])
    an = sum(means.get(names[c], 0.0) for c in pairs["An"])
    threshold = cfg["B"].get("threshold", 2.0)
    dr_limit = (cohort or {}).get("dr_threshold", threshold)
    an_limit = (cohort or {}).get("an_threshold", threshold)
    key = f"Dr{'+' if dr > dr_limit else '-'}An{'+' if an > an_limit else '-'}"
    return {"key": key, "Dr": round(dr, 2), "An": round(an, 2),
            "Dr_threshold": dr_limit, "An_threshold": an_limit,
            "adjective": cfg["B"].get("adjectives", {}).get(key), "n": n}


def build_metrics(rows, cfg, episodes=None, loop=None, loop_file=None, cohort=None):
    a = a_family(rows)
    b = b_family(rows)
    style = a_style_family(rows, cfg)
    loop_doc = loop_family(rows, loop, loop_file, episodes)
    metrics = {
        "A": {"counts": a["counts"]},
        "loop": loop_doc,
        "A_style": style,
        "cohort": cohort,
    }
    if b:
        metrics["B"] = {"n": b["n"], "means": b["means"]}
        metrics["B_detail"] = {k: v for k, v in b.items() if k != "entries"}
        metrics["B_detail"]["Dr/An"] = b_type_doc(b["means"], cfg, cohort, b["n"])
    else:
        metrics["B"] = None
    metrics["raw"] = {
        "denominators": denominators(rows, episodes),
        "A": {k: v for k, v in a.items() if k != "raw"},
        "A_rates": a["raw"],
        "A_library_n": a["n"],
        "sessions": len({row.get("sid") for row in rows if row.get("sid")}) or None,
        "note": "A.counts 只含非 style 纠正；分母先收紧（method.md §2）。",
    }
    return metrics


def main():
    parser = argparse.ArgumentParser(description=__doc__,
                                     formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("labels", nargs="*", help="标注结果：JSON / JSONL / CSV / 目录")
    parser.add_argument("--episodes", type=Path, help="导出的 episodes.json，用来取真人输入分母")
    parser.add_argument("--config", type=Path, default=DEFAULT_CONFIG)
    parser.add_argument("--loop", help="整段会话的 loop 主模式（没有逐条标注时用）")
    parser.add_argument("--loop-file", type=Path,
                        help="sid → loop mode 的 JSON 映射；配合 --episodes 时按 episode 数加权")
    parser.add_argument("--by-session", action="store_true", help="额外输出逐会话 metrics")
    parser.add_argument("--cohort", choices=("median",), help="用同批会话的 Dr/An 中位数做阈值")
    parser.add_argument("--keep-unmatched", action="store_true",
                        help="保留对不上 episode 的标注（默认丢弃：会话没导出或已被 harness 清理）")
    parser.add_argument("-o", "--out", type=Path, help="输出路径；缺省打印到 stdout")
    args = parser.parse_args()

    rows = []
    for src in args.labels:
        path = Path(src)
        if not path.exists():
            print(f"[跳过] {path} 不存在", file=sys.stderr)
            continue
        rows.extend(load_rows(path))
    if not rows:
        print("没有读到标注行；至少要有一个 labels 文件。", file=sys.stderr)
        return 1

    cfg = load_config(args.config)
    episodes = None
    dropped = 0
    dropped_samples = []
    if args.episodes:
        episodes = json.loads(Path(args.episodes).read_text(encoding="utf-8"))
        if isinstance(episodes, dict):
            episodes = episodes.get("episodes", [])
        keys = {(e.get("sid"), e.get("seq")) for e in episodes
                if e.get("sid") is not None and e.get("seq") is not None}
        if keys and not args.keep_unmatched:
            kept = [row for row in rows if (row.get("sid"), row.get("seq")) in keys]
            dropped = len(rows) - len(kept)
            dropped_samples = [{"sid": str(r.get("sid"))[:8], "seq": r.get("seq")}
                               for r in rows if (r.get("sid"), r.get("seq")) not in keys][:5]
            if dropped:
                print(f"⚠ 丢弃 {dropped} 条对不上 episode 的标注（会话没导出，或已被 harness 清理）；"
                      f"要保留加 --keep-unmatched：{dropped_samples}", file=sys.stderr)
                rows = kept

    cohort = None
    per_session = None
    if args.by_session:
        groups = {}
        for row in rows:
            groups.setdefault(row.get("sid") or "all", []).append(row)
        per_session = {}
        for sid, group in sorted(groups.items()):
            eps = [e for e in episodes or [] if e.get("sid") == sid]
            per_session[sid] = build_metrics(group, cfg, eps, args.loop, args.loop_file, None)
        if args.cohort == "median":
            cohort = cohort_thresholds(per_session)
            for doc in per_session.values():
                if doc.get("B"):
                    doc["cohort"] = cohort
                    doc["B_detail"]["Dr/An"] = b_type_doc(doc["B"]["means"], cfg, cohort, doc["B"]["n"])

    metrics = build_metrics(rows, cfg, episodes, args.loop, args.loop_file, cohort)
    if dropped:
        den = metrics["raw"]["denominators"]
        den["unmatched_labels"] = dropped
        den["unmatched_samples"] = dropped_samples
    if per_session is not None:
        metrics["sessions"] = per_session

    text = json.dumps(metrics, ensure_ascii=False, indent=2)
    if args.out:
        args.out.write_text(text + "\n", encoding="utf-8")
        raw = metrics["raw"]
        print(f"metrics -> {args.out}", file=sys.stderr)
        unmatched = raw["denominators"].get("unmatched_labels")
        if unmatched:
            print(f"  ⚠ {unmatched} 条标注对不上任何 episode（seq 抄错或会话没导出）："
                  f"{raw['denominators'].get('unmatched_samples')}", file=sys.stderr)
        print(f"  A 库 n={raw['A_library_n']}  counts={metrics['A']['counts']}", file=sys.stderr)
        b = metrics.get("B_detail")
        if b:
            print(f"  B n={b['n']}  means={b['means']}  {b['Dr/An']['key']}", file=sys.stderr)
        style = metrics.get("A_style")
        if style:
            print(f"  A-style={style['style']}  fine_score={style['fine_score']}  n={style['n']}", file=sys.stderr)
        if metrics.get("loop"):
            print(f"  loop={metrics['loop']['mode']}  shares={metrics['loop']['shares']}", file=sys.stderr)
    else:
        print(text)
    return 0


if __name__ == "__main__":
    sys.exit(main())
