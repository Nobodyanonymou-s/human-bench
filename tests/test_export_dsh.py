"""Tests for the DSH session adapter (`export_dsh.py`).

DSH sessions are zstd-compressed JSONL: `{type, seq, time, data}` per line.
Fixtures follow the real DSH 0.3.0-rc.2 shapes: tool calls carry a JSON-string
`arguments`, tool results live in `data.message.content`, and calls are paired
by `callId`.
"""
from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

REPO = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO / "scripts"))

import export_dsh as dsh  # noqa: E402


def opts(**kwargs):
    defaults = dict(agent_mode="final", no_evidence=False, max_text=4000,
                    max_cmd=200, max_result=300)
    defaults.update(kwargs)
    return SimpleNamespace(**defaults)


def ev(rtype, seq, data=None, time="2026-12-01T00:00:00Z"):
    return {"type": rtype, "seq": seq, "time": time, "data": data or {}}


def user_message(text, seq, kind="user", time="2026-12-01T00:00:00Z"):
    return ev("user/message", seq, {"source": {"kind": kind},
                                    "content": [{"type": "text", "text": text}]}, time)


def assistant_message(text, seq):
    return ev("assistant/message", seq, {"message": {"content": [{"type": "text", "text": text}]}})


def build(records, tmp_path, name="session-1", compress=True):
    path = Path(tmp_path) / name / "session.v4.jsonl"
    path.parent.mkdir(parents=True, exist_ok=True)
    payload = "".join(json.dumps(r, ensure_ascii=False) + "\n" for r in records).encode("utf-8")
    if compress:
        zstandard = pytest.importorskip("zstandard")
        payload = zstandard.ZstdCompressor().compress(payload)
        path = path.with_suffix(".jsonl.zstd")
    path.write_bytes(payload)
    return path


def rich_session():
    """两个真人 turn，中间夹一条记忆注入；第二个 turn 有工具调用与结果。"""
    return [
        ev("turn/start", 1, {"turn": "t1"}),
        user_message("帮我看看这个报错", 2),
        ev("user/message", 3, {"source": {"kind": "node-memory"},
                               "content": [{"type": "text", "text": "用户偏好：先看日志"}]}),
        assistant_message("先查日志", 4),
        # DSH 0.3.0-rc.2 的真实形态：arguments 是 JSON 字符串，
        # result 在 data.message.content[].text 里。
        ev("tool/call", 5, {"name": "bash", "callId": "call-1",
                            "arguments": "{\"command\": \"tail -n 50 app.log\"}"}),
        ev("tool/result", 6, {"message": {
            "role": "tool", "toolCallId": "call-1",
            "content": [{"type": "text", "text": "ValueError: bad chunk"}],
        }}),
        ev("turn/end", 7, {"turn": "t1"}),
        ev("turn/start", 8, {"turn": "t2"}),
        user_message("断言写错了，改成校验状态码", 9, time="2026-12-01T00:05:00Z"),
        assistant_message("改好了", 10),
        ev("turn/end", 11, {"turn": "t2"}),
        # 夜读 / 定时记忆整理：写在会话尾部，不该顶掉人看到的回答
        ev("turn/start", 12, {"turn": "t3"}),
        user_message("夜间整理：本轮要点……", 13, kind="schedule"),
        assistant_message("【记忆已整理】", 14),
        ev("turn/end", 15, {"turn": "t3"}),
    ]


def test_only_source_kind_user_becomes_an_episode(tmp_path):
    doc = dsh.load_session(build(rich_session(), tmp_path), opts())
    assert [ep["user"] for ep in doc["episodes"]] == ["帮我看看这个报错", "断言写错了，改成校验状态码"]
    counts = doc["counts"]
    assert counts["human_inputs"] == 2
    assert counts["injections"] == 2            # node-memory + schedule
    assert counts["injection_sources"] == {"node-memory": 1, "schedule": 1}


def test_night_job_output_does_not_become_agent_before(tmp_path):
    """DSH 的定时记忆整理会顶掉真正回答，必须靠 turn/start 隔离。"""
    doc = dsh.load_session(build(rich_session(), tmp_path), opts())
    assert doc["episodes"][1]["agent_before"] == "先查日志"
    assert "记忆已整理" not in (doc["episodes"][1]["agent_after"] or "")
    assert doc["episodes"][1]["agent_after"] == "改好了"


def test_agent_before_takes_previous_human_turn_only(tmp_path):
    doc = dsh.load_session(build(rich_session(), tmp_path), opts())
    first = doc["episodes"][0]
    assert first["agent_before"] == ""          # 没有「前」的是新任务
    assert first["tools"] == [] and first["tool_evidence"] == []


def test_turn_start_grouping_and_tool_evidence(tmp_path):
    doc = dsh.load_session(build(rich_session(), tmp_path), opts())
    second = doc["episodes"][1]
    assert second["seq"] == 9 and second["turn"] == 2
    assert second["tools"] == ['bash: {"command": "tail -n 50 app.log"}']
    evidence = second["tool_evidence"]
    assert evidence[0]["name"] == "bash"
    assert evidence[0]["result"] == "ValueError: bad chunk"


def test_parallel_tool_results_pair_by_call_id(tmp_path):
    records = [
        ev("turn/start", 1, {"turn": "t1"}),
        user_message("先读两份文件", 2),
        ev("tool/call", 3, {"name": "read", "callId": "call-a", "arguments": "{}"}),
        ev("tool/call", 4, {"name": "read", "callId": "call-b", "arguments": "{}"}),
        ev("tool/result", 5, {"message": {
            "role": "tool", "toolCallId": "call-b",
            "content": [{"type": "text", "text": "B"}],
        }}),
        ev("tool/result", 6, {"message": {
            "role": "tool", "toolCallId": "call-a",
            "content": [{"type": "text", "text": "A"}],
        }}),
        ev("turn/end", 7, {"turn": "t1"}),
        ev("turn/start", 8, {"turn": "t2"}),
        user_message("然后呢", 9),
        ev("turn/end", 10, {"turn": "t2"}),
    ]
    doc = dsh.load_session(build(records, tmp_path, name="pair"), opts())
    evidence = doc["episodes"][1]["tool_evidence"]
    assert [e["result"] for e in evidence] == ["A", "B"]


def test_agent_mode_all_restores_legacy_behaviour(tmp_path):
    records = [
        ev("turn/start", 1, {"turn": "t1"}),
        user_message("第一问", 2),
        assistant_message("先说一下思路", 3),
        assistant_message("这是最终回答", 4),
        ev("turn/end", 5, {"turn": "t1"}),
        ev("turn/start", 6, {"turn": "t2"}),
        user_message("第二问", 7),
        ev("turn/end", 8, {"turn": "t2"}),
    ]
    path = build(records, tmp_path, name="s2")
    final = dsh.load_session(path, opts())["episodes"][1]
    every = dsh.load_session(path, opts(agent_mode="all"))["episodes"][1]
    assert final["agent_before"] == "这是最终回答"
    assert every["agent_before"] == "先说一下思路\n\n这是最终回答"


def test_plain_jsonl_and_zstd_read_identically(tmp_path):
    compressed = dsh.load_session(build(rich_session(), tmp_path, name="zipped"), opts())
    plain = dsh.load_session(build(rich_session(), tmp_path, name="plain", compress=False), opts())
    assert [ep["user"] for ep in compressed["episodes"]] == [ep["user"] for ep in plain["episodes"]]
    assert compressed["counts"]["human_inputs"] == plain["counts"]["human_inputs"]


def test_records_outside_turns_are_counted_not_dropped_silently(tmp_path):
    records = [user_message("游离消息", 1)]          # 没有 turn/start 包着
    doc = dsh.load_session(build(records, tmp_path), opts())
    assert doc["counts"]["records_outside_turn"] == 1
    assert doc["counts"]["human_inputs"] == 0


def test_session_id_comes_from_the_parent_directory(tmp_path):
    """文件名到处都一样（session.v4.jsonl.zstd），会话标识只能取父目录。"""
    a = build(rich_session(), tmp_path / "w1", name="session-111")
    b = build([ev("turn/start", 1, {"turn": "t"}),
               user_message("另一条会话", 2),
               ev("turn/end", 3, {"turn": "t"})], tmp_path / "w1", name="session-222")
    episodes = (dsh.load_session(a, opts())["episodes"] + dsh.load_session(b, opts())["episodes"])
    assert {ep["sid"] for ep in episodes} == {"session-111", "session-222"}
    assert dsh.load_session(a, opts())["project"] == "w1"


def test_plain_jsonl_and_zstd_share_the_same_session_id(tmp_path):
    zipped = dsh.load_session(build(rich_session(), tmp_path / "w", name="session-9",
                                    compress=True), opts())
    plain = dsh.load_session(build(rich_session(), tmp_path / "w", name="session-9",
                                   compress=False), opts())
    assert zipped["session"] == plain["session"] == "session-9"


def test_inventory_cli(tmp_path):
    build(rich_session(), tmp_path, name="alpha")
    result = subprocess.run(
        [sys.executable, str(REPO / "scripts" / "export_dsh.py"),
         str(tmp_path / "alpha"), "--inventory"],
        check=True, capture_output=True, text=True, encoding="utf-8")
    assert "TOTAL" in result.stdout
    assert "2" in result.stdout            # human inputs
