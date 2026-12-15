#!/usr/bin/env python3
"""Aggregate L1 A-style (feedback granularity) labels.

Input CSV must have at least:
  detail_level, evidence

Optional:
  sid, human_kind, confidence, in_A_library

This only measures expression granularity, not whether the human actually
opened a diff, ran tests, or inspected an artifact.
"""

from __future__ import annotations

import argparse
import csv
import json
from collections import Counter
from pathlib import Path


DEFAULT_CONFIG = Path(__file__).resolve().parent.parent / "data" / "type-config.json"


def truthy(value: str) -> bool:
    return str(value).strip().lower() in {"1", "true", "yes", "y"}


def has_evidence(row: dict[str, str]) -> bool:
    return row.get("evidence", "").strip() not in {"", "none"}


def summarize(rows: list[dict[str, str]], cfg: dict) -> dict:
    style_cfg = cfg["A_style"]
    weights = style_cfg["detail_weights"]
    threshold = float(style_cfg["threshold"])
    min_feedback = int(style_cfg["min_feedback"])
    labels = style_cfg["levels"]

    n = len(rows)
    detail = Counter(row["detail_level"] for row in rows)
    evidence = Counter(row["evidence"] for row in rows)
    confidence = Counter(row.get("confidence", "").strip() or "unknown" for row in rows)

    scored = [row for row in rows if row["detail_level"] in weights]
    if scored:
        fine_score = sum(weights[row["detail_level"]] for row in scored) / len(scored)
    else:
        fine_score = 0.0

    evidence_rate = sum(1 for row in rows if has_evidence(row)) / n if n else 0.0
    if n < min_feedback:
        style_code = "unknown"
    elif fine_score < threshold:
        style_code = "coarse"
    else:
        style_code = "fine"

    return {
        "n": n,
        "detail_levels": dict(detail),
        "evidence": dict(evidence),
        "confidence": dict(confidence),
        "fine_score": round(fine_score, 4),
        "evidence_rate": round(evidence_rate, 4),
        "style_code": style_code,
        "style": labels[style_code],
        "min_feedback": min_feedback,
        "threshold": threshold,
    }


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--input", required=True, type=Path)
    parser.add_argument("--config", type=Path, default=DEFAULT_CONFIG)
    parser.add_argument("--json-out", type=Path)
    args = parser.parse_args()

    cfg = json.loads(args.config.read_text(encoding="utf-8"))
    feedback_kinds = set(cfg["A_style"].get("feedback_kinds", []))

    with args.input.open(encoding="utf-8-sig", newline="") as f:
        raw = list(csv.DictReader(f))

    rows = [
        row
        for row in raw
        if not row.get("human_kind") or row["human_kind"].strip() in feedback_kinds
    ]
    for row in rows:
        row["detail_level"] = row.get("detail_level", "").strip()
        row["evidence"] = row.get("evidence", "").strip()

    sessions: dict[str, list[dict[str, str]]] = {}
    for row in rows:
        sessions.setdefault(row.get("sid", "").strip() or "all", []).append(row)

    result = {
        "metric": "A-style",
        "source": "L1",
        "input": str(args.input),
        "overall": summarize(rows, cfg),
        "sessions": {sid: summarize(group, cfg) for sid, group in sorted(sessions.items())},
    }

    if any("in_A_library" in row for row in rows):
        a_rows = [row for row in rows if truthy(row.get("in_A_library", ""))]
        result["a_only"] = summarize(a_rows, cfg)

    text = json.dumps(result, ensure_ascii=False, indent=2)
    if args.json_out:
        args.json_out.write_text(text + "\n", encoding="utf-8")
    else:
        print(text)


if __name__ == "__main__":
    main()
