---
name: human-bench
description: 分析人机协作会话记录，计算「超越 Agent」的 A 族纠正/验证指标与 B 族方向/建模/取舍/验证评分，生成会话评测报告与角色命名；含 A-style（粗放/精细）L1 检查粒度代理、A-style×B 8 个风格词。用户要分析 Claude Code（~/.claude/projects 会话）、DSH 或其它 harness 的历史会话、问“我的纠正率/人类 bench/超越 Agent”、要做 A/B 分型、循环模式、输入气象、A-style 或角色命名时使用；也支持已有 A/B 指标、只要类型和 label 的轻量路径。
---

# Human bench：会话记录测评 + 协作角色

先过滤噪音、收紧分母；A 族看纠正/验证，B 族看方向/建模/取舍/验证。报告开头的类型卡角色名 = **36 个 A×loop 主型角色** × **8 个 A-style×B 风格词**。

## 先读什么

- `references/method.md`：完整方法（数据、切分、A 族标注、B 族提示词、回溯、模板）。
- `references/report-format.md`：报告版式（带注释模板）：类型卡 → 你是谁 → 分型描述 → 数据图示 → 高光与盲区 → 一句结论。
- `references/type-system.md`：A 六型 / B 四象限 / loop 六模式 / A-style / 8 风格词。
- `references/naming-system.md`：36 个主型角色 + 8 个风格词 + 最终 label。
- `references/characters.md`：36 个 A×loop 主型的固定角色名与一句描述。
- `references/loop-and-input.md`：loop 六模式；input/health 的口径（目前不进入 label）。
- `references/a-style.md`：A-style（粗放/精细）的 L1 文本代理、标注口径与 8 个 B 组合词。
- `references/harness/claude-code.md` + `scripts/export_claude_code.py`：Claude Code 的会话路径、真人输入判定、turn 切分与工具证据；`~/.claude/projects` 直接可跑。
- `references/harness/dsh.md` + `scripts/export_dsh.py`：DSH 的会话路径、`source.kind` 白名单、`turn/start` 切分；需要 `zstandard`。
- `scripts/aggregate_labels.py`：把标注结果（A/B/A-style/loop）聚合成 metrics JSON，并算出报告要的原始率与 N。
- `scripts/report.py`：从 metrics 出报告骨架，数字与表格自动填，分析说明留空槽给 Agent。
- `scripts/sample_review.py`：按会话分层抽样出复核表，回收后算一致率（一致 / 差一档 / 不一致）。
- `scripts/type_label.py` + `data/type-config.json` + `data/characters.json`：由 metrics JSON 算主型、B、A-style、最终 label。
- `scripts/a_style.py`：由 L1 反馈标注算 A-style。

## 输入路径（不要一律跑全量）

| 用户给的东西 | 怎么走 |
|---|---|
| 会话文件/会话目录，且没有指标 | 完整流程：导出 → 过滤 → A/B 标注 → 算率 → loop/A-style → 算类型与角色 |
| 已经有一份指标 JSON | 只跑 `type_label.py`；不要重做标注 |
| 一份现成报告，只要补彩蛋 | 从报告里取 A 的 `self_check` 计数、B 的 D/M/T/V 均分、loop mode，以及 L1 的 A-style，跑脚本，把 label 加到末尾 |
| 只有几个用户数据、要排分布 | 先收 cohort 的 Dr/An 阈值（中位数/三分位），再批量算；不要用单会话 2.0 阈值直接排名 |
| 要「整体 / 跨会话汇总」 | 按 §5.1 先在原始输入层聚合 A/B/A-style/loop，再出整体 label；整体原始指标先写，逐会话表只作附录 |

脚本链路（两个 harness 都一样，只有第一步不同）：

```bash
# 1) 导出 + 清单（Claude Code / DSH 二选一）
python scripts/export_claude_code.py ~/.claude/projects/<project> -o episodes.json --inventory --json > inventory.json
python scripts/export_dsh.py <会话.v4.jsonl.zstd> -o episodes.json
# 2) 标注：把 episodes.json 连同 §2 / §3.1 / §8 的提示词交给 Agent，逐条填字段
# 3) 聚合成分母收紧后的 metrics（含报告要的原始率与 N）
python scripts/aggregate_labels.py labels.json --episodes episodes.json -o metrics.json
# 4) 出类型与角色
python scripts/type_label.py metrics.json
# 5) 抽检：出复核表 -> 人填 reviewer_* -> 算一致率
python scripts/sample_review.py labels.json --episodes episodes.json \
    --inventory inventory.json --size 10 --out-sheet review.md --out-json review.json
python scripts/sample_review.py --score review.json --score-out review-score.json --reviewer "人工抽检"

# 6) 出报告骨架：数字自动填（含抽检一行），分析说明由 Agent 写
python scripts/report.py metrics.json --inventory inventory.json \
    --review review-score.json -o report.md
```

## 1. 取数与过滤

**先按 harness 取用**：两个现成适配器，输出同一套 episode 字段，后面的标注/算率/命名/报告完全复用。只用其中一个 harness 就只读对应那行。

| harness | 会话在哪 | 适配器 | 细节文档 |
|---|---|---|---|
| Claude Code | `~/.claude/projects/<cwd-slug>/<session-id>.jsonl` | `scripts/export_claude_code.py` | `references/harness/claude-code.md` |
| DSH | `~/.dsh/sessions/<workspace>/session-<id>/session.v4.jsonl.zstd` | `scripts/export_dsh.py` | `references/harness/dsh.md` |
| 其它 harness | — | 照 `method.md` §1 写一个适配器 | `method.md` §1.1 / §1.3 |

```bash
# Claude Code（明文 JSONL，无需额外依赖）
python scripts/export_claude_code.py --inventory --since 30d                     # 先看有什么会话
python scripts/export_claude_code.py ~/.claude/projects/<project> -o episodes.json

# DSH（zstd 压缩，需要 pip install zstandard）
python scripts/export_dsh.py ~/.dsh/sessions/<workspace> --inventory
python scripts/export_dsh.py <session.v4.jsonl.zstd> -o episodes.json
```

两个适配器共同守的两条底线（**不能省**）：

- **必须只留真人输入**：看消息来源，不能只看 `role=user`。
  - Claude Code 是**排除法**：`toolUseResult` 是工具结果、`isMeta` 是元消息、`<system-reminder>` / `<command-*>` 是注入、`attachment` 整类都是注入；**排队消息只存在 `attachment{type:"queued_command", commandMode:"prompt"}` 里**，漏了就会少算真人输入。`/clear` `/model` 这类 UI 命令不算，`/review` 这类技能命令算。
  - DSH 是**白名单**：`data.source.kind == "user"` 才算，其余（node-memory、agent-instructions、runtime-context、skill-catalog、time-context…）全是注入。实测一条长会话里 70% 以上的 `user/message` 可能是注入。
  - 交叉校验：Claude Code 拿 `~/.claude/history.jsonl`（人敲的每一行）；DSH 侧没有等价账本，只能看 `injection_sources` 有没有误杀。`session_only` 必须为 0。
- **必须按 turn/thread 切**：不要用「最近一条 assistant 文本」当 `agent_before`。
  - Claude Code 按 `promptId` 切；带新 `promptId` 的注入（后台任务通知）会把 Agent 的输出顶到最后一段，适配器把它放进 `agent_side_before`，不占用 `agent_before`。
  - DSH 按 `turn/start` 切；定时记忆整理/夜读同样会顶掉真正回答。
  - compaction / 长间断之后「前」不可信：Claude Code 适配器标 `boundary`（compaction）与 `gap_hours`（`--max-gap` 可断开）。
- 其它 harness 至少归一成：`seq / time / turn / user / agent_before / tools / agent_after / tools_after`。

## 2. A 族（纠正/验证）

按 `method.md` §2 的标注表逐条标：`human_kind`、`corr_type`、`self_check`、`positive`、`beyond`。先过滤再算率：

- 分母先收紧：注入、寒暄、确认、纯执行不进；`style` 不计收益。
- **主看 `self_check = ran_and_missed`**：人纠正发生在「Agent 跑了验证但仍漏」的比例。
- `positive` 只证明「改完测试绿/验收过」，叫**实现验收率**，不要叫有效纠正率。
- 算率时同时报 N（真人输入数、非 style 纠正数、候选纠正数）；不要把 `ran_and_missed / 纠正` 说成「拦下了多少缺陷」。
- 标注结果交给 `aggregate_labels.py` 聚合：它同时算分母（真人输入 / 可纠正输入 / 候选纠正）与各率（纠正率、实现验收率、有效纠正率、误纠率、超越率、兜底率），逐项带 N。`human_kind` 用 `new/correct/question/accept/constrain` 之外的值（如 `confirm`、`chitchat`、`other`）就表示这条不进分母。

## 3. B 族（方向/建模/取舍/验证）

按 `method.md` §3.1 的提示词：只入「真的改变了目标、口径、计划或判断」的输入；给 `direction / modeling / tradeoff / verification` 之一打分（0/1/2）+ evidence + changed_plan + assumptions + agent_default_guess + confidence + outcome。

- 轻量模式（只跑 category/score/confidence/outcome）要在报告里写明，不能把 assumptions 的占位当结论。
- 抽 10–20% 人工复核（`sample_review.py` 分层抽样 + 打分）；低置信必看，用 `--force sid:seq` 强制纳入。
- **标注者和复核者最好不是同一个 Agent**；只能自检时要在报告里写明「自检，非人工抽检」。
- B 分是「决策记录质量」，不是「方向最终对不对」；结果对不对要靠 outcome 回填。

## 4. 主型、B 与最终 label

**主型 = A × loop（36 个）**

- A 六型（默认 `self_check`）：`A1/A2/A3/A12/A13/A23`，形容词是 `眼尖的 / 较真的 / 实干的 / 保守的 / 周全的 / 警觉的`。
- loop 六模式：`navigator / deputy / technician / scholar / autopilot / inspector`，形容词是 `探路的 / 协作的 / 执行的 / 求知的 / 托付的 / 验收的`。
- 每个 A×loop 组合有一个固定角色名，查 `data/characters.json`；**不由模型临时生成 character**。36 个名字先到先得，不改名；`A23×technician = 执法者`。
- A 计数为 0 或 loop 缺失 → 不出主型角色。

**B 与 A-style 只做亚型**

- B 四象限：`Dr+An+` 统筹的；`Dr+An-` 决断的；`Dr-An+` 审慎的；`Dr-An-` 灵性的。B 不再单独做主型，也不再单独生成 character。
- A-style：`粗放` / `精细`，由 L1 文本代理计算；见 §8。
- A-style × B = **8 个风格词**（`A_style.words`）：
  - 粗放×统筹 草莽的；粗放×决断 武断的；粗放×审慎 粗中有细的；粗放×灵性 野兽般的。
  - 精细×统筹 织网的；精细×决断 精准的；精细×审慎 绣花的；精细×灵性 精灵般的。
- **最终 label = 风格词 + 主型角色**，例如 `野兽般的猎人`、`织网的大厨`。A-style 未定或 B 缺失时只出主型角色名；不退回 core/六组。
- 36 主型 × 8 风格 = **288** 个完整组合；`input`/`health` 暂不进入 label。

**metrics JSON 示例**

```json
{
  "A": {"counts": {"ran_and_missed": 8, "ran": 3, "none": 23}},
  "B": {"n": 71, "means": {"direction": 1.26, "modeling": 1.42, "tradeoff": 1.20, "verification": 1.25}},
  "loop": {"mode": "inspector"},
  "A_style": {"style_code": "fine", "n": 62, "fine_score": 0.629},
  "cohort": {"dr_threshold": 2.35, "an_threshold": 2.60}
}
```

运行：

```bash
python scripts/type_label.py metrics.json
# 或把 a_style.py 的 overall 结果单独传进来：
python scripts/type_label.py metrics.json --a-style-json astyle-result.json
```

这份 metrics 通常由 `aggregate_labels.py` 从标注结果生成，不用手写；跨会话整体分析加 `--by-session --cohort median`，逐会话表与相对阈值一起出。

输出：`label`、`character`、`character_description`、`style_word`、`main_code`、`subtype_code`、`formal_code`、`A`、`B`、`A_style`、`loop`、`input`、`health`、`provisional`。`provisional=true` 时在报告里写「小样本/某段缺数据」。

### Dr/An 分型集中

如果报告里 `Dr+An+` 的人特别多，先别改标签含义：

- 0–2 分里 `1` 是「有但不完整」的默认分，两个均值相加天然常 ≥ 2.0。
- 多人/公司内部分析：用同一批人的 `Dr`、`An` 中位数（或三分位）写进 metrics 的 `cohort`，用相对阈值；单会话保持 2.0，但标「未校准」。
- 永远同时报原始 `Dr`、`An` 与阈值；不要为了让分布好看而偷偷改阈值。

## 5. 写报告

**先按版式写主体，再用脚本填数字。** 报告正文优先按 `references/report-format.md` 的带注释模板组织：类型卡 → 你是谁 → 分型描述 → 数据图示 → 高光与盲区 → 一句结论。

- 标题用 `你的agent协作风格：{角色名}`；A-style 未定或 B 缺失时只写主型角色名。
- 图表指标名全部用中文；不写 `A1/A2`、`direction`、`item`、`deputy` 这类代码或英文名。
- 不用“不是……而是……”或“不是……，是……”的对照句式；一句话要么正面，要么反面。
- 一句结论放全文最后，结论之后不再写正文。
- 数据图示用中文标签的 `text` 代码块柱状图；四张：纠错落点 / 方向与分析 / 检查粒度 / 分工模式。
- “你是谁” 3–5 段；“分型描述”写五段（A / loop / A-style / B / 合起来）；每段尽量落一个数字或类型词。
- 语气可以轻松；角色名只是趣味标签，不写成能力排名或人格诊断。

`scripts/report.py` 仍然负责数字底账：配置、整体原始指标、A/B/A-style/loop、角色命名和逐会话附录，并在口径不一致、阈值退化、样本不足处自动打 ⚠。**把它的数字重排进上面的模板，不要把脚本输出直接当最终报告。**

```bash
python scripts/export_claude_code.py --inventory --json > inventory.json
python scripts/report.py metrics.json --inventory inventory.json -o report.md
```

然后把脚本里的数字和告警搬进模板；数字不要重算，也不要改脚本填的格子（要改就重跑脚本）。

- 叙述里的判断要指向具体图/数字；把「实现验收率」和「有效纠正率」分开说；A 族当前主指标写 `self_check=ran_and_missed`。
- 脚本里的 `⚠` 与 `provisional` 必须在叙述里接住，不能跳过。
- 逐项原始表放在数据底账或附录；主报告保持类型卡 → 图表 → 一句结论的阅读顺序。

label 是角色命名，不替代指标，也不是人格/能力判定。

### 5.1 整体 vs 逐会话（必须优先）

用户要「整体 / 跨会话 / 汇总」时，先在原始输入层把所选会话聚合成一个整体，再算一次主型；**不能只给逐会话表，也不能因为 loop 混合就拒绝合成总角色**。

- **A**：所有会话的 A 计数相加后按 A 规则重判，不要平均每个会话的 A 百分比。
- **B**：把所选会话的 B 条目合在一起算均分与 Dr/An；不能只平均各会话的 B 型。原始条目缺失时，至少按条目数加权并写明。
- **A-style**：把所选会话的全部 feedback 放一起重新算 `fine_score`，不能平均各会话的风格。
- **loop**：按 episode 数或真人轮数加权算分布，取最大项作为整体 loop；没有过半就标 `mixed / dominant X`，**仍用该项算 A×loop**。
- **label**：照常 `风格词 + 主型角色`；整体结果必须先写，逐会话表只能作为附注。
- **原始统计也整体**：整体取数/过滤（会话数、真人输入、注入、events、tool calls）、A 计数与比例、B 各类 n+均分、A-style 的 detail/evidence/fine_score、loop 加权占比都放底账；主报告按 `report-format.md` 把整体图表放在类型卡之后，逐会话原始表只放附录。
- 边界照实标：aggregate 后 A/B/A-style 的样本量、阈值边界、是否未校准。

多会话时脚本这么走（`aggregate_labels.py` 就是按上面这几条实现的）：

```bash
# 一次导出全部会话，episodes 带 sid；要逐会话文件就换 --out-dir
python scripts/export_claude_code.py ~/.claude/projects -o episodes.json
python scripts/export_claude_code.py --inventory --json --since 90d > inventory.json   # 整体原始指标

# 全部会话的标注放一个目录，整体 + 逐会话附录 + 相对阈值一次出
python scripts/aggregate_labels.py labels/ --episodes episodes.json \
    --by-session --cohort median -o metrics.json
python scripts/type_label.py metrics.json
```

- 整体指标是**原始行合并**算出来的，逐会话表在同一份 metrics 的 `sessions` 里，只能当附注。
- loop 若按会话给（而不是逐条标），用 `--loop-file sid→mode`；配合 `--episodes` 会按 episode 数加权，`loop.weighting` 写明用的是哪种权重。
- 单人跨会话的 `--cohort median` 拿**会话**当 cohort 单位，只能看分布形态；跨人比较要按人分组，别拿会话数当人数。

## 6. loop 与 input/health

- **loop 已升级为主型维度**，不再是可选扩展。一个 task 可以混合多个模式，取**主模式**（占比最高）计入 A×loop；报告可显示前 2 个占比。不要只看一句用户话判定。
- **input**：当前会话的心情/输入气象，暂不进入 label；**health**：循环健康度/动作提示，也暂不进入 label。两者可留作报告附注。
- 具体 mode 判定和可选 input/health 字段见 `references/loop-and-input.md`。

## 7. 边界

- 不要把 A 与 B 合成一个「人类分」；一个是事后验收，一个是事前决策记录。
- `adopted` 只表示会话内落地，不等于事后正确。
- 单条会话不能给别人排名；要跨人比，至少固定任务、同配置、有 agent-only 对照。
- 如果用户问的是「怎么证明我比 Agent 强」，先回答「这份数据能证明哪一格（`ran_and_missed`），不能证明哪几格」。

## 8. A-style（检查粒度，L1 代理）

- A 六型量「纠错落在哪」；A-style 量「反馈表达有多粗」，两根轴可以交叉。
- 取 **所有 feedback**：`accept` / `correct` / `constrain`。只取 A library 会高估精细（同一批数据 A-only fine_score 0.82，全 feedback 0.63）。
- 每条 feedback 加 `detail_level`（outcome / local / item）和 `evidence`（none / artifact / criterion / artifact+criterion），见 `references/a-style.md`。
- 聚合：`fine_score = (item + 0.5*local) / n`；`A-style = 粗放 if fine_score < 0.5, 精细 if >= 0.5`；`n < 5` 记「未定」。
- 这是 L1 文本代理，不是实际检查；真实检查需要人侧 view / rerun 埋点。
- `A-style × B` 出 8 个亚型词：粗放×统筹 草莽的、粗放×决断 武断的、粗放×审慎 粗中有细的、粗放×灵性 野兽般的；精细×统筹 织网的、精细×决断 精准的、精细×审慎 绣花的、精细×灵性 精灵般的。
- 运行：`python scripts/a_style.py --input feedback-labels.csv`。
