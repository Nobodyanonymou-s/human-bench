#!/usr/bin/env python3
"""Export Claude Code session transcripts into human-bench episodes.

Claude Code keeps one JSONL file per session under
`~/.claude/projects/<cwd-slug>/<session-id>.jsonl`, plus
`<session-id>/subagents/agent-*.jsonl` for sidechain (subagent) transcripts.
This adapter maps those records onto the episode schema in
`references/method.md` §1 and keeps only real human input: tool results, meta
records, system reminders and slash-command plumbing are counted but never used
as the denominator.

Turn splitting uses `promptId` (one id per user submit), so an injected
message that triggers extra agent work (task notifications, slash commands)
never masquerades as the answer the human was actually looking at.

Examples:
  # every session of one project
  python scripts/export_claude_code.py ~/.claude/projects/-home-armstrong -o episodes.json

  # whole history, inventory only
  python scripts/export_claude_code.py --inventory --since 30d

  # one session, trimmed for the labelling prompt
  python scripts/export_claude_code.py <session>.jsonl --trim -o episodes.json
"""
from __future__ import annotations

import argparse
import glob as globmod
import io
import json
import os
import re
import sys
from collections import Counter
from datetime import datetime, timedelta, timezone
from pathlib import Path

# 记录以这些标签开头 = 注入，不是人说的话（method.md §1.2）
INJECT_TAGS = (
    "system-reminder",
    "command-name",
    "command-message",
    "command-args",
    "local-command-stdout",
    "local-command-caveat",
    "task-notification",
    "caveat",
    "persisted-output",
    "bash-input",
    "bash-stdout",
    "bash-stderr",
    "retrieval_status",
    "watch-mode",
    "plan-file",
    "user-prompt-submit-hook",
    "ide_selection",
    "ide_opened_file",
    "ide_diagnostics",
    "local-command-stderr",
)

# 纯 UI / 会话管理命令：没有协作内容，默认不算真人输入
UI_COMMANDS = {
    "add-dir", "agents", "bug", "clear", "compact", "config", "context", "copy",
    "cost", "count-lines", "doctor", "exit", "export", "fast", "help", "hooks",
    "install-github-app", "login", "logout", "mcp", "memory", "model", "pass",
    "permissions", "plugins", "privacy", "release-notes", "resume", "rewind",
    "sandbox", "settings", "skills", "status", "statusline", "tasks",
    "terminal-setup", "upgrade", "usage", "vim",
}

CMD_NAME_RE = re.compile(r"<command-name>\s*(.*?)\s*</command-name>", re.S)
CMD_ARGS_RE = re.compile(r"<command-args>(.*?)</command-args>", re.S)
LEADING_TAG_RE = re.compile(r"\s*<([a-zA-Z0-9_-]+)[\s>/]")
SYSTEM_REMINDER_RE = re.compile(r"<system-reminder>.*?</system-reminder>", re.S)
ZSTD_MAGIC = b"\x28\xb5\x2f\xfd"

TEST_VERBS = {"pytest", "py.test", "vitest", "jest", "tox", "nox", "ctest",
              "playwright", "cypress", "phpunit", "rspec", "unittest"}
BUILD_VERBS = {"make", "cmake", "tsc", "webpack", "rollup", "esbuild"}
LINT_VERBS = {"ruff", "flake8", "eslint", "prettier", "black", "isort", "mypy",
              "pyright", "pylint", "shellcheck", "hadolint", "actionlint",
              "golangci-lint", "clippy"}
SEGMENT_SPLIT_RE = re.compile(r"\s*(?:\|\||&&|\||;|\n)\s*")
ENV_PREFIX_RE = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*=")
QUOTED_RE = re.compile(r"'[^']*'|\"[^\"]*\"")

INPUT_KEYS = ("command", "file_path", "path", "pattern", "query", "url", "prompt",
              "subject", "description", "taskId", "task_id", "skill")

# 配置目录里不是会话的 jsonl
SKIP_FILES = {"history.jsonl"}


# ---------------------------------------------------------------- 读取

def open_text(path: Path):
    """Open a session file as text, decompressing zstd exports when needed."""
    fh = open(path, "rb")
    head = fh.read(4)
    fh.seek(0)
    if head == ZSTD_MAGIC:
        import zstandard as zstd  # 可选依赖：只有压缩导出才需要
        raw = zstd.ZstdDecompressor().stream_reader(fh)
        return io.TextIOWrapper(raw, encoding="utf-8")
    return io.TextIOWrapper(fh, encoding="utf-8")


def iter_records(path: Path):
    """Yield (lineno, record); bad lines are yielded as (lineno, None)."""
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


def parse_time(value):
    if not value or not isinstance(value, str):
        return None
    try:
        return datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        return None


def parse_since(spec):
    if not spec:
        return None
    spec = spec.strip()
    m = re.fullmatch(r"(\d+)\s*([smhdw])", spec)
    if m:
        n, unit = int(m.group(1)), m.group(2)
        delta = {"s": "seconds", "m": "minutes", "h": "hours", "d": "days", "w": "weeks"}[unit]
        return datetime.now(timezone.utc) - timedelta(**{delta: n})
    parsed = parse_time(spec)
    if parsed is None:
        raise argparse.ArgumentTypeError(f"看不懂 --since 的值：{spec}")
    return parsed if parsed.tzinfo else parsed.replace(tzinfo=timezone.utc)


# ---------------------------------------------------------------- 真人输入判定

def user_text(rec):
    """Return (text, block_kinds) for a `user` record."""
    msg = rec.get("message") or {}
    content = msg.get("content")
    kinds, texts = [], []
    if isinstance(content, str):
        kinds.append("str")
        texts.append(content)
    elif isinstance(content, list):
        for block in content:
            if not isinstance(block, dict):
                continue
            kind = block.get("type")
            kinds.append(kind)
            if kind == "text":
                texts.append(block.get("text") or "")
    return "\n".join(t for t in texts if t), kinds


def classify_user(rec, include_slash="auto"):
    """Decide whether a `user` record is a real human input.

    Returns (reason, text, kinds, extra). `reason` is None for human input,
    otherwise a short code for the inventory (tool_result / isMeta / ...).
    """
    text, kinds = user_text(rec)
    if rec.get("isSidechain"):
        return "sidechain", text, kinds, {}
    if rec.get("isMeta"):
        return "isMeta", text, kinds, {}
    if rec.get("isCompactSummary"):
        return "compact_summary", text, kinds, {}
    if "toolUseResult" in rec or "tool_result" in kinds:
        return "tool_result", text, kinds, {}

    tag = LEADING_TAG_RE.match(text)
    if tag:
        name = tag.group(1)
        if name != "command-name":
            # 已知注入标签；未知标签也保守当注入，reason 里可见便于复核
            return (name if name in INJECT_TAGS else f"tag:{name}"), text, kinds, {}
        command_match, args_match = CMD_NAME_RE.search(text), CMD_ARGS_RE.search(text)
        command = (command_match.group(1) if command_match else "").strip().lstrip("/")
        args = (args_match.group(1) if args_match else "").strip()
        extra = {"command": command, "args": args}
        if include_slash == "all" or (include_slash == "auto" and command not in UI_COMMANDS):
            # 技能命令（/review、/init…）是人下达的任务，算真人输入；UI 命令不算
            return None, f"/{command} {args}".strip(), kinds, extra
        return "slash_command", text, kinds, extra

    stripped = SYSTEM_REMINDER_RE.sub("", text).strip()
    if stripped:
        return None, stripped, kinds, {}
    if kinds and set(kinds) <= {"image", "document"}:
        return None, "[附件]", kinds, {}  # 只贴了图/文件，占位文本供标注引用
    return "empty", text, kinds, {}


# ---------------------------------------------------------------- 工具证据

def tool_input_summary(name, inp, limit):
    keys = ("description", "prompt") + INPUT_KEYS if name in ("Agent", "Task") else INPUT_KEYS
    for key in keys:
        if inp.get(key):
            value = inp[key]
            if not isinstance(value, str):
                value = json.dumps(value, ensure_ascii=False)
            return key, clip(value.strip(), limit)
    if inp:
        return "input", clip(json.dumps(inp, ensure_ascii=False), limit)
    return None, None


def command_segments(cmd):
    """Split a shell command into segments and drop env/prefix tokens.

    Quoted spans are masked first: a `grep -E 'a|pytest'` pattern is not a
    pytest invocation. This favours precision over recall — the hint is only a
    reading aid for the labeller, who still sees the raw command.
    """
    masked = QUOTED_RE.sub(" ", cmd or "")
    for seg in SEGMENT_SPLIT_RE.split(masked):
        toks = seg.strip().split()
        while toks and (ENV_PREFIX_RE.match(toks[0]) or toks[0] in ("sudo", "nohup", "time", "exec")):
            toks = toks[1:]
        if toks:
            yield os.path.basename(toks[0]), toks[1:]


def verify_kind(cmd):
    """test / build / lint / vcs / None.

    Only fires when a segment actually invokes the tool — a long heredoc that
    merely mentions `test_*.py` must not read as "Agent 跑过验证".
    """
    kind = None
    for verb, args in command_segments(cmd):
        if verb in ("python", "python3", "py", "uv", "conda") and args and args[0] in ("-m", "run"):
            verb, args = (os.path.basename(args[1]), args[2:]) if len(args) > 1 else (verb, [])
        if verb in TEST_VERBS:
            return "test"
        if verb in BUILD_VERBS:
            kind = kind or "build"
        if verb in LINT_VERBS:
            kind = kind or "lint"
        if verb == "vite" and args and args[0] == "build":
            kind = kind or "build"
        if verb in ("go", "cargo", "mvn", "gradle") and args:
            if args[0] == "test":
                return "test"
            if args[0] == "build":
                kind = kind or "build"
            if args[0] in ("vet", "clippy", "check"):
                kind = kind or "lint"
        if verb in ("npm", "yarn", "pnpm", "npx", "bun") and args:
            sub = args[1] if args[0] == "run" and len(args) > 1 else args[0]
            if sub in ("test", "vitest", "jest"):
                return "test"
            if sub == "build":
                kind = kind or "build"
            if sub in ("lint", "typecheck", "check"):
                kind = kind or "lint"
        if verb in ("pip", "pip3") and args and args[0] == "install":
            kind = kind or "build"
        if verb == "docker" and args and args[0] == "build":
            kind = kind or "build"
        if verb in ("git", "gh"):
            kind = kind or "vcs"
    return kind


def classify_tool(name, inp):
    """Coarse hint for the labeller; not used in any metric."""
    lname = (name or "").lower()
    if lname == "bash":
        kind = verify_kind(str(inp.get("command") or ""))
        return f"verify_{kind}" if kind in ("test", "build", "lint") else (kind or "run")
    if lname in ("read", "notebookread"):
        return "read"
    if lname in ("grep", "glob"):
        return "search"
    if lname in ("edit", "write", "notebookedit", "multiedit"):
        return "edit"
    if lname in ("websearch", "webfetch") or lname.startswith("mcp__"):
        return "web" if any(k in lname for k in ("web", "search", "fetch", "reader")) else "mcp"
    if lname in ("agent", "task"):
        return "agent"
    if lname == "askuserquestion":
        return "ask_user"
    if lname in ("todo_write", "taskcreate", "taskupdate", "taskoutput", "tasklist", "taskget"):
        return "task"
    return "other"


def result_summary(rec, block, limit):
    tur = rec.get("toolUseResult")
    out = {"result": None, "is_error": None}
    if isinstance(tur, dict):
        if tur.get("interrupted"):
            out["interrupted"] = True
        if tur.get("persistedOutputPath"):
            out["persisted"] = tur["persistedOutputPath"]
        if isinstance(tur.get("status"), str):
            out["status"] = tur["status"]
        if isinstance(tur.get("success"), bool):
            out["success"] = tur["success"]
        if isinstance(tur.get("structuredPatch"), list) and tur["structuredPatch"]:
            out["patch_files"] = len({p.get("filePath") or tur.get("filePath") for p in tur["structuredPatch"]})
        chunks = [str(tur[k]) for k in ("stdout", "stderr") if tur.get(k)]
        if chunks:
            out["result"] = clip("\n".join(chunks), limit)
    if out["result"] is None:
        content = block.get("content") if isinstance(block, dict) else None
        if isinstance(content, list):
            content = "\n".join(c.get("text", "") for c in content if isinstance(c, dict))
        if isinstance(content, dict):  # Read 工具：{type,text,file:{content}}
            inner = content.get("file") or {}
            content = inner.get("content") or content.get("text")
        if content:
            out["result"] = clip(str(content), limit)
    if isinstance(block, dict) and "is_error" in block:
        out["is_error"] = bool(block["is_error"])
    return out


def tool_label(call):
    key, value = call.get("input_key"), call.get("input_value")
    return f"{call['name']}: {value}" if value else call["name"]


# ---------------------------------------------------------------- 单会话

def new_turn(rec, lineno, text, kinds, extra, boundary, queued=False):
    return {
        "prompt_id": rec.get("promptId"),
        "seq": lineno,
        "uuid": rec.get("uuid"),
        "time": rec.get("timestamp"),
        "user": text,
        "kind": "slash" if extra.get("command") else "prompt",
        "command": extra.get("command"),
        "queued": queued,
        "user_blocks": list(kinds),
        "boundary": boundary,
        "assistant": [],
        "tools": [],
        "injections": [],
        "side_assistant": [],
        "side_tools": [],
        "start": parse_time(rec.get("timestamp")),
        "end": None,
        "models": [],
    }


def start_turn(turns, rec, lineno, text, kinds, extra, boundary, queued=False):
    turn = new_turn(rec, lineno, text, kinds, extra, boundary, queued)
    turns.append(turn)
    return turn


def load_session(path: Path, opts) -> dict:
    stats = Counter()
    inject_reasons = Counter()
    attachments = Counter()
    models, versions, branches, permission_modes, modes, efforts = (set() for _ in range(6))
    tool_names = Counter()
    titles, cwds, entrypoints = [], set(), set()
    turns = []
    calls = {}            # tool_use_id -> call dict
    cur = None            # 当前真人 turn
    side_active = False   # 当前 promptId 段是否由注入触发
    boundary = None       # compact 边界等，下一 turn 的 before 不可信
    first_ts = last_ts = None
    sidechain_files = 0
    sidechain_calls = 0

    for lineno, rec in iter_records(path):
        if rec is None:
            stats["bad_lines"] += 1
            continue
        rtype = rec.get("type")
        stats["records"] += 1
        ts = parse_time(rec.get("timestamp"))
        if ts:
            first_ts = ts if first_ts is None or ts < first_ts else first_ts
            last_ts = ts if last_ts is None or ts > last_ts else last_ts
        if rec.get("cwd"):
            cwds.add(rec["cwd"])
        if rec.get("entrypoint"):
            entrypoints.add(rec["entrypoint"])
        if rec.get("version"):
            versions.add(rec["version"])
        if rec.get("gitBranch"):
            branches.add(rec["gitBranch"])
        if rec.get("effort"):
            efforts.add(str(rec["effort"]))

        if rtype == "assistant":
            if rec.get("isSidechain"):
                # 子代理记录单独统计；--include-sidechain 时从 subagents/ 目录并入
                stats["sidechain_records"] += 1
                continue
            if cur is None:
                stats["assistant_before_first_input"] += 1
            msg = rec.get("message") or {}
            if msg.get("model"):
                models.add(msg["model"])
                if cur is not None:
                    cur["models"].append(msg["model"])
            blocks = msg.get("content") or []
            texts = [b.get("text", "") for b in blocks
                     if isinstance(b, dict) and b.get("type") == "text" and b.get("text", "").strip()]
            if cur is not None:
                bucket = cur["side_assistant"] if side_active else cur["assistant"]
                bucket.extend(texts)
                if ts:
                    cur["end"] = ts
            else:
                stats["assistant_texts_dropped"] += len(texts)
            for block in blocks:
                if not isinstance(block, dict):
                    continue
                if block.get("type") not in ("tool_use", "mcp_tool_use"):
                    continue
                name = block.get("name") or "unknown"
                if block.get("type") == "mcp_tool_use" and block.get("server_name"):
                    name = f"mcp__{block['server_name']}__{name}"
                inp = block.get("input") or block.get("arguments") or {}
                key, value = tool_input_summary(name, inp, opts.max_cmd)
                call = {
                    "id": block.get("id"),
                    "name": name,
                    "kind": classify_tool(name, inp),
                    "input_key": key,
                    "input_value": value,
                    "seq": lineno,
                    "time": rec.get("timestamp"),
                    "result": None,
                    "is_error": None,
                }
                stats["tool_calls"] += 1
                tool_names[name] += 1
                if cur is not None:
                    (cur["side_tools"] if side_active else cur["tools"]).append(call)
                else:
                    stats["tool_calls_dropped"] += 1
                if call["id"]:
                    calls[call["id"]] = call
            # MCP 结果有时直接挂在 assistant 消息里
            for block in blocks:
                if isinstance(block, dict) and block.get("type") == "mcp_tool_result":
                    call = calls.get(block.get("tool_use_id"))
                    if call is not None:
                        call.update(result_summary(rec, block, opts.max_result))

        elif rtype == "user":
            if rec.get("isSidechain"):
                stats["sidechain_records"] += 1
                continue
            reason, text, kinds, extra = classify_user(rec, opts.include_slash)
            if reason is None:
                cur = start_turn(turns, rec, lineno, text, kinds, extra, boundary)
                boundary = None
                side_active = False
                stats["human_inputs"] += 1
                stats["human_chars"] += len(text)
                if cur["kind"] == "slash":
                    stats["human_slash"] += 1
            elif reason == "tool_result":
                stats["tool_results"] += 1
                for block in (rec.get("message") or {}).get("content") or []:
                    if not isinstance(block, dict) or block.get("type") != "tool_result":
                        continue
                    call = calls.get(block.get("tool_use_id"))
                    if call is None:
                        stats["orphan_tool_results"] += 1
                        continue
                    call.update(result_summary(rec, block, opts.max_result))
            else:
                inject_reasons[reason] += 1
                if cur is not None:
                    # 注入若带新的 promptId，说明它自己触发了一段 Agent 工作
                    if rec.get("promptId") and rec.get("promptId") != cur["prompt_id"]:
                        side_active = True
                        cur["injections"].append({"seq": lineno, "reason": reason, "side_turn": True})
                    else:
                        cur["injections"].append({"seq": lineno, "reason": reason})
                else:
                    stats["injections_before_first_input"] += 1

        elif rtype == "system":
            subtype = rec.get("subtype")
            stats[f"system:{subtype}"] += 1
            if subtype == "compact_boundary":
                boundary = "compaction"
            elif subtype in ("away_summary", "local_command"):
                inject_reasons[subtype] += 1
                if cur is not None:
                    cur["injections"].append({"seq": lineno, "reason": subtype})

        elif rtype == "attachment":
            attachment = rec.get("attachment") or {}
            atype = attachment.get("type") or "unknown"
            attachments[atype] += 1
            if atype == "queued_command":
                # 排队消息：真人打字时 Agent 还在跑，投递后只留在这条 attachment 里，
                # 没有 type=user 记录。task-notification 也走同一通道，靠内容区分。
                pseudo = {
                    "message": {"content": attachment.get("prompt") or ""},
                    "promptId": cur["prompt_id"] if cur else None,
                    "uuid": rec.get("uuid"),
                    "timestamp": rec.get("timestamp"),
                }
                reason, text, kinds, extra = classify_user(pseudo, opts.include_slash)
                if reason is None:
                    cur = start_turn(turns, pseudo, lineno, text, kinds, extra, boundary, queued=True)
                    boundary = None
                    side_active = False
                    stats["human_inputs"] += 1
                    stats["human_queued"] += 1
                    stats["human_chars"] += len(text)
                    continue
            # 注意：attachment 不带 promptId，不能据此判定「新的一段 Agent 工作」。
            # 曾经在这里对 queued_command 置 side_active=True，结果一条只有一个真人输入、
            # 但中途有后台任务通知的会话，把最终报告整段丢进了 side bucket。
            inject_reasons[f"attachment:{atype}"] += 1
            if cur is not None:
                cur["injections"].append({"seq": lineno, "reason": atype})

        elif rtype == "summary":
            boundary = "compaction"
            stats["summary_records"] += 1

        elif rtype == "ai-title":
            title = rec.get("aiTitle") or rec.get("title") or rec.get("summary")
            if isinstance(title, str) and title.strip():
                titles.append(title.strip())

        elif rtype == "permission-mode":
            permission_modes.add(rec.get("permissionMode"))
        elif rtype == "mode":
            modes.add(rec.get("mode"))

    # 子代理 transcript：按时间窗并进父会话的 turn（只在显式要求时）
    if opts.include_sidechain:
        sidechain_files, sidechain_calls = merge_sidechains(path, turns, opts)
        stats["sidechain_tool_calls"] = sidechain_calls

    episodes = build_episodes(turns, opts)
    return {
        "session": path.stem,
        "file": str(path),
        "project": path.parent.name,
        "cwd": sorted(cwds),
        "entrypoint": sorted(entrypoints),
        "version": sorted(versions),
        "models": sorted(models),
        "git_branch": sorted(branches),
        "permission_mode": sorted(x for x in permission_modes if x),
        "mode": sorted(x for x in modes if x),
        "effort": sorted(efforts),
        "title": titles[-1] if titles else None,        "start": first_ts.isoformat() if first_ts else None,
        "end": last_ts.isoformat() if last_ts else None,
        "duration_s": round((last_ts - first_ts).total_seconds(), 1) if first_ts and last_ts else None,
        "bytes": path.stat().st_size,
        "sidechain_files": sidechain_files,
        "counts": {
            "records": stats["records"],
            "bad_lines": stats["bad_lines"],
            "human_inputs": stats["human_inputs"],
            "human_slash": stats["human_slash"],
            "human_queued": stats["human_queued"],
            "human_chars": stats["human_chars"],
            "injections": sum(inject_reasons.values()),
            "injection_reasons": dict(inject_reasons.most_common()),
            "attachments": dict(attachments.most_common()),
            "tool_calls": stats["tool_calls"],
            "tool_names": dict(tool_names.most_common()),
            "tool_results": stats["tool_results"],
            "orphan_tool_results": stats["orphan_tool_results"],
            "sidechain_records": stats["sidechain_records"],
            "sidechain_tool_calls": stats["sidechain_tool_calls"],
            "dropped_before_first_input": stats["assistant_before_first_input"],
            "episodes": len(episodes),
            **{k: v for k, v in stats.items() if k.startswith("system:")},
        },
        "episodes": episodes,
    }


def merge_sidechains(path: Path, turns, opts):
    """Fold subagent tool calls into the parent turn that spawned them.

    Subagent work counts as "Agent 验了/查了" too, so the calls land in the same
    tool list, tagged with `subagent` to keep them distinguishable.
    """
    agent_dir = path.parent / path.stem / "subagents"
    if not agent_dir.is_dir():
        return 0, 0
    files = sorted(agent_dir.glob("agent-*.jsonl"))
    merged = 0
    for agent_file in files:
        for lineno, rec in iter_records(agent_file):
            if rec is None or rec.get("type") != "assistant":
                continue
            ts = parse_time(rec.get("timestamp"))
            target = None
            for turn in turns:  # 落在哪个 turn 的时间窗内就归谁
                start, end = turn["start"], turn["end"] or turn["start"]
                if start and ts and start <= ts <= max(end, start):
                    target = turn
                    break
            if target is None:
                continue
            for block in (rec.get("message") or {}).get("content") or []:
                if not isinstance(block, dict) or block.get("type") not in ("tool_use", "mcp_tool_use"):
                    continue
                name = block.get("name") or "unknown"
                inp = block.get("input") or {}
                key, value = tool_input_summary(name, inp, opts.max_cmd)
                target["tools"].append({
                    "id": block.get("id"), "name": name, "kind": classify_tool(name, inp),
                    "input_key": key, "input_value": value, "seq": lineno,
                    "time": rec.get("timestamp"), "result": None, "is_error": None,
                    "subagent": rec.get("agentId"),
                })
                merged += 1
    return len(files), merged


def evidence(calls, opts):
    if opts.no_evidence or not calls:
        return [] if opts.no_evidence else None
    out = []
    for call in calls:
        item = {"name": call["name"], "kind": call["kind"]}
        if call.get("input_value"):
            item[call.get("input_key") or "input"] = call["input_value"]
        for key in ("result", "is_error", "status", "success", "interrupted", "persisted",
                    "patch_files", "subagent"):
            if call.get(key) is not None:
                item[key] = call[key]
        out.append(item)
    return out


def build_episodes(turns, opts):
    episodes = []
    for i, turn in enumerate(turns):
        prev = turns[i - 1] if i else None
        # 跨天/长间断：Claude Code 里人确实看得到上一轮回答，所以默认保留但标出间隔；
        # --max-gap N 时按 method.md §1.3 的严格口径把「前」断掉。
        gap_hours = None
        if prev and prev["end"] and turn["start"]:
            gap_hours = round(max(0.0, (turn["start"] - prev["end"]).total_seconds()) / 3600, 2)
        boundary = turn["boundary"]
        if not boundary and opts.max_gap is not None and gap_hours and gap_hours > opts.max_gap:
            boundary = "gap"
        # 「前」只在同一段连续上下文里可信：compaction 之后上一轮回答已不在窗口内
        trusted = bool(prev) and not boundary
        before_texts = prev["assistant"] if trusted else []
        after_texts = turn["assistant"]
        if opts.agent_mode == "all":
            agent_before = "\n\n".join(before_texts)
            agent_after = "\n\n".join(after_texts)
        else:
            agent_before = before_texts[-1] if before_texts else ""
            agent_after = after_texts[-1] if after_texts else ""
        prev_tools = prev["tools"] if trusted else []
        episodes.append({
            "sid": None,  # 由调用方填 sessionId
            "seq": turn["seq"],
            "uuid": turn["uuid"],
            "time": turn["time"],
            "turn": i + 1,
            "model": (turn["models"][-1] if turn.get("models") else None),
            "kind": turn["kind"],
            "user": clip(turn["user"], opts.max_text),
            "agent_before": clip(agent_before, opts.max_text),
            "tools": [tool_label(c) for c in prev_tools],
            "tool_evidence": evidence(prev_tools, opts),
            "agent_after": clip(agent_after, opts.max_text),
            "tools_after": [tool_label(c) for c in turn["tools"]],
            "tool_evidence_after": evidence(turn["tools"], opts) if opts.evidence_after else None,
            "agent_side_before": clip(turn_prev_side(prev), opts.max_text // 2) if prev else None,
            "injections_before": len(prev["injections"]) if prev else 0,
            "gap_hours": gap_hours,
            "boundary": boundary,
            "chars": len(turn["user"]),
        })
    return episodes


def turn_prev_side(prev):
    if not prev:
        return None
    side = [t for t in prev["side_assistant"] if t.strip()]
    return side[-1] if side else None


# ---------------------------------------------------------------- 会话发现

def find_sessions(src_list, claude_dir, since=None, project=None):
    """Return session files for the given sources (files, dirs, globs)."""
    roots = []
    if src_list:
        for src in src_list:
            if any(ch in src for ch in "*?["):
                roots.extend(Path(p) for p in sorted(globmod.glob(src, recursive=True)))
            else:
                roots.append(Path(src).expanduser())
    else:
        roots.append(Path(claude_dir).expanduser() / "projects")

    files = []
    for root in roots:
        if root.is_dir():
            files.extend(sorted(root.glob("**/*.jsonl")))
        elif root.is_file():
            files.append(root)
    # 只取会话主文件：子代理 transcript 在 <session>/subagents/ 下，单独处理
    seen, out = set(), []
    for file in files:
        if file in seen or "subagents" in file.parts or file.name in SKIP_FILES:
            continue
        seen.add(file)
        if project and file.parent.name != project:
            continue
        if since and file.stat().st_mtime < since.timestamp():
            continue
        out.append(file)
    return out


def load_history(claude_dir):
    """~/.claude/history.jsonl：真人输入的独立账本，用来交叉校验过滤结果。"""
    path = Path(claude_dir) / "history.jsonl"
    if not path.is_file():
        return None
    by_session = {}
    for line in path.read_text(encoding="utf-8", errors="replace").splitlines():
        line = line.strip()
        if not line:
            continue
        try:
            row = json.loads(line)
        except json.JSONDecodeError:
            continue
        sid = row.get("sessionId")
        display = (row.get("display") or "").strip()
        if sid and display:
            by_session.setdefault(sid, []).append(display)
    return by_session


def history_check(session_doc, history):
    if not history:
        return None
    logged = history.get(session_doc["session"], [])
    norm = lambda s: re.sub(r"\s+", " ", s).strip()[:60]
    want = Counter(norm(x) for x in logged)
    got = Counter(norm(ep["user"]) for ep in session_doc["episodes"])
    matched = sum((want & got).values())
    return {
        "history_entries": len(logged),
        "detected": session_doc["counts"]["human_inputs"],
        "matched": matched,
        "history_only": sum((want - got).values()),
        "session_only": sum((got - want).values()),
        "history_only_samples": [w[:80] for w in (want - got)][:5],
        "session_only_samples": [g[:80] for g in (got - want)][:5],
    }


def format_inventory(inventory):
    rows = inventory["detail"]
    head = f"{'session':10} {'human':>5} {'inj':>5} {'tools':>5} {'eps':>4}  {'start':17} {'dur':>9}  title"
    lines = [head, "-" * len(head)]
    for s in rows:
        counts = s["counts"]
        dur = s["duration_s"]
        dur_s = f"{int(dur // 60)}m{int(dur % 60)}s" if dur is not None else "-"
        start = (s["start"] or "")[:16].replace("T", " ")
        title = (s["title"] or s["project"])[:40]
        lines.append(f"{s['session'][:8]:10} {counts['human_inputs']:5d} {counts['injections']:5d} "
                     f"{counts['tool_calls']:5d} {counts['episodes']:4d}  {start:17} {dur_s:>9}  {title}")
    totals = inventory["totals"]
    lines.append("-" * len(head))
    lines.append(f"{'TOTAL':10} {totals['human_inputs']:5d} {totals['injections']:5d} "
                 f"{totals['tool_calls']:5d} {totals['episodes']:4d}   sessions={len(rows)}")
    return "\n".join(lines)


def main():
    parser = argparse.ArgumentParser(description=__doc__,
                                     formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("src", nargs="*", help="会话文件 / 项目目录 / glob；缺省=%(default)s")
    parser.add_argument("-o", "--out", type=Path, help="episodes 输出（JSON 数组）；缺省打印到 stdout")
    parser.add_argument("--out-dir", type=Path, help="按会话分文件输出，另写 index.json")
    parser.add_argument("--inventory", action="store_true", help="只输出会话清单（配合 --json）")
    parser.add_argument("--inventory-out", type=Path, help="把清单写成 JSON 文件")
    parser.add_argument("--json", action="store_true", help="清单用 JSON 打印")
    parser.add_argument("--claude-dir", default=os.environ.get("CLAUDE_CONFIG_DIR") or Path.home() / ".claude",
                        help="Claude Code 配置目录（默认 $CLAUDE_CONFIG_DIR 或 ~/.claude）")
    parser.add_argument("--project", help="只处理某个 project 目录，如 -home-armstrong")
    parser.add_argument("--since", type=parse_since, help="只要最近修改的会话：7d / 24h / 2026-01-01")
    parser.add_argument("--include-slash", choices=("auto", "all", "none"), default="auto",
                        help="斜杠命令算不算真人输入（默认 auto：技能命令算，UI 命令不算）")
    parser.add_argument("--include-sidechain", action="store_true",
                        help="把子代理 transcript 的工具调用并进父 turn（默认只统计不并入）")
    parser.add_argument("--agent-mode", choices=("final", "all"), default="final",
                        help="agent_before/after 取该 turn 的最后一段文本还是全部文本")
    parser.add_argument("--max-gap", type=float,
                        help="两轮真人输入间隔超过 N 小时就把 agent_before 断开（默认不断，只标 gap_hours）")
    parser.add_argument("--trim", action="store_true", help="只保留标注需要的字段")
    parser.add_argument("--no-evidence", action="store_true", help="不带 tool_evidence")
    parser.add_argument("--evidence-after", action="store_true", help="连 agent_after 的工具证据一起给")
    parser.add_argument("--batch-size", type=int, help="按 episode 数切块，配合 --out-dir")
    parser.add_argument("--max-text", type=int, default=4000, help="单段文本截断长度")
    parser.add_argument("--max-cmd", type=int, default=200, help="命令/参数摘要截断长度")
    parser.add_argument("--max-result", type=int, default=300, help="工具结果摘要截断长度")
    parser.add_argument("--no-history-check", action="store_true", help="跳过 history.jsonl 交叉校验")
    args = parser.parse_args()

    files = find_sessions(args.src, args.claude_dir, args.since, args.project)
    if not files:
        print("没有找到会话文件；用 --claude-dir 指定配置目录，或直接传会话路径。", file=sys.stderr)
        return 1

    docs = []
    for path in files:
        try:
            docs.append(load_session(path, args))
        except (OSError, ValueError) as exc:
            print(f"[跳过] {path}: {exc}", file=sys.stderr)

    history = None if args.no_history_check else load_history(args.claude_dir)
    for doc in docs:
        sid = doc["session"]
        for ep in doc["episodes"]:
            ep["sid"] = sid
            ep["cwd"] = doc["cwd"][0] if doc["cwd"] else None
            ep["version"] = doc["version"][-1] if doc["version"] else None
        doc["history_check"] = history_check(doc, history)

    totals = Counter()
    for doc in docs:
        for key in ("records", "human_inputs", "injections", "tool_calls", "tool_results", "episodes"):
            totals[key] += doc["counts"].get(key, 0)
    reasons = Counter()
    for doc in docs:
        reasons.update(doc["counts"].get("injection_reasons", {}))
    slim = [{k: v for k, v in doc.items() if k != "episodes"} for doc in docs]
    inventory = {
        "claude_dir": str(args.claude_dir),
        "sessions": len(docs),
        "totals": dict(totals),
        "injection_reasons": dict(reasons.most_common()),
        "human_inputs_per_session": round(totals["human_inputs"] / len(docs), 2) if docs else 0,
        "detail": slim,
    }

    if args.inventory:
        text = json.dumps(inventory, ensure_ascii=False, indent=2) if args.json else format_inventory(inventory)
        print(text)
        if args.inventory_out:
            args.inventory_out.write_text(json.dumps(inventory, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        if not args.out and not args.out_dir:
            return 0

    episodes = [ep for doc in docs for ep in doc["episodes"]]
    if args.trim:
        keep = ("sid", "seq", "time", "turn", "user", "agent_before", "tools", "tool_evidence",
                "agent_after", "tools_after", "kind", "boundary")
        episodes = [{k: v for k, v in ep.items() if k in keep and v is not None} for ep in episodes]

    if args.out_dir:
        args.out_dir.mkdir(parents=True, exist_ok=True)
        for doc in docs:
            chunk = [ep for ep in episodes if ep["sid"] == doc["session"]]
            (args.out_dir / f"{doc['session']}.episodes.json").write_text(
                json.dumps(chunk, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        slim = [{k: v for k, v in doc.items() if k != "episodes"} for doc in docs]
        (args.out_dir / "index.json").write_text(
            json.dumps({"totals": dict(totals), "injection_reasons": dict(reasons.most_common()),
                        "sessions": slim}, ensure_ascii=False, indent=2) + "\n",
            encoding="utf-8")
        print(f"{len(docs)} sessions, {len(episodes)} episodes -> {args.out_dir}", file=sys.stderr)
    elif args.batch_size and args.out:
        parts = [episodes[i:i + args.batch_size] for i in range(0, len(episodes), args.batch_size)]
        for i, part in enumerate(parts, 1):
            target = args.out.with_name(f"{args.out.stem}.part{i:02d}{args.out.suffix}")
            target.write_text(json.dumps(part, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        print(f"{len(episodes)} episodes -> {len(parts)} 批（{args.out.stem}.partNN）", file=sys.stderr)
    elif args.out:
        args.out.write_text(json.dumps(episodes, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        print(f"{len(docs)} sessions, {len(episodes)} episodes -> {args.out}", file=sys.stderr)
    else:
        json.dump(episodes, sys.stdout, ensure_ascii=False, indent=2)
        print(file=sys.stderr)
    return 0


if __name__ == "__main__":
    sys.exit(main())
