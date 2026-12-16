"""Tests for the review sampler and agreement scorer (method.md §3.3)."""
from __future__ import annotations

import json
import sys
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO / "scripts"))

import sample_review as sr  # noqa: E402


def label(seq, sid="s1", **fields):
    row = {"sid": sid, "seq": seq}
    row.update(fields)
    return row


def test_sample_is_stratified_and_reproducible():
    labels = ([label(i, sid="big", human_kind="new") for i in range(20)]
              + [label(i, sid="small", human_kind="new") for i in range(2)])
    a = sr.stratified_sample(labels, 6, seed=1)
    b = sr.stratified_sample(labels, 6, seed=1)
    assert [(r["sid"], r["seq"]) for r in a] == [(r["sid"], r["seq"]) for r in b]
    assert {r["sid"] for r in a} == {"big", "small"}       # 小会话也保底一条
    assert len(a) == 6


def test_score_detects_off_by_one_and_mismatch():
    items = [
        {"n": 1, "sid": "s1", "seq": 1, "labels": {"self_check": "none", "human_kind": "correct"},
         "reviewer_self_check": "ran", "reviewer_human_kind": "correct"},
        {"n": 2, "sid": "s1", "seq": 2, "labels": {"self_check": "ran", "human_kind": "new"},
         "reviewer_self_check": "ran", "reviewer_human_kind": "new"},
        {"n": 3, "sid": "s1", "seq": 3, "labels": {"score": 2, "human_kind": "new"},
         "reviewer_score": 0, "reviewer_human_kind": "new"},
    ]
    text, verdicts, summary = sr.score(items)
    assert verdicts["agree"] == 1
    assert verdicts["off_by_one"] == 1        # none -> ran 差一档
    assert verdicts["mismatch"] == 1          # score 2 -> 0 差两档
    assert summary["exact_agreement"] == 33.3
    assert len(summary["disagreements"]) == 2


def test_fields_absent_on_both_sides_are_skipped():
    items = [{"n": 1, "sid": "s1", "seq": 1,
              "labels": {"human_kind": "new", "corr_type": None},
              "reviewer_human_kind": "new", "reviewer_corr_type": None}]
    text, verdicts, summary = sr.score(items)
    assert summary["per_field"]["corr_type"]["skip"] == 1
    assert summary["per_field"]["corr_type"]["mismatch"] == 0


def test_sheet_and_json_round_trip(tmp_path):
    labels = [label(1, sid="s1", human_kind="correct", corr_type="correctness",
                    self_check="ran", confidence="low")]
    episodes = [{"sid": "s1", "seq": 1, "user": "断言写错了", "agent_before": "之前的话",
                 "tools": ["Bash: pytest -q"]}]
    inventory = {"detail": [{"session": "s1", "title": "测试会话"}]}
    sheet, out = tmp_path / "review.md", tmp_path / "review.json"
    items = sr.build_sheet(labels, episodes, inventory, sheet, out)
    text = sheet.read_text(encoding="utf-8")
    assert "断言写错了" in text and "测试会话" in text
    assert "这条算" in text or "人指出的是" in text      # 每条都带「要看的」问题
    assert "☐ 一致" in text
    assert json.loads(out.read_text(encoding="utf-8"))[0]["labels"]["human_kind"] == "correct"
    assert set(items[0]["reviewer"]) == {f"reviewer_{f}" for f in sr.FIELDS}


def test_whole_row_rejection_is_recorded():
    """复核者可以整条否掉（「这条不该进 B 表」），判决不落在单个字段上。"""
    items = [{"n": 1, "sid": "s1", "seq": 1,
              "labels": {"human_kind": "question", "category": "tradeoff", "score": 1},
              "reviewer_human_kind": "question", "reviewer_category": None, "reviewer_score": None,
              "reviewer_verdict": "mismatch", "reviewer_note": "移出 B 表：是评价不是决策记录"}]
    text, verdicts, summary = sr.score(items)
    assert verdicts["mismatch"] == 1
    assert summary["disagreements"][0]["field"] == "(整条)"
    assert "移出 B 表" in summary["disagreements"][0]["reviewer"]


def test_outcome_and_changed_plan_are_scored():
    items = [{"n": 1, "sid": "s1", "seq": 1,
              "labels": {"outcome": "never_landed", "changed_plan": "yes"},
              "reviewer_outcome": "unknown", "reviewer_changed_plan": "yes"}]
    text, verdicts, summary = sr.score(items)
    assert summary["per_field"]["outcome"]["mismatch"] == 1
    assert summary["per_field"]["changed_plan"]["agree"] == 1
