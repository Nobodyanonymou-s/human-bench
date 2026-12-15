# A/B/loop 分型与角色命名

> 这是报告末尾的**角色命名**，不是人格测试，也不是能力排名。  
> 主型 = **A×loop**，36 个固定角色；亚型风格 = **A-style×B**，8 个风格词。  
> 最终 label = **风格词 + 主型角色**，例如 `野兽般的猎犬`。完整名字见 [`characters.md`](characters.md)。

## 1. A 维：6 型

默认用 `self_check`：

- `1` = `ran_and_missed`（Agent 跑了验证，但漏了）
- `2` = `ran`（Agent 跑了验证，人仍然纠正/约束）
- `3` = `none`（Agent 没跑验证，人直接抓）
- 统计范围：A 族入库的纠正/约束，**不含 style**。

判定：

- **单项显著**：某一类占比 > 50% → `A1` / `A2` / `A3`。
- **联合显著**：没有单项 > 50%，前两类合计 > 66.7% → 取前两类的 code：`A12` / `A13` / `A23`。
- 前两类合计也没过 66.7% → 仍取前两类的 code，但标 `weak`。
- 没有任何纠正（A 族计数为 0）→ 不出 A 型，报告写“样本不足”。

| code | 指标实际含义 | 形容词 |
|---|---|---|
| A1 | 专门抓 Agent 验过却漏掉的 | **眼尖的** |
| A2 | Agent 验过后还要再看一遍 | **较真的** |
| A3 | Agent 没验，自己上手实测 | **实干的** |
| A12 | 只在验证过的区域里查 | **保守的** |
| A13 | 既查假过，也查没验的 | **周全的** |
| A23 | 在验证过和没验过的交界处查 | **警觉的** |

> 如果内部 A 维的 1/2/3 不是 `self_check`，改 `data/type-config.json` 的 `A.categories` 和 `A.adjectives`，脚本不动。

## 2. loop 维：6 模式

一个 task 可以混合多个模式，取**主模式**（占比最高）计入主型。定义见 [`loop-and-input.md`](loop-and-input.md)。

| code | 名字 | 形容词 |
|---|---|---|
| navigator | 领航员 | **探路的** |
| deputy | 副驾驶 | **协作的** |
| technician | 技师 | **执行的** |
| scholar | 学者 | **求知的** |
| autopilot | 自动驾驶 | **托付的** |
| inspector | 验收员 | **验收的** |

**主型 = A×loop = 36 个固定角色**，看 [`characters.md`](characters.md)。主型缺 A 或 loop 就不出角色名。

## 3. B 维：4 象限

取 B 族四个类目分数（0–2 的均分）：

- `Dr` = `D`（direction）+ `T`（tradeoff）
- `An` = `M`（modeling）+ `V`（verification）
- 默认阈值为 `2.0`；`high_rule` 默认 `>`。
- 某类没有条目时按 0 计（`missing_category: 0.0`）。

| Dr | An | 形容词 | 一句 |
|---|---|---|---|
| 低 | 低 | **灵性的** | 方向、建模/验证都薄；更靠现场感受和试探 |
| 高 | 低 | **决断的** | 会拍方向、会取舍；建模/验证写得少 |
| 低 | 高 | **审慎的** | 会拆解、会验证；但不爱拍方向 |
| 高 | 高 | **统筹的** | 方向和验证都在线 |

B 只保留这四个词作为亚型成分；**不单独生成角色名**。

## 4. A-style × B：8 个风格词

A-style 是检查粒度的 L1 代理（粗放/精细），定义与标注见 [`a-style.md`](a-style.md)。B×A-style 交叉出 8 个风格词：

| A-style \ B | 统筹的 | 决断的 | 审慎的 | 灵性的 |
|---|---|---|---|---|
| **粗放** | 草莽的 | 武断的 | 粗中有细的 | 野兽般的 |
| **精细** | 织网的 | 精准的 | 绣花的 | 精灵般的 |

最终 label = **风格词 + 角色名**。A-style 未定或 B 缺失时只出角色名。input/health 不进入 label。

## 5. Dr/An 老是双双 > 2.0 怎么办

这是阈值与分数底噪的问题：

- D/M/T/V 是 0–2，`1` 是「有但不完整」的默认分；两个均值相加天然常 ≥ 2.0。
- 多人分析用 cohort 校准：把同一批人的 `Dr`/`An` 中位数（或三分位）写进 metrics 的 `cohort`。
- 单条会话/单个人没有 cohort 时可用默认 2.0，但报告须标「**未校准 / 小样本**」，不要拿它跟别人比。

不要为了分散类型而偷偷改阈值；改阈值就要在报告里写明，并同时给出原始 Dr/An。

## 6. metrics JSON

```json
{
  "A": {"counts": {"ran_and_missed": 8, "ran": 3, "none": 23}},
  "B": {"n": 71, "means": {"direction": 1.26, "modeling": 1.42, "tradeoff": 1.20, "verification": 1.25}},
  "loop": {"mode": "inspector"},
  "A_style": {"style_code": "fine", "n": 62, "fine_score": 0.629},
  "cohort": {"dr_threshold": 2.35, "an_threshold": 2.60}
}
```

- `A_style` 也可以来自 `a_style.py --json-out` 的输出，通过 `--a-style-json` 传入。
- `loop` 必须有主模式（`mode` 或 `shares` 的最大项）才出角色。
- `cohort` 和 `B.n` 可省；省略时用默认阈值，报告标未校准。

## 7. 运行与输出

```bash
python scripts/type_label.py metrics.json
python scripts/type_label.py metrics.json --a-style-json astyle-result.json
```

输出：

- `label`：风格词 + 角色名；A-style 未定时只给角色名；A 或 loop 缺失则为 `null`。
- `character` / `character_description`：来自 `data/characters.json`。
- `style_word`、`main_code`（`A1×navigator`）、`subtype_code`（`fine×Dr+An+`）、`formal_code`。
- `A`、`B`、`A_style`、`loop`、`input`、`health`、`provisional` / `provisional_reasons`。

`provisional` 可能是 A 样本不足、缺 loop、B 不足、A-style 未计算/不足/未定；>0 时报告写「小样本/缺数据」。

## 8. 边界

- 36 个主型角色是命名查找，不是分类预测。
- A-style 是反馈表达粒度，不是实际检查覆盖；实际检查需要人侧埋点。
- input/health 暂不参与命名；input 作为会话心情、health 作为动作提示，可留在附注。
- 旧版 `A×B=24`、`core`、`offsets`、`六组形容词`、`character` 动态生成均已废弃。
