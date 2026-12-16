#!/usr/bin/env python3
"""Render the method.md §4 numeric report skeleton with every number filled in.

The script owns the deterministic half: 配置、整体原始指标、A 族各率与 N、B 族
n/均分/低置信、A-style、loop 分布、角色命名、逐会话附录. The narrative is left
to the agent — each slot lists the questions to answer, and the answers have to
come from the typing result plus the numbers right above it.

Final report layout follows references/report-format.md (type card first, charts,
one-sentence conclusion last); this script's output is the numeric ledger to draw
those paragraphs and charts from.

Usage:
  python scripts/report.py metrics.json --inventory inventory.json -o report.md
"""
from __future__ import annotations

import argparse
import json
import sys
from datetime import datetime, timezone
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))

import type_label  # noqa: E402

DEFAULT_CONFIG = HERE.parent / "data" / "type-config.json"
DEFAULT_CHARACTERS = HERE.parent / "data" / "characters.json"

DASH = "—"


def load_json(path):
    with open(path, encoding="utf-8-sig") as f:
        return json.load(f)


def pct(num, den):
    return f"{100.0 * num / den:.1f}%" if den else DASH


def rate(label, num, den, note=""):
    """每个率都带分子分母，避免报告里出现没有 N 的百分比。"""
    body = f"- {label} = **{pct(num, den)}**（{num} / {den}）" if den else f"- {label} = **{DASH}**（分母为 0）"
    return f"{body}　{note}" if note else body


def join(values, fallback="unknown"):
    values = [v for v in values if v]
    return "、".join(str(v) for v in values) if values else fallback


def dist(mapping, limit=8):
    """`{a: 1, b: 2}` -> `a 1、b 2`；超过 limit 只列前几项并注明总数。"""
    if not mapping:
        return DASH
    items = list(mapping.items())[:limit]
    more = len(mapping) - limit
    text = "、".join(f"{k} {v}" for k, v in items)
    return text + (f"…（共 {len(mapping)} 项）" if more > 0 else "")


# ------------------------------------------------------------------ 报告各节

def render_header(metrics, inventory, label):
    totals = (inventory or {}).get("totals", {})
    den = metrics.get("raw", {}).get("denominators", {})
    detail = (inventory or {}).get("detail", []) if inventory else []
    lines = ["# 会话评测报告", ""]
    lines.append(f"- 生成时间：{datetime.now(timezone.utc).strftime('%Y-%m-%d %H:%M UTC')}"
                 "（数字由 `scripts/report.py` 填充，不要手改）")
    lines.append(f"- **本次标注覆盖**：{metrics.get('raw', {}).get('sessions') or DASH} 个会话 / "
                 f"{den.get('human_inputs') or DASH} 条真人输入"
                 f"（已标注 {den.get('labeled') or DASH}，"
                 f"未标注 {den.get('unlabeled') if den.get('unlabeled') is not None else DASH}）"
                 " ← 下面所有指标都只算这个范围")
    if den.get("labels_beyond_episodes"):
        lines.append(f"- ⚠ 标注比 episode 多 {den['labels_beyond_episodes']} 条：episodes 文件比 labels 旧，"
                     f"或源会话已被 harness 清理（Claude Code 默认保留 30 天）。"
                     f"这些标注已从本次指标中剔除。")
    if detail:
        inv_sessions = inventory.get("sessions")
        inv_inputs = totals.get("human_inputs")
        if inv_inputs != den.get("human_inputs"):
            lines.append(f"- ⚠ 清单里有 {inv_sessions} 个会话 / {inv_inputs} 条真人输入，"
                         f"与标注覆盖不一致：**未标注的会话不进本次任何指标**，"
                         f"要么补标，要么在结论里写明范围。")
        versions = join(sorted({v for s in detail for v in s.get("version", [])}))
        models = join(sorted({m for s in detail for m in s.get("models", []) if m != "<synthetic>"}))
        efforts = join(sorted({e for s in detail for e in s.get("effort", [])}))
        perms = join(sorted({p for s in detail for p in s.get("permission_mode", [])}))
        modes = join(sorted({m for s in detail for m in s.get("mode", [])}))
        cwds = sorted({c for s in detail for c in s.get("cwd", [])})
        branches = join(sorted({b for s in detail for b in s.get("git_branch", [])}))
        entry = join(sorted({e for s in detail for e in s.get("entrypoint", [])}))
        tools = {}
        for s in detail:
            for name, n in (s.get("counts", {}).get("tool_names") or {}).items():
                tools[name] = tools.get(name, 0) + n
        tools = dict(sorted(tools.items(), key=lambda kv: -kv[1]))
        start = min((s["start"] for s in detail if s.get("start")), default=None)
        end = max((s["end"] for s in detail if s.get("end")), default=None)
        lines.append(f"- Harness：Claude Code {versions}（entrypoint={entry}）")
        lines.append(f"- 模型 / 参数：{models}；effort={efforts}；permission-mode={perms}；mode={modes}")
        lines.append(f"- 工具：{dist(tools, limit=8)}")
        lines.append(f"- 工作目录：{'、'.join(cwds[:3])}"
                     f"{' 等 ' + str(len(cwds)) + ' 个' if len(cwds) > 3 else ''}（分支 {branches}）")
        lines.append(f"- 采样窗口（清单）：{(start or DASH)[:10]} → {(end or DASH)[:10]}")
        lines.append(f"- 上下文注入 / 技能 / 沙箱：注入见下一节；其余 unknown")
    else:
        lines.append("- Harness / 模型 / 工具 / 工作目录：unknown（没传 `--inventory`）")
    lines.append(f"- 事件与调用（清单）：records {totals.get('records', DASH)} / tool calls "
                 f"{totals.get('tool_calls', DASH)} / tool results {totals.get('tool_results', DASH)}")
    return lines


def render_overall(metrics, inventory):
    raw = metrics.get("raw", {})
    a = raw.get("A", {})
    counts = a.get("counts", {})
    n = a.get("n", 0)
    b = metrics.get("B_detail") or {}
    style = metrics.get("A_style")
    loop = metrics.get("loop")
    totals = (inventory or {}).get("totals", {})
    reasons = (inventory or {}).get("injection_reasons", {})
    den = raw.get("denominators", {})
    lines = ["", "## 整体原始指标（先写，不是逐会话平均）", ""]
    if totals:
        lines.append(f"- 清单口径：会话数 {inventory.get('sessions')} / 真人输入 "
                     f"{totals.get('human_inputs', DASH)} / 注入 {totals.get('injections', DASH)}"
                     f" / events {totals.get('records', DASH)} / tool calls "
                     f"{totals.get('tool_calls', DASH)}")
    lines.append(f"- 标注口径（下面所有指标的分子分母）：会话 {raw.get('sessions') or DASH} / "
                 f"真人输入 {den.get('human_inputs') or DASH} / 已标注 {den.get('labeled', 0)}")
    if totals and totals.get("human_inputs") != den.get("human_inputs"):
        lines.append(f"- ⚠ 两个口径不一致：注入与 events 是清单全量，A/B/loop 只算已标注的部分。")
    if den.get("unmatched_labels"):
        lines.append(f"- ⚠ {den['unmatched_labels']} 条标注对不上任何 episode"
                     f"（{den.get('unmatched_samples')}）：这些行**照样进了分子**，"
                     f"要么改 seq，要么删掉重算。")
    lines.append(f"- 注入构成：{dist(reasons)}")
    if n:
        shares = {k: pct(v, n) for k, v in counts.items()}
        lines.append(f"- A：A 库 n={n}（另有 {a.get('excluded_style', 0)} 条 style 不计收益）；"
                     f"self_check "
                     + "、".join(f"{k} {counts[k]}（{shares[k]}）" for k in counts))
        lines.append(f"- A（续）：实现验收 {raw.get('A_rates', {}).get('acceptance_rate', DASH)}%；"
                     f"beyond {dist(a.get('beyond'))}；corr_type {dist(a.get('corr_types'))}")
    else:
        lines.append("- A：A 库为空（没有入库纠正，A 型与角色都不出）")
    if b:
        means = b.get("means", {})
        lines.append(f"- B：{b['n']} 条；"
                     + "、".join(f"{k} {means.get(k, DASH)}" for k in ("direction", "modeling", "tradeoff", "verification"))
                     + f"；Dr {b.get('Dr/An', {}).get('Dr')} / An {b.get('Dr/An', {}).get('An')}"
                     + f"（阈值 {b.get('Dr/An', {}).get('Dr_threshold')} / {b.get('Dr/An', {}).get('An_threshold')}）；"
                     f"低置信 {b.get('low_confidence', 0)} 条")
    else:
        lines.append("- B：没有条目（未标或全部不入表）")
    if style:
        lines.append(f"- A-style：feedback n={style.get('n')}；detail_level {dist(style.get('detail_levels'))}；"
                     f"evidence {dist(style.get('evidence'))}；fine_score={style.get('fine_score')}"
                     f"（evidence_rate={style.get('evidence_rate')}）→ {style.get('style')}")
    else:
        lines.append("- A-style：未计算")
    if loop:
        note = ""
        unlabeled = den.get("unlabeled")
        if loop.get("weighting") == "per_row" and unlabeled:
            note = f"；⚠ 只有已标注的 episode 计票，{unlabeled} 条未标注没进分布"
        lines.append(f"- loop：{dist(loop.get('shares'))}；主导 **{loop.get('mode')}**，"
                     f"{'过半' if loop.get('majority') else '未过半（mixed）'}；"
                     f"权重 {loop.get('weighting', 'per_row')}{note}")
    else:
        lines.append("- loop：缺失（没有 loop 就没有主型角色）")
    return lines


def render_track_a(metrics):
    raw = metrics.get("raw", {})
    den = raw.get("denominators", {})
    a = raw.get("A", {})
    r = raw.get("A_rates", {})
    n = raw.get("A_library_n", 0)
    corrections = den.get("corrections", 0)
    lines = ["", "## 轨道 A：纠正率族", ""]
    lines.append(f"- 会话数 {raw.get('sessions') or DASH} / 原始真人输入 {den.get('human_inputs') or DASH}"
                 f" / 过滤后可纠正输入 {den.get('correctable', 0)} / 候选纠正 {corrections}")
    lines.append(f"- human_kind 分布：{dist(den.get('human_kinds'))}（`new/correct/question/accept/constrain` 之外的不进分母）")
    lines.append("")
    lines.append(rate("纠正率", corrections, den.get("correctable", 0), "分母 = 可纠正输入"))
    lines.append(rate("实现验收率", r.get("positive", 0), n, "positive / A 库；只证明改完验收过"))
    lines.append(rate("有效纠正率", r.get("effective", 0), n, "有效 / A 库；是否真的改了目标、口径、计划或判断"))
    lines.append(rate("误纠率", r.get("reverted", 0), n, "被回退或被证明无收益"))
    beyond = a.get("beyond", {})
    lines.append(rate("超越率", int(beyond.get("B", 0)) + int(beyond.get("C", 0)), n, "beyond = B + C"))
    lines.append(rate("兜底率", int(beyond.get("A", 0)), n, "beyond = A（Agent 没查）"))
    lines.append(rate("固化率", r.get("codified", 0), n, "转成测试 / 规则 / 文档；要看后续 diff"))
    lines.append(f"- 拦截覆盖率 / 逃逸率：{DASH}（需要缺陷台账或发布记录，本次没有）")
    if not n:
        lines.append(f"- A 库为 0：候选纠正 {corrections} 条里没有带 `self_check` 的入库纠正，A 族各率不可算。")
    return lines


def render_track_b(metrics, inventory=None):
    b = metrics.get("B_detail")
    lines = ["", "## 轨道 B：Agent 评（难测项）", ""]
    if not b:
        lines.append(f"- {DASH}：没有 B 条目。要么没标，要么所有输入都没改变目标/口径/计划/判断。")
        return lines
    names = {"direction": "direction", "modeling": "modeling",
             "tradeoff": "tradeoff", "verification": "verification"}
    for key, label in names.items():
        row = (b.get("per_category") or {}).get(key, {})
        mean = b.get("means", {}).get(key)
        lines.append(f"- {label}：{row.get('n', 0)} 条，均分 {mean if mean is not None else DASH}，"
                     f"低置信 {row.get('low_confidence', 0)} 条")
    dran = b.get("Dr/An", {})
    lines.append(f"- 合并：n={b.get('n')}，Dr={dran.get('Dr')} / An={dran.get('An')} → "
                 f"**{dran.get('key')} {dran.get('adjective')}**"
                 f"（阈值 {dran.get('Dr_threshold')} / {dran.get('An_threshold')}，"
                 f"{'已按 cohort 校准' if metrics.get('cohort') else '未校准：单会话默认 2.0'}）")
    cohort = metrics.get("cohort") or {}
    if cohort and (not cohort.get("dr_threshold") or not cohort.get("an_threshold")):
        lines.append(f"- ⚠ 阈值退化为 0（多数会话没有 B 条目）：此时 `+ / -` 只表示"
                     f"「有没有条目」，不表示强弱，别拿这个象限当结论。")
    lines.append(f"- changed_plan：{dist(b.get('changed_plan'))}")
    review = metrics.get("review") or (inventory or {}).get("review")
    if review:
        who = review.get("reviewer") or "复核"
        lines.append(f"- {who}：抽 {review.get('sample_size')} 条，完全一致 "
                     f"{review.get('exact_agreement')}%、分级一致（含差一档）"
                     f"{review.get('graded_agreement')}%；分歧 "
                     f"{len(review.get('disagreements') or [])} 处"
                     + (f"（{review.get('note')}）" if review.get("note") else ""))
    else:
        lines.append(f"- 人工抽检：{DASH}（要人来做；建议抽 10–20% 或至少 10 条，记一致率）")
    return lines


def render_backfill(metrics):
    b = metrics.get("B_detail") or {}
    lines = ["", "## 之后回填", ""]
    outcomes = b.get("outcomes") or {}
    filled = sum(outcomes.values())
    lines.append(f"- 历史会话回溯：{filled} 条已填 outcome（{dist(outcomes) or '无'}）")
    lines.append(f"- 待回填（N 个月后）：{b.get('pending_outcome', 0)} 条（outcome 为空）")
    lines.append(f"- 方向命中率 / 被推翻率 / 中位存活天数 / 校准（Brier）：{DASH}"
                 f"（要等 outcome 回填或走 `method.md` §3.5 的回溯模式才能算）")
    return lines


def render_typing(label, metrics):
    lines = ["", "## 角色命名", ""]
    if not label.get("character"):
        lines.append(f"- **{DASH}**：A 计数为 0 或 loop 缺失，不出主型角色（原因："
                     f"{'、'.join(label.get('provisional_reasons') or ['A/loop 缺失'])}）")
        return lines
    lines.append(f"- **{label.get('label')}**：`{label.get('main_code')}`"
                 + (f" × `{label.get('subtype_code')}`" if label.get("subtype_code") else "")
                 + (f"（完整码 `{label.get('formal_code')}`）"
                    if label.get("formal_code") != label.get("main_code") else ""))
    lines.append(f"- 主型：{label['A'].get('adjective')} × {label.get('loop', {}).get('adjective')}；"
                 f"A 份额 {dist({k: v for k, v in (label['A'].get('shares') or {}).items() if v})}"
                 f"（n={label['A'].get('n')}，{label['A'].get('kind')}）")
    if label.get("style_word"):
        style = label.get("A_style") or {}
        lines.append(f"- 风格词：**{label['style_word']}** = {style.get('style')} × "
                     f"{label['B'].get('adjective')}（fine_score={style.get('fine_score')}，n={style.get('n')}）")
    else:
        lines.append(f"- 风格词：{DASH}（A-style 或 B 缺失时只出主型角色，不强行套 8 个词）")
    lines.append(f"- 一句话：{label.get('character_description')}")
    if label.get("provisional"):
        lines.append(f"- **provisional**：{'、'.join(label.get('provisional_reasons') or [])}，"
                     f"写报告时按「小样本 / 某段缺数据」标注，不要当成定论。")
    return lines


def render_analysis_slots(metrics, inventory=None):
    raw = metrics.get("raw", {})
    counts = raw.get("A", {}).get("counts", {})
    den = raw.get("denominators", {})
    totals = (inventory or {}).get("totals", {})
    injections = totals.get("injections")
    humans = totals.get("human_inputs")
    lines = ["", "## 分析说明", "",
             "> 以下由 Agent 填写：数字全部引用上文，不要重算；结论要指向具体格子（哪一格能证明、哪几格不能）。",
             "> 写完把「待填写」这几个字删掉。", ""]
    noise = (f"注入 {injections} 条 vs 真人输入 {humans} 条"
             f"（人话占 {pct(humans, (injections or 0) + (humans or 0))}）"
             if injections is not None and humans is not None else "注入与真人输入的比例")
    slots = [
        ("取数与过滤",
         [f"{noise} 说明分母可不可信；未标注 {den.get('unlabeled') if den.get('unlabeled') is not None else DASH} 条、"
          "跨天会话（`gap_hours`）怎么处理。",
          "被剔除的注入类型里，有没有本该算人话的（排队消息、技能命令）；`session_only` 是否为 0。"]),
        ("轨道 A：纠正落在哪",
         [f"self_check 分布（{dist(counts)}）说明什么；`ran_and_missed` 有几条、证据是什么。",
          "实现验收率与有效纠正率的差距（`method.md` 2026-12-14 补注：同一批纠正 94.4% vs 50.0%）怎么解释。",
          "纠正率高不等于人强：任务规格不清或 Agent 偏弱都会抬高它，这里更像哪种。"]),
        ("轨道 B：决策记录质量",
         ["Dr/An 落在哪个象限、阈值是否校准；哪一类条目最少、低置信有几条。",
          "B 评的是「决策记录质量」，不是「方向最终对不对」——outcome 回填前能说什么、不能说什么。"]),
        ("角色命名与边界",
         ["这个角色名的依据（A 份额 + loop 主模式 + 风格词），以及它的边界：不是人格判断、不是能力排名。",
          "整体结果与逐会话附表的差异（哪条会话在拉偏整体），能不能合成一个总角色。"]),
    ]
    for i, (title, asks) in enumerate(slots, 1):
        lines.append(f"### {i}. {title}")
        lines.append("")
        lines.append("> 待填写：")
        for ask in asks:
            lines.append(f"> - {ask}")
        lines.append("")
    return lines


def render_sessions(metrics, cfg, characters):
    sessions = metrics.get("sessions")
    lines = ["", "## 逐会话附录（只作附注，不作整体结论）", ""]
    if not sessions:
        lines.append("没有逐会话数据：聚合时加 `--by-session`（需要 cohort 阈值再加 `--cohort median`）。")
        return lines
    lines.append("| 会话 | 真人输入 | A 库 | A 型 | B n | Dr/An | A-style | loop | 角色名 |")
    lines.append("|---|---|---|---|---|---|---|---|---|")
    for sid, doc in sessions.items():
        label = type_label.compute(doc, cfg, characters)
        raw = doc.get("raw", {})
        den = raw.get("denominators", {})
        b = doc.get("B_detail") or {}
        style = doc.get("A_style") or {}
        loop = doc.get("loop") or {}
        lines.append(
            f"| `{sid[:8]}` | {den.get('human_inputs', DASH)} | {raw.get('A_library_n', 0)} | "
            f"{label.get('A', {}).get('code', DASH) if label.get('A') else DASH} | "
            f"{b.get('n', DASH)} | {b.get('Dr/An', {}).get('key', DASH)} | "
            f"{style.get('style') or DASH} | {loop.get('mode', DASH)} | "
            f"{label.get('label') or DASH}{'（小样本）' if label.get('provisional') else ''} |")
    lines.append("")
    lines.append("整体 label 在上一节；这张表只用来看哪条会话在拉偏整体，不要逐行当结论。")
    return lines


# ------------------------------------------------------------------ main

def render(metrics, inventory=None, cfg=None, characters=None):
    cfg = cfg or load_json(DEFAULT_CONFIG)
    characters = characters or load_json(DEFAULT_CHARACTERS)
    label = type_label.compute(metrics, cfg, characters)
    lines = []
    lines += render_header(metrics, inventory, label)
    lines += render_overall(metrics, inventory)
    lines += render_track_a(metrics)
    lines += render_track_b(metrics, inventory)
    lines += render_backfill(metrics)
    lines += render_typing(label, metrics)
    lines += render_analysis_slots(metrics, inventory)
    lines += render_sessions(metrics, cfg, characters)
    lines += ["", "---", "数字部分由 `scripts/report.py` 从 metrics.json / inventory.json 生成；"
              "改数字请重跑脚本，不要手改。分析说明由 Agent 填写。", ""]
    return "\n".join(lines)


def main():
    parser = argparse.ArgumentParser(description=__doc__,
                                     formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("metrics", help="aggregate_labels.py 的输出")
    parser.add_argument("--inventory", type=Path, help="export_claude_code.py --inventory --json 的输出")
    parser.add_argument("--config", type=Path, default=DEFAULT_CONFIG)
    parser.add_argument("--characters", type=Path, default=DEFAULT_CHARACTERS)
    parser.add_argument("--review", type=Path,
                        help="sample_review.py --score-out 的汇总，用来填人工抽检一行")
    parser.add_argument("-o", "--out", type=Path, help="输出路径；缺省打印到 stdout")
    args = parser.parse_args()

    metrics = load_json(args.metrics)
    inventory = load_json(args.inventory) if args.inventory else None
    if args.review:
        metrics["review"] = load_json(args.review)
    text = render(metrics, inventory, load_json(args.config), load_json(args.characters))
    if args.out:
        args.out.write_text(text, encoding="utf-8")
        print(f"report -> {args.out}", file=sys.stderr)
        slots = text.count("> 待填写：")
        print(f"  已填数字；留 {slots} 处分析说明给 Agent。", file=sys.stderr)
    else:
        print(text)
    return 0


if __name__ == "__main__":
    sys.exit(main())
