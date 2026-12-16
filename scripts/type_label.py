#!/usr/bin/env python3
"""Compute the A/B/loop type and the fixed A×loop character label.

Main type: A (6) × loop (6) -> character from data/characters.json.
Subtype: A-style (coarse/fine) × B (4) -> one of 8 style words from config.
Final label: style word + main character (or main character alone when the
A-style/B subtype is unavailable).
"""
from __future__ import annotations

import argparse
import json
from pathlib import Path

HERE = Path(__file__).resolve().parent
DEFAULT_CONFIG = HERE.parent / "data" / "type-config.json"
DEFAULT_CHARACTERS = HERE.parent / "data" / "characters.json"


def load_json(path):
    with open(path, encoding="utf-8-sig") as f:
        return json.load(f)


def a_counts(metrics, cfg):
    a = metrics.get("A", {})
    raw = a.get("counts", a) if isinstance(a, dict) else {}
    return {code: raw.get(code, raw.get(name, 0)) for code, name in cfg["A"]["categories"].items()}


def b_means(metrics, cfg):
    b = metrics.get("B", {})
    raw = b.get("means", b) if isinstance(b, dict) else {}
    return {code: raw.get(code, raw.get(field, cfg["B"].get("missing_category", 0.0)))
            for code, field in cfg["B"]["categories"].items()}


def a_type(counts, cfg):
    total = sum(counts.values())
    if total <= 0:
        return None
    shares = {code: 100.0 * n / total for code, n in counts.items()}
    top = max(shares, key=shares.get)
    if shares[top] > cfg["A"]["single_threshold"]:
        code, kind = top, "single"
    else:
        top2 = sorted(shares, key=shares.get, reverse=True)[:2]
        code = "".join(sorted(top2))
        pair_share = sum(shares[c] for c in top2)
        kind = "joint" if pair_share > cfg["A"]["joint_threshold"] else "weak"
    return {
        "code": "A" + code,
        "kind": kind,
        "style": cfg["A"]["styles"].get(code, code),
        "adjective": cfg["A"].get("adjectives", {}).get(code),
        "shares": {("A" + k): round(v, 2) for k, v in shares.items()},
        "n": total,
    }


def b_type(means, cfg, cohort=None, n=None):
    pairs = cfg["B"]["pairs"]
    dr = sum(means.get(c, 0.0) for c in pairs["Dr"])
    an = sum(means.get(c, 0.0) for c in pairs["An"])
    threshold = cfg["B"].get("threshold", 2.0)
    dr_threshold = (cohort or {}).get("dr_threshold", threshold)
    an_threshold = (cohort or {}).get("an_threshold", threshold)
    rule = cfg["B"].get("high_rule", ">")

    def high(value, limit):
        return value > limit if rule == ">" else value >= limit

    key = f"Dr{'+' if high(dr, dr_threshold) else '-'}An{'+' if high(an, an_threshold) else '-'}"
    return {
        "key": key,
        "adjective": cfg["B"].get("adjectives", {}).get(key),
        "Dr": round(dr, 2),
        "An": round(an, 2),
        "Dr_threshold": dr_threshold,
        "An_threshold": an_threshold,
        "means": {k: round(v, 2) for k, v in means.items()},
        "n": n,
    }


def b_present(metrics):
    b = metrics.get("B")
    if not isinstance(b, dict):
        return False
    return any(k in b for k in ("n", "means")) or any(k in b for k in ("D", "M", "T", "V"))


def loop_info(metrics, cfg):
    loop = metrics.get("loop") or {}
    if not isinstance(loop, dict):
        return None
    mode = loop.get("mode")
    if not mode and isinstance(loop.get("shares"), dict) and loop["shares"]:
        mode = max(loop["shares"], key=loop["shares"].get)
    if not mode:
        return None
    info = cfg.get("loop", {}).get("modes", {}).get(mode, {"name": mode, "alias": mode})
    return {"mode": mode, "name": info.get("name", mode), "alias": info.get("alias", mode),
            "short": info.get("short", info.get("name", mode)),
            "adjective": info.get("adjective")}


def input_info(metrics, cfg):
    inp = metrics.get("input") or {}
    if not isinstance(inp, dict):
        return None
    family, tone = inp.get("family"), inp.get("tone")
    if not family and isinstance(inp.get("families"), dict) and inp["families"]:
        family = max(inp["families"], key=inp["families"].get)
    if not tone and isinstance(inp.get("tones"), dict) and inp["tones"]:
        tone = max(inp["tones"], key=inp["tones"].get)
    if not family and not tone:
        return None
    weather = inp.get("weather")
    weather_short = None
    adjective = None
    if family and tone:
        key = f"{family}|{tone}"
        if not weather:
            weather = cfg.get("input", {}).get("weather", {}).get(key)
        weather_short = cfg.get("input", {}).get("weather_short", {}).get(key)
        adjective = cfg.get("input", {}).get("adjectives", {}).get(key)
    return {"family": family, "tone": tone, "weather": weather, "short": weather_short,
            "adjective": adjective}


def health_info(metrics, cfg):
    health_raw = metrics.get("health")
    if not health_raw and isinstance(metrics.get("loop"), dict):
        health_raw = metrics["loop"].get("health")
    if not health_raw:
        return None
    hcfg = cfg.get("health", {})
    cats = hcfg.get("categories", {})
    health_key = health_raw if health_raw in cats else next(
        (k for k, v in cats.items() if v == health_raw), health_raw
    )
    return {
        "code": health_key,
        "name": cats.get(health_key, health_key),
        "adjective": hcfg.get("adjectives", {}).get(health_key),
    }


def a_style_info(metrics, cfg, a_style_doc=None):
    raw = a_style_doc if a_style_doc is not None else metrics.get("A_style")
    if raw is None and metrics.get("metric") == "A-style":
        raw = metrics
    if raw is None:
        return None
    if isinstance(raw, dict) and "overall" in raw:
        raw = raw["overall"]
    levels = cfg["A_style"]["levels"]
    reverse = {v: k for k, v in levels.items()}
    n = None
    fine_score = None
    evidence_rate = None
    if isinstance(raw, str):
        code = raw.strip()
        style = None
    elif isinstance(raw, dict):
        code = raw.get("style_code") or raw.get("code")
        style = raw.get("style")
        n = raw.get("n")
        fine_score = raw.get("fine_score")
        evidence_rate = raw.get("evidence_rate")
        if code is None and style:
            code = reverse.get(style)
        if code is None and raw.get("level"):
            code = raw["level"]
    else:
        return None
    if code in levels.values():
        code = reverse.get(code, code)
    if code is None:
        return None
    if style is None:
        style = levels.get(code, code)
    return {
        "style_code": code,
        "style": style,
        "n": n,
        "fine_score": fine_score,
        "evidence_rate": evidence_rate,
        "proxy": "L1",
    }


def style_word_for(cfg, a_style, b):
    if not a_style or not b:
        return None
    code = a_style.get("style_code")
    return cfg.get("A_style", {}).get("words", {}).get(code, {}).get(b["key"])


def compute(metrics, cfg, characters, a_style_doc=None):
    """Metrics document -> typing result (the same dict the CLI prints)."""
    a = a_type(a_counts(metrics, cfg), cfg)
    b = None
    b_n = None
    if b_present(metrics):
        b_section = metrics.get("B", {})
        b_n = b_section.get("n") if isinstance(b_section, dict) else None
        b = b_type(b_means(metrics, cfg), cfg, cohort=metrics.get("cohort"), n=b_n)
    loop = loop_info(metrics, cfg)
    a_style = a_style_info(metrics, cfg, a_style_doc)
    channel = input_info(metrics, cfg)
    health = health_info(metrics, cfg)

    min_a = cfg.get("min_counts", {}).get("A", 4)
    min_b = cfg.get("min_counts", {}).get("B", 4)
    min_style = cfg.get("min_counts", {}).get("A_style", 5)

    reasons = []
    if a is None:
        reasons.append("A 无计数")
    elif a["n"] < min_a:
        reasons.append("A 样本不足")
    if loop is None:
        reasons.append("缺 loop mode")
    if b is None:
        reasons.append("B 缺失")
    elif b_n is not None and b_n < min_b:
        reasons.append("B 样本不足")
    if a_style is None:
        reasons.append("A-style 未计算")
    else:
        if a_style.get("n") is not None and a_style["n"] < min_style:
            reasons.append("A-style 样本不足")
        if a_style.get("style_code") not in ("coarse", "fine"):
            reasons.append("A-style 未定")
    provisional = bool(reasons)

    character = None
    character_description = None
    if a and loop:
        entry = characters.get(a["code"], {}).get(loop["mode"])
        if entry:
            character = entry.get("name")
            character_description = entry.get("description")

    a_style_ready = bool(
        a_style
        and a_style.get("style_code") in ("coarse", "fine")
        and (a_style.get("n") is None or a_style["n"] >= min_style)
    )
    style_word = style_word_for(cfg, a_style, b) if a_style_ready and b else None
    if character and style_word:
        label = style_word + character
    elif character:
        label = character
    else:
        label = None

    main_code = f"{a['code']}×{loop['mode']}" if a and loop else None
    subtype_code = None
    if a_style_ready and b:
        subtype_code = f"{a_style['style_code']}×{b['key']}"
    formal_code = None
    if main_code and subtype_code:
        formal_code = f"{main_code}×{a_style['style_code']}×{b['key']}"
    elif main_code:
        formal_code = main_code

    result = {
        "label": label,
        "character": character,
        "character_source": "table" if character else None,
        "character_description": character_description,
        "main_code": main_code,
        "subtype_code": subtype_code,
        "formal_code": formal_code,
        "style_word": style_word,
        "provisional": provisional,
        "provisional_reasons": reasons,
        "A": a,
        "B": b,
        "A_style": a_style,
        "loop": loop,
        "input": channel,
        "health": health,
        "note": "主型 = A×loop，查 data/characters.json；风格词 = A-style×B，来自 A_style.words。input/health 不进入 label。",
    }
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("metrics")
    parser.add_argument("--config", type=Path, default=DEFAULT_CONFIG)
    parser.add_argument("--characters", type=Path, default=DEFAULT_CHARACTERS)
    parser.add_argument("--a-style-json", type=Path,
                        help="optional output of a_style.py; its overall result is used as A-style")
    args = parser.parse_args()

    cfg = load_json(args.config)
    characters = load_json(args.characters)
    a_style_doc = load_json(args.a_style_json) if args.a_style_json else None
    metrics = load_json(args.metrics)

    print(json.dumps(compute(metrics, cfg, characters, a_style_doc), ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
