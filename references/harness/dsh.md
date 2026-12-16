# DSH（DeepSeek Harness）会话映射

适配器：`scripts/export_dsh.py`。输出字段与 Claude Code 适配器一致，后面的标注、算率、命名、报告都复用。

## 1. 会话在哪

| 东西 | 路径 |
|---|---|
| 会话文件 | `~/.dsh/sessions/<workspace>/session-<id>/session.v4.jsonl.zstd` |
| 记录形态 | zstd 压缩的 JSONL，按 `seq` 排序，每条 `{type, seq, time, data}` |

需要 `zstandard`（只有 DSH 要装）：`pip install zstandard`。未压缩的 `.jsonl` 也能读，按文件头自动判断。

```bash
python scripts/export_dsh.py ~/.dsh/sessions/<workspace> --inventory     # 先看有什么
python scripts/export_dsh.py <session.v4.jsonl.zstd> -o episodes.json
```

## 2. 事件映射

| 通用概念（`method.md` §1.1） | DSH 事件 | 取值 |
|---|---|---|
| 真人输入 | `user/message` | `data.source.kind == "user"` 才算；文本取 `data.content[]` 的 `text` 块 |
| Agent 输出 | `assistant/message` | `data.message.content` |
| 工具调用 | `tool/call` | `data.name` + 入参 |
| 工具结果 | `tool/result` | 见 §5 |
| 轮次 | `turn/start` / `turn/end` | `data.turn` |
| 步骤 | `step/start` / `step/end` | 比 turn 更细，目前不用 |
| 人审 | `approval/asked` / `approval/decided` | 只计数 |
| 交付 / 改动 | `deliverables/presented` / `workspace/changes` | 只计数 |

## 3. 只留真人输入

`role=user` 不够，必须看 `data.source.kind`。已知注入来源：

- `node-memory`（记忆）、`agent-instructions`、`runtime-context`、`skill-catalog`、`time-context`、`schedule`

实测一条长会话里 70% 以上的 `user/message` 可能是注入；32 条标记为 user 的消息里只有 16 条来自人（`method.md` §1.2）。**不过滤，分母就错。**

适配器的规则是白名单：`source.kind == "user"` 才进 episode，其余一律计为注入（`injection_sources` 里能看到每种来源各多少条，便于复核有没有误杀）。

## 4. turn 切分

按 `turn/start` / `turn/end` 分组，`agent_before` 取**上一个含真人输入的 turn** 的最终文本。

这条不能省：DSH 的定时记忆整理 / 夜读会在会话尾部写 assistant 消息，如果用「最近一条 assistant 文本」当 `agent_before`，人真正看到的回答会被顶掉。

`--agent-mode all` 可以改回取该 turn 的全部 assistant 文本（旧脚本的行为）；默认 `final` 对应 `method.md` §1.3 的「同轮 Agent 最终文本」。

## 5. 工具证据

`tool/call` 的入参在 `arguments`（JSON 字符串），`tool/result` 的文本在 `data.message.content[].text`；工具结果按 `callId` 配对，找不到才退回「该 turn 内最近一个还没结果的调用」。`input/args`、`output/result` 等旧字段仍保留为兼容兜底。

> 已在 **DSH 0.3.0-rc.2** 的真实会话上验证（2026-12-16）：`tool/call.arguments` 能解析成入参，`tool/result.data.message.content` 能取出可读文本，并行工具按 `callId` 正确配对。若 DSH 以后改字段，先看 `tool_evidence[].result` 是否可读，再改 `export_dsh.py` 的 `result_text()`。

## 6. 和 Claude Code 适配器的差异

| | DSH | Claude Code |
|---|---|---|
| 会话位置 | `~/.dsh/sessions/<workspace>/session-<id>/` | `~/.claude/projects/<cwd-slug>/<session-id>.jsonl` |
| 压缩 | zstd（需要 `zstandard`） | 明文 JSONL |
| 记录结构 | `{type, seq, time, data}` | 字段直接挂在记录上 |
| 真人输入判定 | `data.source.kind == "user"`（白名单） | 排除法：无 `toolUseResult`、非 `isMeta`、非注入标签…（黑名单） |
| 排队消息 | — | 在 `attachment{queued_command, commandMode:"prompt"}` 里，漏了会少算 |
| turn 边界 | `turn/start` | `promptId` |
| 后台输出污染 | 定时记忆整理 / 夜读 | 后台任务通知（走 `agent_side_before`） |
| 上下文断点 | — | `compact_boundary`，另标 `gap_hours` |
| 额外依赖 | `zstandard` | 无 |

两边都产出同一套 episode 字段，所以 `aggregate_labels.py` / `type_label.py` / `report.py` 不用改。

## 7. 已知限制

- 字段兼容以 **DSH 0.3.0-rc.2** 为准；更早的版本用旧 `input/output` 形态，适配器也保留了兜底。
- `step/start`、`approval/*`、`deliverables/*` 目前只计数，不进 episode。要做「谁批准了什么」「交付是否被改回」，得再解析这几类事件。
- 没有做 `~/.claude/history.jsonl` 那样的独立账本交叉校验 —— DSH 侧目前没有等价数据源，`injection_sources` 是唯一的复核入口。
