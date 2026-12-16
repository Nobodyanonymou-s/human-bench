# Claude Code 会话映射

把 [`method.md`](../method.md) §1 的通用概念对到 Claude Code 的实际字段。导出脚本是 `scripts/export_claude_code.py`，输出字段与 DSH 导出完全一致，后面的标注/算率/命名不用改。

## 1. 会话在哪

| 东西 | 路径 |
|---|---|
| 会话主文件 | `~/.claude/projects/<cwd-slug>/<session-uuid>.jsonl` |
| 子代理 transcript | `~/.claude/projects/<cwd-slug>/<session-uuid>/subagents/agent-<id>.jsonl` |
| 真人输入账本 | `~/.claude/history.jsonl`（`display` / `sessionId` / 毫秒时间戳） |
| 配置目录 | `$CLAUDE_CONFIG_DIR`，未设则 `~/.claude` |

`<cwd-slug>` 是工作目录把 `/` 换成 `-`，例如 `/home/armstrong` → `-home-armstrong`。

> ⚠ **会话文件会被自动清理**：Claude Code 默认只保留 30 天（`cleanupPeriodDays`），到期的会话直接从磁盘删掉。本机实测过一次 —— 一条 11-16 的会话在 12-16 当天消失，重跑导出时少了 7 条标注能对上的 episode。所以：**要分析旧会话就先导出**（`episodes.json` 落盘后就不依赖原文件了），或者在 `~/.claude/settings.json` 里把 `cleanupPeriodDays` 调大。标注文件比 episodes 新时，`aggregate_labels.py` 会丢弃对不上的行并报警。

**两个环境坑**：shell 的 `$HOME` 和 Claude Code 实际用的配置目录可能不是同一个（本机 `$HOME=/root`，工作区在 `/home/armstrong`）；脚本默认读 `$CLAUDE_CONFIG_DIR` 或 `~/.claude`，也可以直接把会话路径当参数传进去。会话文件是未压缩 JSONL，`.jsonl.zstd` 也能读（需要 `zstandard`）。

```bash
# 全部会话的清单（会话数 / 真人输入 / 注入 / tool calls）
python scripts/export_claude_code.py --inventory --since 30d

# 导出一个 project 的全部会话
python scripts/export_claude_code.py ~/.claude/projects/-home-armstrong -o episodes.json

# 单会话 + 标注用的精简字段
python scripts/export_claude_code.py <session>.jsonl --trim -o episodes.json
```

## 2. 记录类型

一行一个 JSON 对象，`type` 决定用途：

| `type` | 是什么 | 怎么用 |
|---|---|---|
| `user` | 真人输入 **或** 工具结果 **或** 注入 | 见 §3，三者必须分开 |
| `assistant` | Agent 输出 | `message.content` 里 `text` / `thinking` / `tool_use` / `mcp_tool_use` |
| `attachment` | 上下文注入（token 提醒、skill 清单、**排队消息**…） | 见 §3 的 `queued_command` |
| `system` | `turn_duration` / `away_summary` / `local_command` / `compact_boundary` | 摘要类算注入，`compact_boundary` 当上下文断点 |
| `ai-title` | 会话标题 | 报告里当会话名 |
| `mode` / `permission-mode` / `atis-latch` | 权限与模式 | 进「工作配置」记录 |
| `file-history-snapshot` / `file-history-delta` | 文件快照 | 目前不用 |
| `queue-operation` / `last-prompt` / `cost-state` | 队列与提示记录 | 交叉核对用 |

## 3. 只留真人输入

`role=user` 远远不够。一条长会话里 `user` 类记录中**绝大多数不是人说的话**（本机实测：26 条真人输入 vs 444 条注入与工具结果）。判定顺序：

| 判定 | 字段 | 结果 |
|---|---|---|
| 子代理 | `isSidechain: true` | 排除（要算工具就 `--include-sidechain`） |
| 元消息 | `isMeta: true` | 排除（如「Continue from where you left off.」） |
| 压缩摘要 | `isCompactSummary: true` | 排除 |
| 工具结果 | 有 `toolUseResult`，或 content 里有 `type: "tool_result"` | 排除，转成工具证据 |
| 注入标签 | 文本以 `<system-reminder>` / `<command-*>` / `<local-command-*>` / `<task-notification>` / `<caveat>` 开头 | 排除并计数 |
| 斜杠命令 | `<command-name>/x</command-name>` | `/clear` `/model` 这类 **UI 命令**排除；`/review PR 123` 这类**技能命令**算真人输入（`--include-slash` 可改） |
| 剩下的 | 字符串 content 或 `text` 块 | **真人输入** |

三个必须知道的坑：

1. **排队消息不是 `user` 记录**。人在 Agent 还在跑的时候打字，消息进队列，投递后只留在 `attachment{type: "queued_command", commandMode: "prompt"}` 里。漏了它，会话里就少掉几条真人输入（本机一条会话少 3 条）。`commandMode: "task-notification"` 的同结构记录是后台通知，算注入。
2. **`<system-reminder>` 会拼在真人文本后面**。脚本把它从文本里剥掉，但保留这条输入。
3. **只贴了图/文件**的输入没有文本，脚本用 `[附件]` 占位，保证它仍进分母。

## 4. turn 切分

Claude Code 没有 `turn/start`，用 **`promptId`**（一次用户提交一个）代替：

- 每条真人输入开一个 turn；同一条 `promptId` 的工具结果属于该 turn。
- 注入消息若带**新的** `promptId`，说明它自己触发了一段 Agent 工作（后台任务通知、UI 命令）——这段输出进 `side_assistant`，**不会**被当成「人当时看到的回答」。
- `compact_boundary` / `summary` 之后，上一轮回答已不在上下文窗口内，该 turn 的 `agent_before` 置空并标 `boundary: "compaction"`。

这条就是 DSH 那个「定时记忆整理把真正回答顶掉」的问题在 Claude Code 里的对应物，只是换成了后台通知。

## 5. 工具证据

`tool_use` 与 `tool_result` 靠 `tool_use_id` 配对（结果记录上还有 `sourceToolAssistantUUID` 指回发起点）。

| 工具 | 结果字段 |
|---|---|
| `Bash` | `stdout` / `stderr` / `interrupted` / `persistedOutputPath`；**没有 exit code 字段**，失败看 `content[].is_error` |
| `Edit` / `Write` | `filePath` / `structuredPatch` / `userModified` |
| `Read` | `file.filePath` + `file.content` |
| `Agent` | `agentId` / `status` / `outputFile` |
| `TaskOutput` / `TaskUpdate` | `task` / `statusChange` / `success` |
| `WebSearch` | `query` / `results` / `durationSeconds` |
| `mcp_tool_use` | 名字写成 `mcp__<server>__<tool>`，参数在 `input` |

`kind` 字段（`verify_test` / `verify_build` / `verify_lint` / `read` / `edit` / `run` …）**只是给标注者的阅读提示，不进任何计算**。它按命令段解析（引号内的内容先遮掉），所以 `grep -E 'a|pytest'` 不会被当成跑测试；`self_check` 仍由标注者判断。

子代理的工具调用默认不并入（只计数），`--include-sidechain` 时按时间窗并进父 turn，并带 `subagent` 标记。

## 6. 顺便把工作配置记了

[`method.md`](../method.md) §6.1 要求的配置字段，Claude Code 会话里现成可取：

| 配置 | 来源 |
|---|---|
| Harness / 版本 | 每条记录的 `version`（如 `2.1.263`）、`entrypoint` |
| 模型 + 参数 | `message.model`、顶层 `effort` |
| 权限与模式 | `permission-mode` 记录、`mode` 记录 |
| 工作目录 / 分支 | `cwd`、`gitBranch` |
| 会话名 | `ai-title` |

`--inventory --json` 一次全出。拿不到的（系统提示全文、skills 清单）标 `unknown`，不要补猜。

## 7. 多会话与长会话

Claude Code 的会话组织方式和 DSH 不太一样，多会话分析要注意三点：

1. **一次导出全部**：传 project 目录、`~/.claude/projects`、或 glob 都行；`--project` 限一个 project，`--since 7d/24h/2026-01-01` 限时间。每条 episode 带 `sid`（完整 sessionId），标注结果也带 `sid` 才能 join。
   - 要逐会话文件就 `--out-dir DIR`：每个会话一个 `<sid>.episodes.json`，外加 `index.json`（清单 + 汇总）。
   - 要分批喂给 Agent 就 `--batch-size N`。
2. **一条会话可能跨好几天**：`a80abdae` 是 16 轮、跨 8 天的会话。每条 episode 带 `gap_hours`（距上一轮的间隔），默认**保留** `agent_before`（人确实看得到上一轮回答），`--max-gap 24` 才按 `method.md` §1.3 的严格口径断开并标 `boundary: "gap"`。跨天会话不算多会话——它只是一条会话里的长间断。
3. **loop 权重**：多会话的 loop 分布必须按 episode 数加权。逐条标 `loop_mode` 时脚本自动按行计票；按会话给模式（`--loop-file`）时要带 `--episodes`，否则一条 16 轮会话和一条 1 轮会话同权。

```bash
python scripts/export_claude_code.py ~/.claude/projects --since 90d -o episodes.json
python scripts/aggregate_labels.py labels/ --episodes episodes.json --by-session --cohort median -o metrics.json
```

## 8. 交叉校验

`~/.claude/history.jsonl` 记的是**人敲进去的每一行**，与会话 transcript 相互独立，正好用来验证过滤：

- `history_only`：history 有、transcript 没有 —— 正常情况只有 `/model`、`/skills` 这类 UI 命令。
- `session_only`：transcript 有、history 没有 —— **必须是 0**，否则说明有注入被当成了人话。

`--inventory` 默认会做这项校验并给出样本。
