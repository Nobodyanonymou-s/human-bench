"""Tests for the report renderer: numbers filled, narrative left to the agent."""
from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO / "scripts"))

import aggregate_labels as ag  # noqa: E402
import report as rp  # noqa: E402

CFG = ag.load_config(REPO / "data" / "type-config.json")
CHARACTERS = json.loads((REPO / "data" / "characters.json").read_text(encoding="utf-8"))


def row(seq, sid="s1", **fields):
    base = {"sid": sid, "seq": seq}
    base.update(fields)
    return base


def rich_rows():
    """A/B/A-style/loop 都齐的一组标注。"""
    return [
        row(1, human_kind="new", loop_mode="navigator", detail_level="local",
            evidence="criterion", category="direction", score=2, confidence="high",
            changed_plan="yes", outcome="adopted"),
        row(2, human_kind="correct", corr_type="verification", self_check="ran_and_missed",
            positive="yes：补了集成测试", beyond="B", effective=True, detail_level="item",
            evidence="artifact", category="verification", score=2, confidence="high",
            changed_plan="yes", outcome="adopted", loop_mode="inspector"),
        row(3, human_kind="constrain", corr_type="spec-PMF", self_check="ran",
            positive="yes", beyond="C", effective=True, detail_level="item",
            evidence="artifact+criterion", category="tradeoff", score=1, confidence="medium",
            changed_plan="yes", outcome="adopted", loop_mode="deputy"),
        row(4, human_kind="correct", corr_type="correctness", self_check="none",
            positive="no", beyond="A", effective=False, reverted=True, detail_level="outcome",
            evidence="none", category="modeling", score=1, confidence="low",
            changed_plan="no", outcome="reverted", loop_mode="inspector"),
        row(5, human_kind="accept", detail_level="local", evidence="criterion",
            loop_mode="deputy"),
        row(6, human_kind="question", loop_mode="scholar", detail_level="item",
            evidence="artifact"),
        row(7, human_kind="confirm", loop_mode="autopilot"),
        row(8, human_kind="correct", corr_type="style", self_check="none", positive="yes",
            loop_mode="deputy"),
    ]


def metrics_for(rows, episodes=None, **kwargs):
    return ag.build_metrics(rows, CFG, episodes=episodes or [{}] * len(rows), **kwargs)


INVENTORY = {
    "sessions": 3,
    "totals": {"records": 900, "human_inputs": 40, "injections": 800, "tool_calls": 120,
               "tool_results": 118, "episodes": 40},
    "injection_reasons": {"attachment:total_token_reminder": 600, "away_summary": 12,
                          "isMeta": 3},
    "detail": [{
        "session": "s1", "version": ["2.1.263"], "models": ["m1"], "effort": ["high"],
        "permission_mode": ["auto"], "mode": ["normal"], "entrypoint": ["cli"],
        "cwd": ["/w"], "git_branch": ["main"], "start": "2026-12-01T00:00:00Z",
        "end": "2026-12-02T00:00:00Z",
        "counts": {"tool_names": {"Bash": 90, "Edit": 30}},
    }],
}


def test_every_templated_number_is_filled():
    text = rp.render(metrics_for(rich_rows()), INVENTORY, CFG, CHARACTERS)
    assert "__" not in text                      # 模板里不许留空格
    assert "**幼师**" in text                    # A12×deputy，查表得出，不是生成的
    for needle in ("纠正率 = **", "实现验收率 = **", "有效纠正率 = **", "误纠率 = **",
                   "超越率 = **", "兜底率 = **", "固化率 = **"):
        assert needle in text, needle


def test_rates_carry_their_denominators():
    text = rp.render(metrics_for(rich_rows()), INVENTORY, CFG, CHARACTERS)
    # 可纠正输入 7 条（confirm 不进分母），候选纠正 4 条，A 库 3 条（style 不计）
    assert "纠正率 = **57.1%**（4 / 7）" in text
    assert "实现验收率 = **66.7%**（2 / 3）" in text
    assert "有效纠正率 = **66.7%**（2 / 3）" in text
    assert "超越率 = **66.7%**（2 / 3）" in text
    assert "兜底率 = **33.3%**（1 / 3）" in text
    assert "误纠率 = **33.3%**（1 / 3）" in text


def test_scope_mismatch_is_called_out():
    text = rp.render(metrics_for(rich_rows()), INVENTORY, CFG, CHARACTERS)
    assert "⚠ 清单里有 3 个会话 / 40 条真人输入" in text
    assert "未标注的会话不进本次任何指标" in text
    assert "清单口径" in text and "标注口径" in text


def test_missing_data_is_stated_not_guessed():
    text = rp.render(ag.build_metrics([row(1, human_kind="new")], CFG), None, CFG, CHARACTERS)
    assert "A 库为空" in text
    assert "没有 B 条目" in text
    assert "A-style：未计算" in text
    assert "loop：缺失" in text
    assert "不出主型角色" in text
    assert "unknown（没传 `--inventory`）" in text
    assert "拦截覆盖率 / 逃逸率：—" in text


def test_agent_slots_present_with_questions():
    text = rp.render(metrics_for(rich_rows()), INVENTORY, CFG, CHARACTERS)
    assert text.count("> 待填写：") == 4
    assert "## 分析说明" in text
    assert "不要重算" in text
    assert "ran_and_missed" in text.split("## 分析说明")[1]  # 问题里带着要看的字段
    # 分析说明在角色命名之后：叙述要能引用分型
    assert text.index("## 角色命名") < text.index("## 分析说明")
    assert text.index("## 分析说明") < text.index("## 逐会话附录")


def test_per_session_appendix_renders_every_session():
    rows = rich_rows() + [row(1, sid="s2", human_kind="correct", corr_type="correctness",
                             self_check="ran_and_missed", positive="yes", beyond="B",
                             effective=True, loop_mode="inspector", detail_level="item",
                             evidence="artifact", category="direction", score=2)]
    groups = {}
    for item in rows:
        groups.setdefault(item["sid"], []).append(item)
    per_session = {sid: ag.build_metrics(group, CFG) for sid, group in groups.items()}
    metrics = metrics_for(rows)
    metrics["sessions"] = per_session
    text = rp.render(metrics, INVENTORY, CFG, CHARACTERS)
    appendix = text.split("## 逐会话附录")[1]
    assert "`s1`" in appendix and "`s2`" in appendix
    assert "小样本" in appendix                  # s2 样本少，要如实标
    assert "只作附注" in text


def test_degenerate_cohort_threshold_is_flagged():
    rows = rich_rows()
    groups = {"s1": rows}
    per_session = {"s1": ag.build_metrics(rows, CFG)}
    metrics = metrics_for(rows, cohort={"dr_threshold": 2.0, "an_threshold": 0.0,
                                        "calibrated_on": 2, "method": "median"})
    metrics["sessions"] = per_session
    text = rp.render(metrics, INVENTORY, CFG, CHARACTERS)
    assert "阈值退化为 0" in text


def test_unlabeled_episodes_flagged_on_loop():
    rows = rich_rows()[:4]
    text = rp.render(ag.build_metrics(rows, CFG, episodes=[{}] * 10), INVENTORY, CFG, CHARACTERS)
    assert "只有已标注的 episode 计票" in text and "6 条未标注" in text


def test_cli_writes_report(tmp_path):
    metrics_path = tmp_path / "metrics.json"
    metrics_path.write_text(json.dumps(metrics_for(rich_rows()), ensure_ascii=False),
                            encoding="utf-8")
    out = tmp_path / "report.md"
    result = subprocess.run([sys.executable, str(REPO / "scripts" / "report.py"),
                                str(metrics_path), "-o", str(out)],
                                check=True, capture_output=True, text=True,
                                encoding="utf-8")
    assert "report ->" in result.stderr
    text = out.read_text(encoding="utf-8")
    assert "留 4 处分析说明" in result.stderr
    assert text.startswith("# 会话评测报告")
    assert text.rstrip().endswith("分析说明由 Agent 填写。")


def test_phantom_labels_are_flagged_in_report():
    rows = [row(999, human_kind="correct", corr_type="correctness", self_check="ran",
                positive="yes", beyond="B", effective=True)]
    metrics = ag.build_metrics(rows, CFG, episodes=[{"sid": "s1", "seq": 1}])
    text = rp.render(metrics, INVENTORY, CFG, CHARACTERS)
    assert "条标注对不上任何 episode" in text
    assert "照样进了分子" in text


def test_review_summary_renders_in_report():
    metrics = metrics_for(rich_rows())
    metrics["review"] = {"sample_size": 10, "exact_agreement": 70.0, "graded_agreement": 80.0,
                         "reviewer": "Agent 自检（复算，非人工抽检）",
                         "disagreements": [{"field": "human_kind"}], "note": "改判 2 条已回填"}
    text = rp.render(metrics, INVENTORY, CFG, CHARACTERS)
    assert "Agent 自检（复算，非人工抽检）：抽 10 条，完全一致 70.0%" in text
    assert "分级一致（含差一档）80.0%" in text
    assert "改判 2 条已回填" in text


def test_missing_review_leaves_placeholder():
    text = rp.render(metrics_for(rich_rows()), INVENTORY, CFG, CHARACTERS)
    assert "人工抽检：—" in text
