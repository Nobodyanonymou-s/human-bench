# human-bench

一个给 **DeepSeek Harness (DSH)** 用的 skill：分析人和 Agent 的协作会话，算 A/B 指标，再按 A×loop 和 A-style×B 给协作角色命名。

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

最终 label = **风格词 + 主型角色**，例如 `野兽般的猎犬`、`织网的试吃员`。A-style 未定或 B 缺失时只出主型角色名。

用户要「整体 / 跨会话」时，先把 A 计数、B 条目、A-style feedback、loop 加权分布聚合，再出一个整体 label；逐会话结果只作附录。

## 安装

把本仓库放进 DSH 的 skills 目录：

```text
~/.dsh/skills/human-bench/SKILL.md
```

DSH 会扫描并监视 `~/.dsh/skills`，新会话不需要重启。

也可以复制已有目录；本仓库本身就是 skill 根目录，不是 `human-bench/` 再套一层。

## 用法

在 DSH 里直接说：

> 用 human-bench 分析最近的会话。

或者传 metrics JSON：

```bash
python scripts/type_label.py metrics.json
python scripts/type_label.py metrics.json --a-style-json astyle-result.json
```

A-style 的反馈标注聚合：

```bash
python scripts/a_style.py --input feedback-labels.csv
```

导出 DSH 会话（需要 `zstandard`）：

```bash
python scripts/export_episodes.py session.v4.jsonl.zstd episodes.json
```

## 数据

- `data/characters.json`：36 个 A×loop 主型角色与一句描述
- `data/type-config.json`：A/B/loop/B/A-style 词表与 8 个风格词
- `references/method.md`：完整标注与报告方法
- `references/type-system.md` / `references/naming-system.md`：类型与命名
- `references/characters.md`：36 个角色的可读表
- `references/a-style.md`：L1 代理与 8 风格词
- `scripts/type_label.py`：从 metrics 出 label
- `scripts/a_style.py`：aggregate L1 标注
- `scripts/export_episodes.py`：DSH 会话导出

## 边界

- A/B/A-style 目前主要来自 AI 标注，需要本人 taste 复核；`positive` 只是会话内验收，不等于长期有效。
- A-style 量的是反馈表达粒度，不是实际打开了多少 diff、复跑了多少测试。
- B 的 `Dr/An` 阈值未校准时，不要拿跨人的结果直接排名。
- 36 个角色名是固定命名；不是分类预测，也不是人格判断。

## 开发

技能说明见 `SKILL.md`。改词表改 `data/type-config.json`；改角色名改 `data/characters.json`；改类型算逻辑改 `scripts/type_label.py`。
