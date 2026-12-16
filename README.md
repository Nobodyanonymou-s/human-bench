# human-bench

一个给 **Claude Code** 和 **DeepSeek Harness (DSH)** 用的 skill：分析人和 Agent 的协作会话，算 A/B 指标，再按 A×loop 和 A-style×B 给协作角色命名。

这不是人格测试，也不是能力排名。角色名只是方法里的趣味标签。

## 结构

- **A 六型**：眼尖的 / 较真的 / 实干的 / 保守的 / 周全的 / 警觉的
- **loop 六模式**：探路的 / 协作的 / 执行的 / 求知的 / 托付的 / 验收的
- **主型 = A×loop**：36 个固定角色名，查表，不动态生成
- **B 四象限**：统筹的 / 决断的 / 审慎的 / 灵性的
- **A-style**：粗放 / 精细，L1 文本代理
- **A-style×B = 8 个风格词**：

| A-style \ B | 统筹的 | 决断的 | 审慎的 | 灵性的 |
|---|---|---|---|---|
| 粗放 | 草莽的 | 武断的 | 粗中有细的 | 野兽般的 |
| 精细 | 织网的 | 精准的 | 绣花的 | 精灵般的 |

最终 label = **风格词 + 主型角色**，例如 `野兽般的猎人`、`织网的大厨`。A-style 未定或 B 缺失时只出主型角色名。

用户要「整体 / 跨会话」时，先把 A 计数、B 条目、A-style feedback、loop 加权分布聚合，再出一个整体 label；逐会话结果只作附录。

## 仓库结构

方法与词表是共享的，**harness 相关的东西各自成包**，只用一个 harness 就只读一个：

```text
SKILL.md                       入口：路由 + 方法摘要 + 写报告的规矩
data/                          词表（A 六型 / B 四象限 / loop / 36 角色）
references/
  method.md                    方法本体（可单独分享）
  report-format.md             报告版式：带注释模板（类型卡 → 图表 → 一句结论）
  type-system.md               A/B/loop/A-style 定义
  naming-system.md             36 主型 + 8 风格词 + 最终 label
  characters.md                36 个角色速查表
  a-style.md                   L1 检查粒度代理
  loop-and-input.md            loop 六模式；input/health 口径
  harness/
    claude-code.md             Claude Code 会话映射（按需）
    dsh.md                     DSH 会话映射（按需）
scripts/
  export_claude_code.py        适配器：Claude Code（无额外依赖）
  export_dsh.py                适配器：DSH（需要 zstandard）
  aggregate_labels.py          标注 → metrics（分母 / 率 / N / 逐会话）
  type_label.py                metrics → 分型与 label
  report.py                    metrics → 数字底账/报告骨架（最终版式按 report-format.md）
  sample_review.py             分层抽样出复核表 + 算一致率（method.md §3.3）
  a_style.py                   L1 标注 → A-style
tests/                         pytest；两个适配器 + 全链路
```

两个适配器输出同一套 episode 字段，所以换 harness 只换第一步，后面的标注、算率、命名、报告全复用。

## 安装

本仓库本身就是 skill 根目录（`SKILL.md` 在根上，不是 `human-bench/` 再套一层），放进对应 harness 的 skills 目录即可：

```text
DSH:          ~/.dsh/skills/human-bench/SKILL.md
Claude Code:  ~/.claude/skills/human-bench/SKILL.md
```

用软链接最省事，改一处两边都生效：

```bash
git clone https://github.com/Nobodyanonymou-s/human-bench.git ~/Projects/human-bench
ln -s ~/Projects/human-bench ~/.claude/skills/human-bench
```

## 用法

在 Claude Code 里直接说：

> 用 human-bench 分析最近的会话。

脚本链路（两个 harness 只有第一步不同）：

```bash
# 1) 先看有哪些会话：会话数 / 真人输入 / 注入 / tool calls
python scripts/export_claude_code.py --inventory --since 30d

# 2) 导出成 episodes（按你的 harness 二选一）
python scripts/export_claude_code.py ~/.claude/projects/-home-armstrong -o episodes.json
python scripts/export_dsh.py session.v4.jsonl.zstd -o episodes.json    # DSH

# 3) 交给 Agent 按 references/method.md §2/§3.1 逐条标注 -> labels.json

# 4) 聚合指标 + 出类型与角色
python scripts/aggregate_labels.py labels.json --episodes episodes.json -o metrics.json
python scripts/type_label.py metrics.json

# 5) 抽检：分层抽样出复核表，人填完算一致率
python scripts/sample_review.py labels.json --episodes episodes.json --size 10 \
    --out-sheet review.md --out-json review.json
python scripts/sample_review.py --score review.json --score-out review-score.json

# 6) 出数字底账：数字和表格脚本填；正文再按 references/report-format.md 排版
python scripts/report.py metrics.json --inventory inventory.json \
    --review review-score.json -o report.md
```

跨会话整体分析：`aggregate_labels.py labels.json --episodes episodes.json --by-session --cohort median -o metrics.json`。

A-style 的反馈标注聚合：

```bash
python scripts/a_style.py --input feedback-labels.csv
```

## 测试

```bash
python -m pytest tests -q
```

覆盖两个适配器（Claude Code 的注入过滤 / turn 切分 / 工具证据 / 排队消息，DSH 的 `source.kind` 白名单 / `turn/start` 分组），以及「会话 → episodes → 标注 → metrics → label → 报告」全链路。

## 数据

- `data/characters.json`：36 个 A×loop 主型角色与一句描述
- `data/type-config.json`：A/B/loop/B/A-style 词表与 8 个风格词
- `references/method.md`：完整标注与报告方法
- `references/harness/`：各 harness 的会话映射（`claude-code.md` / `dsh.md`），按需取用
- `references/type-system.md` / `references/naming-system.md`：类型与命名
- `references/characters.md`：36 个角色的可读表
- `references/a-style.md`：L1 代理与 8 风格词

## 边界

- A/B/A-style 目前主要来自 AI 标注，需要本人 taste 复核；`positive` 只是会话内验收，不等于长期有效。
- A-style 量的是反馈表达粒度，不是实际打开了多少 diff、复跑了多少测试。
- B 的 `Dr/An` 阈值未校准时，不要拿跨人的结果直接排名。
- 36 个角色名是固定命名；不是分类预测，也不是人格判断。

## 开发

技能说明见 `SKILL.md`。改词表改 `data/type-config.json`；改角色名改 `data/characters.json`；改类型算逻辑改 `scripts/type_label.py`。
