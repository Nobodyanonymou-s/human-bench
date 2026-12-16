# A-style：检查粒度的 L1 代理

A 六型量的是「纠错落在哪」；A-style 量的是「反馈表达有多粗」。  
两根轴可以交叉：一个人可以又眼尖又粗放，也可以又保守又精细。

这是 **L1 文本代理**，不是「人实际看了多少 diff」。现有 DSH / WorkBuddy / Claude Code 导出里没有人的视图点击、复跑行为；那需要人侧埋点（L2）。

## 取数

- 取 **feedback 输入**：`accept`、`correct`、`constrain`。
- 不取 `new`、`question`。
- **不要只用 A library**：A-only 会系统性地偏向「精细」（A 本子只含有纠正/验证细节的事件）。实测同一批数据 A-only 的 fine_score 为 0.82，全 feedback 是 0.63。两套都算时，报告里要标明分母。
- 分母 `n` 是 feedback 条数；没有 feedback 或 `n < 5` 时 A-style 记为 `未定`，不要硬判。

## L1 标注

对每条 feedback 加两个字段：

### detail_level

| 值 | 含义 | 例 |
|---|---|---|
| `outcome` | 只给结论、重做、接受；没有指出具体部件或条件 | 「不行，重做」「还是没展示成功」「可以了」 |
| `local` | 指向某个文件、功能、步骤、区域或一类问题，但没点到具体断言/条件 | 「侧边栏的展示还是不够好」「多天菜单样式没做」 |
| `item` | 点到具体条目、字段、条件、案例、断言、验收判据，或可执行改点 | 「把酸改为 hard」「去掉『给她』两个字」「权限至少要跟我几乎一致」 |

### evidence

| 值 | 含义 |
|---|---|
| `none` | 没有日志、代码、数据、截图、复现，也没有明确验收条件 |
| `artifact` | 带日志/代码/数据/截图/复现/文件路径/具体测试输出 |
| `criterion` | 没有 artifact，但明确写出验收条件、阈值、取舍规则或期望结果 |
| `artifact+criterion` | 两者都有 |

另外记 `confidence`: `high` / `medium` / `low`。  
低置信、判断不了的用 `unknown`，不要猜。

可直接复用下面的 prompt：

```text
对每条 feedback（human_kind 为 accept/correct/constrain）标注：
- detail_level: outcome | local | item | unknown
- evidence: none | artifact | criterion | artifact+criterion
- confidence: high | medium | low
- reason: 不超过 20 字
规则见 a-style.md。只输出字段，不改写原文。
```

## 聚合

`n` 为 feedback 条数：

```text
fine_score = (item数 + 0.5 * local数) / n
evidence_rate = (evidence 含 artifact 或 criterion 的条数) / n
```

- `fine_score` 是检查粒度分数，0 = 全 outcome，1 = 全 item。
- `evidence_rate` 是另一条旁证，不并入 A-style；报告时分开写。
- A-style 判定：

```text
n < 5                         -> 未定
fine_score < 0.5              -> 粗放
fine_score >= 0.5             -> 精细
```

阈值和最小条数在 `data/type-config.json` 的 `A_style` 里，可按 cohort 校准；现在只是 L1 的暂行阈值。

`scripts/a_style.py` 负责从标注 CSV 计算：

```bash
python scripts/a_style.py --input feedback-labels.csv
```

## 与 B 亚型组合：8 个子类型词

A-style 不另起主型；它是 B 亚型前面的一层风格。2 × 4 = 8 个组合词：

| A-style \ B | 统筹的 `Dr+An+` | 决断的 `Dr+An-` | 审慎的 `Dr-An+` | 灵性的 `Dr-An-` |
|---|---|---|---|---|
| **粗放** | 草莽的 | 武断的 | 粗中有细的 | 野兽般的 |
| **精细** | 织网的 | 精准的 | 绣花的 | 精灵般的 |

主型仍是 36 个 A×loop；全部标签展开是 36×8 = 288。A-style 未定或 B 缺失时，不强行套这 8 个词。
最终 label = **风格词 + 主型角色**；A-style 未定或 B 缺失时只写主型角色。

## 局限

- 它量的是**反馈的粒度表达**，不是实际检查覆盖率；技术型短句可能被误判成粗放。
- `accept` 也进分母：接受也可能是“没给细节”，这正是它要看的；同时它也会把“人没检查”和“人检查后同意”混在一起。要分开，得靠 L2 的 view/test rerun 埋点。
- 样本小时（`n < 5`）不判；当前 6 个试点会话里有些单会话只有 2–3 条 feedback，只能算未定。
- 试点结果只用于看指标形态，不是这批人的最终人格结论。
