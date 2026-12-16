"""Tests for the Claude Code session adapter.

Run with: pytest tests -q   (or python -m pytest tests -q)
"""
from __future__ import annotations

import json
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

REPO = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO / "scripts"))

import export_claude_code as cc  # noqa: E402


def opts(**kwargs):
    defaults = dict(include_slash="auto", include_sidechain=False, agent_mode="final",
                    trim=False, no_evidence=False, evidence_after=False, max_text=4000,
                    max_cmd=200, max_result=300, max_gap=None)
    defaults.update(kwargs)
    return SimpleNamespace(**defaults)


def rec(rtype, **fields):
    base = {"type": rtype, "uuid": fields.pop("uuid", None) or f"u-{rtype}-{len(fields)}",
            "timestamp": fields.pop("timestamp", "2026-12-01T00:00:00Z"), "cwd": "/w",
            "version": "2.1.263", "entrypoint": "cli", "userType": "external"}
    base.update(fields)
    return base


def user(text, prompt="p1", **fields):
    return rec("user", promptId=prompt, message={"role": "user", "content": text}, **fields)


def tool_result(call_id, stdout="", prompt="p1", **fields):
    block = {"type": "tool_result", "tool_use_id": call_id, "content": stdout, "is_error": False}
    return rec("user", promptId=prompt, toolUseResult={"stdout": stdout},
               message={"role": "user", "content": [block]}, **fields)


def assistant(text=None, calls=(), prompt=None, uuid=None, **fields):
    blocks = []
    if text:
        blocks.append({"type": "text", "text": text})
    for call in calls:
        blocks.append({"type": "tool_use", "id": call[0], "name": call[1], "input": call[2]})
    return rec("assistant", uuid=uuid, message={"role": "assistant", "content": blocks}, **fields)


def write_session(tmp_path, records, name="sess1", subagents=()):
    path = tmp_path / f"{name}.jsonl"
    path.write_text("\n".join(json.dumps(r, ensure_ascii=False) for r in records) + "\n",
                    encoding="utf-8")
    agent_dir = tmp_path / name / "subagents"
    if subagents:
        agent_dir.mkdir(parents=True)
        for i, rows in enumerate(subagents):
            (agent_dir / f"agent-{i}.jsonl").write_text(
                "\n".join(json.dumps(r, ensure_ascii=False) for r in rows) + "\n", encoding="utf-8")
    return path


# ------------------------------------------------------------------ 真人输入过滤

def test_only_real_human_input_becomes_episodes(tmp_path):
    records = [
        user("帮我看看这个报错"),
        assistant("先查一下", calls=[("c1", "Bash", {"command": "pytest -q"})]),
        tool_result("c1", "3 failed in 1.2s"),
        user("<system-reminder>Be careful about file paths</system-reminder>"),
        user("Continue from where you left off.", isMeta=True),
        assistant("查到了", uuid="a1"),
        user("<command-name>/model</command-name>\n<command-message>model</command-message>"
             "\n<command-args></command-args>"),
        user("<local-command-stdout>Set model to x</local-command-stdout>"),
        rec("attachment", attachment={"type": "total_token_reminder", "content": "..."}),
        rec("system", subtype="away_summary", content="之前在做…"),
        user("那改一下断言吧", prompt="p2"),
        assistant("改好了", uuid="a2"),
    ]
    doc = cc.load_session(write_session(tmp_path, records), opts())

    assert [ep["user"] for ep in doc["episodes"]] == ["帮我看看这个报错", "那改一下断言吧"]
    counts = doc["counts"]
    assert counts["human_inputs"] == 2
    assert counts["injections"] >= 6          # 注入必须被计数，否则分母会错
    assert counts["injection_reasons"]["isMeta"] == 1
    assert counts["injection_reasons"]["system-reminder"] == 1
    assert counts["injection_reasons"]["slash_command"] == 1
    assert counts["injection_reasons"]["away_summary"] == 1
    assert counts["injection_reasons"]["attachment:total_token_reminder"] == 1


def test_tool_results_are_never_human_input(tmp_path):
    records = [user("跑一下测试"), assistant(calls=[("c1", "Bash", {"command": "make test"})]),
               tool_result("c1", "ok"), assistant("好了")]
    doc = cc.load_session(write_session(tmp_path, records), opts())
    assert len(doc["episodes"]) == 1
    assert doc["counts"]["tool_results"] == 1
    assert doc["counts"]["injection_reasons"] == {}


def test_skill_slash_command_counts_as_input_but_ui_command_does_not(tmp_path):
    records = [
        user("<command-name>/review</command-name>\n<command-message>review</command-message>"
             "\n<command-args>PR 123</command-args>", prompt="p1"),
        assistant("看完了", uuid="a1"),
        user("<command-name>/clear</command-name>\n<command-message>clear</command-message>", prompt="p2"),
        assistant("清空了", uuid="a2"),
    ]
    doc = cc.load_session(write_session(tmp_path, records), opts())
    assert [ep["user"] for ep in doc["episodes"]] == ["/review PR 123"]
    assert doc["episodes"][0]["kind"] == "slash"

    strict = cc.load_session(write_session(tmp_path, records, name="s2"), opts(include_slash="none"))
    assert strict["counts"]["human_inputs"] == 0


def test_system_reminder_stripped_from_real_input(tmp_path):
    records = [user("继续\n<system-reminder>注意 token</system-reminder>"), assistant("好")]
    doc = cc.load_session(write_session(tmp_path, records), opts())
    assert doc["episodes"][0]["user"] == "继续"


# ------------------------------------------------------------------ turn 切分

def test_injection_triggered_agent_work_is_not_agent_before(tmp_path):
    """后台通知会顶掉「人当时看到的回答」，必须靠 promptId 隔离。"""
    records = [
        user("第一个任务", prompt="p1"),
        assistant("这是人看到的最终回答", uuid="a1"),
        user("<task-notification>后台任务完成</task-notification>", prompt="p2"),
        assistant("后台回复", uuid="a2"),
        user("第二个任务", prompt="p3"),
        assistant("第二个回答", uuid="a3"),
    ]
    doc = cc.load_session(write_session(tmp_path, records), opts())
    assert len(doc["episodes"]) == 2
    second = doc["episodes"][1]
    assert second["agent_before"] == "这是人看到的最终回答"
    assert second["agent_side_before"] == "后台回复"


def test_queued_prompt_is_human_input(tmp_path):
    """排队消息只在 attachment 里，没有 type=user 记录。"""
    records = [
        user("开始吧", prompt="p1"),
        assistant("正在做", uuid="a1"),
        rec("attachment", uuid="q1", timestamp="2026-12-01T00:01:00Z",
            attachment={"type": "queued_command", "commandMode": "prompt",
                        "prompt": "等等，先别动数据库", "timestamp": "2026-12-01T00:01:00Z"}),
        assistant("好，不动", uuid="a2"),
        rec("attachment", uuid="q2", timestamp="2026-12-01T00:02:00Z",
            attachment={"type": "queued_command", "commandMode": "task-notification",
                        "prompt": "<task-notification>done</task-notification>",
                        "timestamp": "2026-12-01T00:02:00Z"}),
        assistant("后台完成", uuid="a3"),
        user("第三问", prompt="p3"),
    ]
    doc = cc.load_session(write_session(tmp_path, records), opts())
    assert [ep["user"] for ep in doc["episodes"]] == ["开始吧", "等等，先别动数据库", "第三问"]
    assert doc["counts"]["human_queued"] == 1
    assert doc["episodes"][1]["agent_before"] == "正在做"
    # attachment 没有 promptId，不算新的一段：该 turn 的最后一段文本就是 agent_after
    assert doc["episodes"][1]["agent_after"] == "后台完成"
    assert doc["episodes"][2]["agent_before"] == "后台完成"


def test_background_notification_does_not_swallow_the_answer(tmp_path):
    """回归：一条只有一个真人输入、中途有后台任务通知的会话，最终报告不能被丢进 side bucket。"""
    records = [
        user("探查一下那个仓库", prompt="p1"),
        assistant("开始查", uuid="a1"),
        rec("attachment", uuid="q1", timestamp="2026-12-01T00:01:00Z",
            attachment={"type": "queued_command", "commandMode": "task-notification",
                        "prompt": "<task-notification>子任务完成</task-notification>",
                        "timestamp": "2026-12-01T00:01:00Z"}),
        assistant("子任务完成，继续", uuid="a2"),
        assistant("## 最终报告\n结论是……", uuid="a3"),
        user("接着问", prompt="p2"),
    ]
    doc = cc.load_session(write_session(tmp_path, records), opts())
    assert doc["episodes"][0]["agent_after"].startswith("## 最终报告")
    assert doc["episodes"][1]["agent_before"].startswith("## 最终报告")


def test_compaction_boundary_breaks_agent_before(tmp_path):
    records = [
        user("第一段", prompt="p1"),
        assistant("旧回答", uuid="a1"),
        rec("system", subtype="compact_boundary"),
        user("第二段", prompt="p2"),
        assistant("新回答", uuid="a2"),
    ]
    doc = cc.load_session(write_session(tmp_path, records), opts())
    assert doc["episodes"][1]["agent_before"] == ""
    assert doc["episodes"][1]["boundary"] == "compaction"


def test_long_gap_is_annotated_and_optionally_cut(tmp_path):
    """跨天/隔周的会话：默认保留 agent_before 但标间隔，--max-gap 才断开。"""
    records = [
        user("十一月的问题", prompt="p1", timestamp="2026-11-26T10:00:00Z"),
        assistant("十一月回答", uuid="a1", timestamp="2026-11-26T10:05:00Z"),
        user("十二月接着问", prompt="p2", timestamp="2026-12-04T10:00:00Z"),
        assistant("十二月回答", uuid="a2", timestamp="2026-12-04T10:05:00Z"),
    ]
    path = write_session(tmp_path, records)
    keep = cc.load_session(path, opts())
    assert keep["episodes"][1]["agent_before"] == "十一月回答"
    assert keep["episodes"][1]["gap_hours"] == 191.92          # 8 天后回来接着聊
    assert keep["episodes"][1]["boundary"] is None

    cut = cc.load_session(path, opts(max_gap=24))
    assert cut["episodes"][1]["agent_before"] == ""
    assert cut["episodes"][1]["boundary"] == "gap"
    assert cut["episodes"][1]["gap_hours"] == 191.92           # 间隔照旧可见


# ------------------------------------------------------------------ 工具证据

def test_tool_evidence_pairs_call_with_result(tmp_path):
    records = [
        user("跑测试", prompt="p1"),
        assistant(calls=[("c1", "Bash", {"command": "pytest tests -q"}),
                         ("c2", "Read", {"file_path": "/w/app.py"})]),
        tool_result("c1", "2 failed, 10 passed"),
        tool_result("c2", "def app(): ..."),
        assistant("结果出来了"),
        user("为什么挂了", prompt="p2"),
    ]
    doc = cc.load_session(write_session(tmp_path, records), opts())
    evidence = doc["episodes"][1]["tool_evidence"]
    assert [e["name"] for e in evidence] == ["Bash", "Read"]
    assert evidence[0]["kind"] == "verify_test"
    assert evidence[0]["result"] == "2 failed, 10 passed"
    assert evidence[0]["is_error"] is False
    assert doc["episodes"][1]["tools"][0].startswith("Bash: pytest")


def test_sidechain_tools_merged_only_on_request(tmp_path):
    sidechain = [assistant(calls=[("s1", "Bash", {"command": "ls -R"})], isSidechain=True,
                          agentId="ag1", sessionId="sess1",
                          timestamp="2026-12-01T00:00:30Z")]
    records = [user("查一下目录"), assistant("正在查", uuid="a1"),
               assistant("查完了", uuid="a2", timestamp="2026-12-01T00:01:00Z")]
    path = write_session(tmp_path, records, subagents=[sidechain])

    plain = cc.load_session(path, opts())
    merged = cc.load_session(path, opts(include_sidechain=True))
    assert len(plain["episodes"][0]["tools_after"]) == 0
    assert len(merged["episodes"][0]["tools_after"]) == 1
    assert merged["episodes"][0]["tools_after"][0].startswith("Bash: ls -R")
    assert merged["counts"]["sidechain_tool_calls"] == 1


def test_verify_kind_does_not_fire_on_mentions():
    assert cc.verify_kind("pytest -q") == "test"
    assert cc.verify_kind("python3 -m pytest tests") == "test"
    assert cc.verify_kind("grep -E 'a|pytest' out.txt") is None
    assert cc.verify_kind("cat tests/test_x.py") is None
    assert cc.verify_kind("cd /tmp && gh api x | base64 -d > README.md") == "vcs"
    assert cc.verify_kind("make build") == "build"
    assert cc.verify_kind("git status") == "vcs"


def test_history_crosscheck(tmp_path):
    session = write_session(tmp_path, [user("你好"), user("再来", prompt="p2")], name="sess1")
    history = tmp_path / "history.jsonl"
    history.write_text("\n".join(json.dumps(r, ensure_ascii=False) for r in [
        {"sessionId": "sess1", "display": "你好"},
        {"sessionId": "sess1", "display": "再来"},
        {"sessionId": "sess1", "display": "/model"},
    ]) + "\n", encoding="utf-8")
    doc = cc.load_session(session, opts())
    check = cc.history_check(doc, cc.load_history(tmp_path))
    assert check["matched"] == 2 and check["session_only"] == 0
    assert check["history_only"] == 1 and check["history_only_samples"] == ["/model"]


def test_zstd_and_plain_are_both_readable(tmp_path):
    zstandard = pytest.importorskip("zstandard")
    plain = write_session(tmp_path, [user("hi"), assistant("yo")], name="plain")
    packed = tmp_path / "packed.jsonl"
    packed.write_bytes(zstandard.ZstdCompressor().compress(plain.read_bytes()))
    assert cc.load_session(packed, opts())["counts"]["human_inputs"] == 1


def test_episode_schema_matches_method_doc(tmp_path):
    records = [user("第一问"), assistant("答一", uuid="a1"), user("第二问", prompt="p2"),
               assistant("答二", uuid="a2")]
    doc = cc.load_session(write_session(tmp_path, records), opts())
    episode = doc["episodes"][1]
    for field in ("seq", "time", "turn", "user", "agent_before", "tools", "agent_after", "tools_after"):
        assert field in episode, field
    assert doc["episodes"][0]["agent_before"] == ""   # 没有「前」的是新任务
