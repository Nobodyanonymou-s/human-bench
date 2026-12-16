"""Tests for the label aggregator (labels -> metrics.json -> type_label.py)."""
from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO / "scripts"))

import aggregate_labels as ag  # noqa: E402

CFG = ag.load_config(REPO / "data" / "type-config.json")


def row(seq=1, sid="s1", **fields):
    base = {"sid": sid, "seq": seq}
    base.update(fields)
    return base


def test_a_family_counts_and_rates():
    rows = [
        row(1, human_kind="correct", corr_type="verification", self_check="ran_and_missed",
           positive="yes", beyond="B", effective=True),
        row(2, human_kind="correct", corr_type="correctness", self_check="ran",
           positive="yes：改了口径", beyond="A", effective=True),
        row(3, human_kind="constrain", corr_type="spec-PMF", self_check="none",
           positive="no", beyond="C", effective=False, reverted=True),
        row(4, human_kind="correct", corr_type="style", self_check="none", positive="yes"),
        row(5, human_kind="question"),
    ]
    metrics = ag.build_metrics(rows, CFG)
    assert metrics["A"]["counts"] == {"ran_and_missed": 1, "ran": 1, "none": 1}
    assert metrics["raw"]["A_library_n"] == 3
    assert metrics["raw"]["A"]["excluded_style"] == 1
    rates = metrics["raw"]["A_rates"]
    assert rates["acceptance_rate"] == round(100 * 2 / 3, 1)
    assert rates["effective_rate"] == round(100 * 2 / 3, 1)
    assert rates["mis_correction_rate"] == round(100 * 1 / 3, 1)
    assert rates["beyond_rate"] == round(100 * 2 / 3, 1)   # B + C
    assert rates["fallback_rate"] == round(100 * 1 / 3, 1)


def test_denominators_tighten_before_rating():
    rows = [row(i, human_kind=k) for i, k in enumerate(
        ["new", "correct", "constrain", "accept", "question", "chitchat", "confirm"], 1)]
    den = ag.denominators(rows, episodes=[{}] * 10)
    assert den["labeled"] == 7 and den["human_inputs"] == 10 and den["unlabeled"] == 3
    assert den["correctable"] == 5          # 寒暄/确认不进分母
    assert den["corrections"] == 2
    assert den["correction_rate"] == 40.0


def test_b_family_means_and_dr_an():
    rows = [row(1, category="direction", score=2, confidence="high", changed_plan="yes"),
            row(2, category="modeling", score=1, confidence="low", changed_plan="yes"),
            row(3, category="tradeoff", score=2, confidence="medium"),
            row(4, category="verification", score=1, confidence="low")]
    metrics = ag.build_metrics(rows, CFG)
    b = metrics["B_detail"]
    assert metrics["B"]["n"] == 4
    assert metrics["B"]["means"] == {"direction": 2.0, "modeling": 1.0, "tradeoff": 2.0,
                                     "verification": 1.0}
    assert b["low_confidence"] == 2
    assert b["Dr/An"]["key"] == "Dr+An-"       # Dr=4.0 An=2.0，阈值 2.0
    assert b["Dr/An"]["adjective"] == "决断的"
    assert b["pending_outcome"] == 4


def test_a_style_and_loop_come_from_the_same_rows():
    rows = [row(1, human_kind="correct", detail_level="item", evidence="artifact",
                loop_mode="inspector"),
            row(2, human_kind="accept", detail_level="local", evidence="criterion",
                loop_mode="inspector"),
            row(3, human_kind="constrain", detail_level="outcome", evidence="none",
                loop_mode="deputy"),
            row(4, human_kind="question", detail_level="item", evidence="none",
                loop_mode="inspector")]  # question 不进 A-style
    metrics = ag.build_metrics(rows, CFG)
    style = metrics["A_style"]
    assert style["n"] == 3                      # 只有 feedback 进 A-style
    assert style["style_code"] == "unknown"     # n < 5 -> 未定
    assert abs(style["fine_score"] - round((1 + 0.5) / 3, 4)) < 1e-9
    assert metrics["loop"]["mode"] == "inspector"
    assert metrics["loop"]["shares"] == {"inspector": 75.0, "deputy": 25.0}
    assert metrics["loop"]["mixed"] is False and metrics["loop"]["majority"] is True


def test_loop_tie_is_marked_mixed_but_still_named():
    doc = ag.loop_family([row(1, loop_mode="deputy"), row(2, loop_mode="scholar")])
    assert doc["shares"] == {"deputy": 50.0, "scholar": 50.0}
    assert doc["mixed"] is True
    assert doc["dominant"].startswith("dominant ")   # 仍取最大项算 A×loop
    assert doc["mode"] in {"deputy", "scholar"}


def test_explicit_loop_and_loop_file_override(tmp_path):
    rows = [row(1, human_kind="new")]
    assert ag.build_metrics(rows, CFG, loop="scholar")["loop"]["mode"] == "scholar"
    loop_file = tmp_path / "loop.json"
    loop_file.write_text(json.dumps({"s1": "autopilot"}), encoding="utf-8")
    doc = ag.build_metrics(rows, CFG, loop_file=loop_file)["loop"]
    assert doc["mode"] == "autopilot"
    assert doc["weighting"] == "session_count"      # 没给 episodes 就只能一票


def test_session_loop_mapping_is_weighted_by_episode_count(tmp_path):
    """整会话映射不能让 16 轮和 1 轮的会话同权（SKILL.md §5.1）。"""
    episodes = [{"sid": "big"}] * 16 + [{"sid": "small"}] * 1
    loop_file = tmp_path / "loop.json"
    loop_file.write_text(json.dumps({"big": "inspector", "small": "navigator"}), encoding="utf-8")
    doc = ag.build_metrics([row(1, human_kind="new")], CFG, episodes=episodes,
                           loop_file=loop_file)["loop"]
    assert doc["weighting"] == "episode_count"
    assert doc["shares"] == {"inspector": 94.1, "navigator": 5.9}
    assert doc["mode"] == "inspector"


def test_overall_pools_raw_rows_instead_of_averaging_sessions(tmp_path):
    """整体 = 原始输入层聚合；不能平均各会话的率。"""
    rows = [row(1, sid="a", human_kind="correct", corr_type="correctness",
                self_check="ran_and_missed", positive="yes", beyond="B", effective=True),
            row(2, sid="a", human_kind="new"),
            row(3, sid="b", human_kind="correct", corr_type="correctness",
                self_check="none", positive="yes", beyond="C", effective=True),
            row(4, sid="b", human_kind="correct", corr_type="correctness",
                self_check="none", positive="no", beyond="A", effective=False)]
    metrics = ag.build_metrics(rows, CFG, episodes=[{}] * 4)
    assert metrics["A"]["counts"] == {"ran_and_missed": 1, "ran": 0, "none": 2}
    assert metrics["raw"]["A_library_n"] == 3        # 相加，不是「50% 和 100% 的平均」
    assert metrics["raw"]["A_rates"]["acceptance_rate"] == 66.7
    assert metrics["B"] is None                       # 没有 B 条目时如实留空


def test_by_session_and_cohort_calibration():
    rows = [row(1, sid="a", category="direction", score=2),
            row(2, sid="a", category="tradeoff", score=2),
            row(3, sid="b", category="direction", score=0),
            row(4, sid="b", category="tradeoff", score=0)]
    groups = {}
    for item in rows:
        groups.setdefault(item["sid"], []).append(item)
    per_session = {sid: ag.build_metrics(group, CFG) for sid, group in groups.items()}
    cohort = ag.cohort_thresholds(per_session)
    assert cohort == {"dr_threshold": 2.0, "an_threshold": 0.0, "calibrated_on": 2,
                      "method": "median"}
    calibrated = ag.b_type_doc({"direction": 0.0, "tradeoff": 0.0, "modeling": 0.0,
                                "verification": 0.0}, CFG, cohort, 2)
    assert calibrated["Dr_threshold"] == 2.0 and calibrated["key"] == "Dr-An-"


def test_csv_and_jsonl_inputs(tmp_path):
    csv_path = tmp_path / "labels.csv"
    csv_path.write_text("sid,seq,human_kind,corr_type,self_check\n"
                        "s1,1,correct,verification,ran_and_missed\n", encoding="utf-8")
    jsonl_path = tmp_path / "labels.jsonl"
    jsonl_path.write_text(json.dumps({"sid": "s1", "seq": 2, "human_kind": "correct",
                                      "corr_type": "correctness", "self_check": "none"}) + "\n",
                          encoding="utf-8")
    rows = ag.load_rows(csv_path) + ag.load_rows(jsonl_path)
    assert ag.build_metrics(rows, CFG)["A"]["counts"] == {"ran_and_missed": 1, "ran": 0, "none": 1}


def test_end_to_end_pipeline(tmp_path):
    """会话 -> episodes -> 标注 -> metrics -> label，全链路跑通。"""
    session = tmp_path / "s1.jsonl"
    records = []
    for i, (prompt, tool) in enumerate([("加个登录页", None), ("测试没过，修一下", "pytest -q"),
                                        ("把这个断言改掉", "pytest -q"), ("可以了", None)]):
        records.append({"type": "user", "uuid": f"u{i}", "promptId": f"p{i}",
                        "timestamp": f"2026-12-01T00:0{i}:00Z", "cwd": "/w", "version": "2.1.263",
                        "message": {"role": "user", "content": prompt}})
        blocks = [{"type": "text", "text": f"回答{i}"}]
        if tool:
            blocks.append({"type": "tool_use", "id": f"c{i}", "name": "Bash",
                           "input": {"command": tool}})
        records.append({"type": "assistant", "uuid": f"a{i}", "promptId": f"p{i}",
                        "timestamp": f"2026-12-01T00:0{i}:30Z", "cwd": "/w", "version": "2.1.263",
                        "message": {"role": "assistant", "model": "m1", "content": blocks}})
    session.write_text("\n".join(json.dumps(r, ensure_ascii=False) for r in records) + "\n",
                       encoding="utf-8")

    episodes_path = tmp_path / "episodes.json"
    subprocess.run([sys.executable, str(REPO / "scripts" / "export_claude_code.py"),
                    str(session), "-o", str(episodes_path)], check=True,
                   capture_output=True)
    episodes = json.loads(episodes_path.read_text(encoding="utf-8"))
    assert [e["user"] for e in episodes] == ["加个登录页", "测试没过，修一下", "把这个断言改掉", "可以了"]

    labels = [
        {"sid": "s1", "seq": episodes[0]["seq"], "human_kind": "new", "loop_mode": "technician"},
        {"sid": "s1", "seq": episodes[1]["seq"], "human_kind": "correct", "corr_type": "verification",
         "self_check": "ran_and_missed", "positive": "yes", "beyond": "B", "effective": True,
         "detail_level": "local", "evidence": "artifact", "loop_mode": "inspector",
         "category": "verification", "score": 2, "confidence": "high"},
        {"sid": "s1", "seq": episodes[2]["seq"], "human_kind": "correct", "corr_type": "correctness",
         "self_check": "ran", "positive": "yes", "beyond": "B", "effective": True,
         "detail_level": "item", "evidence": "artifact+criterion", "loop_mode": "inspector"},
        {"sid": "s1", "seq": episodes[3]["seq"], "human_kind": "accept", "detail_level": "outcome",
         "evidence": "none", "loop_mode": "inspector"},
    ]
    labels_path = tmp_path / "labels.json"
    labels_path.write_text(json.dumps(labels, ensure_ascii=False), encoding="utf-8")
    metrics_path = tmp_path / "metrics.json"
    subprocess.run([sys.executable, str(REPO / "scripts" / "aggregate_labels.py"),
                    str(labels_path), "--episodes", str(episodes_path),
                    "-o", str(metrics_path)], check=True, capture_output=True)
    metrics = json.loads(metrics_path.read_text(encoding="utf-8"))
    assert metrics["A"]["counts"] == {"ran_and_missed": 1, "ran": 1, "none": 0}
    assert metrics["raw"]["denominators"]["correction_rate"] == 50.0

    result = subprocess.run([sys.executable, str(REPO / "scripts" / "type_label.py"),
                                str(metrics_path)], check=True, capture_output=True, text=True,
                               encoding="utf-8")
    label = json.loads(result.stdout)
    assert label["character"]                       # A1×inspector 或 A12×inspector
    assert label["label"] == label["character"]     # A-style 未定 -> 不加风格词
    assert label["provisional"] is True             # 小样本要如实标出


def test_labels_that_match_no_episode_are_reported(tmp_path):
    """seq 抄错的标注行会悄悄进分子，必须报出来而不是静默吞掉。"""
    episodes = [{"sid": "s1", "seq": 10}, {"sid": "s1", "seq": 20}]
    rows = [row(10, sid="s1", human_kind="correct", corr_type="correctness",
                self_check="none", positive="yes", beyond="C", effective=True),
            row(999, sid="s1", human_kind="correct", corr_type="correctness",
                self_check="ran", positive="yes", beyond="B", effective=True)]
    den = ag.denominators(rows, episodes)
    assert den["unmatched_labels"] == 1
    assert den["unmatched_samples"] == [{"sid": "s1", "seq": 999}]
    # 没给 episodes（或 episode 自身没有 id）时不要误报
    assert ag.denominators(rows, None)["unmatched_labels"] == 0
    assert ag.denominators(rows, [{}])["unmatched_labels"] == 0


def test_negative_unlabeled_is_clamped_and_explained():
    """标注比 episode 多（episodes 过期或会话被清理）时，不能出「未标注 -N」。"""
    rows = [row(1, human_kind="new"), row(2, human_kind="new"), row(3, human_kind="new")]
    den = ag.denominators(rows, episodes=[{}])
    assert den["unlabeled"] == 0
    assert den["labels_beyond_episodes"] == 2


def test_labels_without_episode_are_dropped_by_default(tmp_path):
    """会话被 harness 清理后，它的标注不能继续污染分子。"""
    labels = tmp_path / "labels.json"
    labels.write_text(json.dumps([
        {"sid": "gone", "seq": 1, "human_kind": "correct", "corr_type": "correctness",
         "self_check": "ran_and_missed", "positive": "yes", "beyond": "B", "effective": True},
        {"sid": "here", "seq": 1, "human_kind": "correct", "corr_type": "correctness",
         "self_check": "none", "positive": "yes", "beyond": "C", "effective": True},
    ], ensure_ascii=False), encoding="utf-8")
    episodes = tmp_path / "episodes.json"
    episodes.write_text(json.dumps([{"sid": "here", "seq": 1}]), encoding="utf-8")

    def run(*extra):
        out = tmp_path / "metrics.json"
        result = subprocess.run([sys.executable, str(REPO / "scripts" / "aggregate_labels.py"),
                                 str(labels), "--episodes", str(episodes), "-o", str(out), *extra],
                                    check=True, capture_output=True, text=True,
                                    encoding="utf-8")
        return result, json.loads(out.read_text(encoding="utf-8"))

    result, metrics = run()
    assert "丢弃 1 条对不上 episode 的标注" in result.stderr
    assert metrics["A"]["counts"] == {"ran_and_missed": 0, "ran": 0, "none": 1}   # gone 那条不进分子
    assert metrics["raw"]["denominators"]["unmatched_labels"] == 1

    _, kept = run("--keep-unmatched")
    assert kept["A"]["counts"] == {"ran_and_missed": 1, "ran": 0, "none": 1}
    assert kept["raw"]["denominators"]["labels_beyond_episodes"] == 1
