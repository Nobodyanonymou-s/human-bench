#!/usr/bin/env python3
"""Export DeepSeek Harness (DSH) sessions into human-bench episodes.

DSH keeps one zstd-compressed JSONL per session at
`~/.dsh/sessions/<workspace>/session-<id>/session.v4.jsonl.zstd`, sorted by
`seq`, one `{type, seq, time, data}` object per line.

Only real human input becomes an episode: a `user/message` whose
`data.source.kind` is anything other than `"user"` (node-memory,
agent-instructions, runtime-context, skill-catalog, time-context, …) is an
injection — counted, never used as the denominator.

Turns come from `turn/start` / `turn/end`, so the scheduled memory jobs that
rewrite the tail of a session cannot masquerade as the answer the human saw.

`export_claude_code.py` produces the same episode fields for Claude Code; swap
the adapter, keep the analysis. Details: `references/harness/dsh.md`.

Usage:
  python scripts/export_dsh.py session.v4.jsonl.zstd -o episodes.json
  python scripts/export_dsh.py ~/.dsh/sessions/<workspace> --inventory
"""
from __future__ import annotations

import argparse
import io
import json
import sys
from collections import Counter
from datetime import datetime
from pathlib import Path

ZSTD_MAGIC = b"\x28\xb5\x2f\xfd"

# 这些 source.kind 都是注入，不是人说的话（method.md §1.4）
INJECT_SOURCES = {
    "node-memory", "agent-instructions", "runtime-context", "skill-catalog",
    "time-context", "schedule", "system", "tool", "memory",
}


# ---------------------------------------------------------------- 读取

def open_text(path: Path):
    """Open a session file as text, decompressing .zstd when needed."""
    fh = open(path, "rb")
    head = fh.read(4)
    fh.seek(0)
    if head == ZSTD_MAGIC:
        try:
            import zstandard as zstd
        except ImportError as exc:  # 只有 DSH 的压缩会话才需要这个依赖
            raise SystemExit("读 DSH 会话需要 zstandard：pip install zstandard") from exc
        return io.TextIOWrapper(zstd.ZstdDecompressor().stream_reader(fh), encoding="utf-8")
    return io.TextIOWrapper(fh, encoding="utf-8")


def iter_records(path: Path):
    with open_text(path) as fh:
        for lineno, line in enumerate(fh):
            line = line.strip()
            if not line:
                continue
            try:
                yield lineno, json.loads(line)
            except json.JSONDecodeError:
                yield lineno, None


def clip(text, limit):
    if text is None:
        return None
    text = str(text)
    if limit and len(text) > limit:
        return f"{text[:limit]}…[截断 {len(text) - limit} 字]"
    return text


def block_text(content):
    """Join the text blocks of a DSH content array."""
    if isinstance(content, str):
        return content
    if not isinstance(content, list):
        return ""
    return "".join(b.get("text", "") for b in content
                   if isinstance(b, dict) and b.get("type") == "text")


def result_text(data, limit):
    """Best-effort tool/result payload; DSH 的结果字段没有统一形态。"""
    if not isinstance(data, dict):
        return clip(data, limit)
    message = data.get("message")
    if isinstance(message, dict):
        text = block_text(message.get("content"))
        if text.strip():
            return clip(text.strip(), limit)
    for key in ("output", "result", "content", "text", "stdout", "stderr", "summary"):
        value = data.get(key)
        if isinstance(value, str) and value.strip():
            return clip(value.strip(), limit)
        if isinstance(value, list) and value:
            text = block_text(value)
            if text.strip():
                return clip(text.strip(), limit)
    return clip(json.dumps(data, ensure_ascii=False), limit) if data else None


def session_names(path: Path):
    """Return (session_id, workspace).

    The documented layout is `~/.dsh/sessions/<workspace>/session-<id>/session.v4.jsonl.zstd`,
    so the parent directory is what identifies a session — the file name is the
    same everywhere. Falls back to the file name for loose exports.
    """
    parent = path.parent
    if parent.name.startswith("session"):
        return parent.name, parent.parent.name
    name = path.name
    for suffix in (".jsonl.zstd", ".jsonl"):
        if name.endswith(suffix):
            name = name[: -len(suffix)]
            break
    return name, parent.name


# ---------------------------------------------------------------- 单会话

def load_session(path: Path, opts) -> dict:
    stats = Counter()
    sources = Counter()
    turns = {}
    order = []
    cur = None
    first_ts = last_ts = None

    for lineno, rec in iter_records(path):
        if rec is None:
            stats["bad_lines"] += 1
            continue
        rtype = rec.get("type")
        data = rec.get("data") or {}
        stats["records"] += 1
        ts = rec.get("time")
        if ts:
            first_ts = ts if first_ts is None or ts < first_ts else first_ts
            last_ts = ts if last_ts is None or ts > last_ts else last_ts

        if rtype == "turn/start":
            cur = data.get("turn")
            if cur not in turns:
                turns[cur] = {"turn": cur, "user": [], "assistant": [], "tools": [],
                              "user_seqs": [], "user_times": [], "injections": []}
                order.append(cur)
            stats["turns"] += 1
            continue
        if rtype == "turn/end":
            cur = None
            continue
        if cur is None:
            stats["records_outside_turn"] += 1
            continue

        turn = turns[cur]
        if rtype == "user/message":
            kind = (data.get("source") or {}).get("kind") or "unknown"
            sources[kind] += 1
            if kind != "user":
                turn["injections"].append({"seq": rec.get("seq"), "source": kind})
                continue
            text = block_text(data.get("content")).strip()
            if not text:
                stats["empty_user_messages"] += 1
                continue
            turn["user"].append(text)
            turn["user_seqs"].append(rec.get("seq"))
            turn["user_times"].append(ts)
            stats["human_inputs"] += 1
            stats["human_chars"] += len(text)
        elif rtype == "assistant/message":
            text = block_text((data.get("message") or {}).get("content")).strip()
            if text:
                turn["assistant"].append(text)
        elif rtype == "tool/call":
            raw_input = data.get("input")
            if raw_input is None:
                raw_input = data.get("args")
            if raw_input is None:
                raw_input = data.get("arguments")
            if isinstance(raw_input, str):
                try:
                    raw_input = json.loads(raw_input)
                except json.JSONDecodeError:
                    pass
            if isinstance(raw_input, str):
                input_text = raw_input
            else:
                input_text = json.dumps(raw_input or {}, ensure_ascii=False)
            turn["tools"].append({"name": data.get("name") or "unknown",
                                  "callId": data.get("callId"),
                                  "input": clip(input_text, opts.max_cmd),
                                  "result": None})
            stats["tool_calls"] += 1
        elif rtype == "tool/result":
            pending = [t for t in turn["tools"] if t["result"] is None]
            if pending:
                message = data.get("message") if isinstance(data.get("message"), dict) else {}
                call_id = message.get("toolCallId") or data.get("callId")
                target = next((t for t in pending if call_id and t.get("callId") == call_id), None)
                target = target or pending[-1]
                target["result"] = result_text(data, opts.max_result)
                stats["tool_results"] += 1
            else:
                stats["orphan_tool_results"] += 1
        elif rtype in ("approval/asked", "approval/decided"):
            stats["approvals"] += 1
        elif rtype in ("deliverables/presented", "workspace/changes"):
            stats["deliverables"] += 1

    human_turns = [turns[t] for t in order if turns[t]["user"]]
    session_id, workspace = session_names(path)
    episodes = build_episodes(human_turns, session_id, opts)
    return {
        "session": session_id,
        "file": str(path),
        "project": workspace,
        "start": first_ts,
        "end": last_ts,
        "bytes": path.stat().st_size,
        "counts": {
            "records": stats["records"],
            "bad_lines": stats["bad_lines"],
            "turns": stats["turns"],
            "records_outside_turn": stats["records_outside_turn"],
            "human_inputs": stats["human_inputs"],
            "human_chars": stats["human_chars"],
            "injections": sum(n for k, n in sources.items() if k != "user"),
            "injection_sources": dict((k, v) for k, v in sources.most_common() if k != "user"),
            "empty_user_messages": stats["empty_user_messages"],
            "tool_calls": stats["tool_calls"],
            "tool_results": stats["tool_results"],
            "orphan_tool_results": stats["orphan_tool_results"],
            "approvals": stats["approvals"],
            "deliverables": stats["deliverables"],
            "episodes": len(episodes),
        },
        "episodes": episodes,
    }


def build_episodes(human_turns, sid, opts):
    episodes = []
    for i, turn in enumerate(human_turns):
        prev = human_turns[i - 1] if i else None
        before = prev["assistant"] if prev else []
        after = turn["assistant"]
        if opts.agent_mode == "all":
            agent_before = "\n\n".join(before)
            agent_after = "\n\n".join(after)
        else:
            agent_before = before[-1] if before else ""   # method.md §1.3：只取同轮最终文本
            agent_after = after[-1] if after else ""
        episodes.append({
            "sid": sid,
            "seq": turn["user_seqs"][0],
            "time": turn["user_times"][0],
            "turn": i + 1,
            "user": clip("\n".join(turn["user"]), opts.max_text),
            "agent_before": clip(agent_before, opts.max_text),
            "tools": [t["name"] + (f": {t['input']}" if t["input"] else "")
                      for t in (prev["tools"] if prev else [])],
            "tool_evidence": None if opts.no_evidence else [
                {"name": t["name"], "input": t["input"], "result": t["result"]}
                for t in (prev["tools"] if prev else [])],
            "agent_after": clip(agent_after, opts.max_text),
            "tools_after": [t["name"] for t in turn["tools"]],
            "injections_before": len(prev["injections"]) if prev else 0,
            "chars": len("\n".join(turn["user"])),
        })
    return episodes


# ---------------------------------------------------------------- 多会话

def find_sessions(src_list):
    files = []
    for src in src_list:
        path = Path(src).expanduser()
        if path.is_dir():
            files.extend(sorted(path.glob("**/session*.jsonl*")))
        elif path.is_file():
            files.append(path)
    return [f for f in files if f.suffix in (".jsonl", ".zstd") or "jsonl" in f.name]


def format_inventory(inventory):
    head = (f"{'session':40} {'human':>5} {'inj':>5} {'tools':>5} {'eps':>4}  "
            f"{'start':17} {'dur':>9}")
    lines = [head, "-" * len(head)]
    for doc in inventory["detail"]:
        counts = doc["counts"]
        start, end = doc.get("start"), doc.get("end")
        dur = "-"
        try:
            if start and end:
                delta = datetime.fromisoformat(end.replace("Z", "+00:00")) - \
                    datetime.fromisoformat(start.replace("Z", "+00:00"))
                dur = f"{int(delta.total_seconds() // 60)}m{int(delta.total_seconds() % 60)}s"
        except ValueError:
            pass
        lines.append(f"{doc['session'][:40]:40} {counts['human_inputs']:5d} "
                     f"{counts['injections']:5d} {counts['tool_calls']:5d} "
                     f"{counts['episodes']:4d}  {(start or '')[:16]:17} {dur:>9}")
    totals = inventory["totals"]
    lines.append("-" * len(head))
    lines.append(f"{'TOTAL':40} {totals['human_inputs']:5d} {totals['injections']:5d} "
                 f"{totals['tool_calls']:5d} {totals['episodes']:4d}   sessions={len(inventory['detail'])}")
    return "\n".join(lines)


def main():
    parser = argparse.ArgumentParser(description=__doc__,
                                     formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("src", nargs="+", help="会话文件 / session 目录 / workspace 目录")
    parser.add_argument("-o", "--out", type=Path, help="episodes 输出（JSON 数组）；缺省打印到 stdout")
    parser.add_argument("--inventory", action="store_true", help="只输出会话清单")
    parser.add_argument("--json", action="store_true", help="清单用 JSON 打印")
    parser.add_argument("--agent-mode", choices=("final", "all"), default="final",
                        help="agent_before/after 取该 turn 的最后一段文本（默认）还是全部文本")
    parser.add_argument("--no-evidence", action="store_true", help="不带 tool_evidence")
    parser.add_argument("--max-text", type=int, default=4000, help="单段文本截断长度")
    parser.add_argument("--max-cmd", type=int, default=200, help="工具入参摘要截断长度")
    parser.add_argument("--max-result", type=int, default=300, help="工具结果摘要截断长度")
    args = parser.parse_args()

    files = find_sessions(args.src)
    if not files:
        print("没有找到会话文件；DSH 会话通常在 ~/.dsh/sessions/<workspace>/session-<id>/ 下。",
              file=sys.stderr)
        return 1

    docs = []
    for path in files:
        try:
            docs.append(load_session(path, args))
        except (OSError, ValueError) as exc:
            print(f"[跳过] {path}: {exc}", file=sys.stderr)

    totals = Counter()
    sources = Counter()
    for doc in docs:
        for key in ("records", "human_inputs", "injections", "tool_calls", "episodes"):
            totals[key] += doc["counts"].get(key, 0)
        sources.update(doc["counts"].get("injection_sources", {}))
    inventory = {"sessions": len(docs), "totals": dict(totals),
                 "injection_sources": dict(sources.most_common()), "detail": docs}

    if args.inventory:
        print(json.dumps(inventory, ensure_ascii=False, indent=2) if args.json
              else format_inventory(inventory))
        if not args.out:
            return 0

    episodes = [ep for doc in docs for ep in doc["episodes"]]
    if args.out:
        args.out.write_text(json.dumps(episodes, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        print(f"{len(docs)} sessions, {len(episodes)} episodes -> {args.out}", file=sys.stderr)
    else:
        json.dump(episodes, sys.stdout, ensure_ascii=False, indent=2)
        print(file=sys.stderr)
    return 0


if __name__ == "__main__":
    sys.exit(main())
