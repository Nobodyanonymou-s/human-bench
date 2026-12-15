# 角色命名：36 主型 + 8 风格词

原则：

- **主型 = A×loop**，36 个组合各有一个固定角色名，查 [`characters.md`](characters.md) / `data/characters.json`。不由模型临时生成。
- **B = 4 个象限形容词**，**A-style = 2 个检查粒度**；两者交叉出 **8 个风格词**。
- 最终 label = **风格词 + 主型角色**，例如 `野兽般的猎犬`、`织网的试吃员`。
- **没有 core、没有六组形容词、没有偏移量**，也不从 B 单独命名。
- input / health 暂不进入 label；它们属于协作状态/动作提示，见 `loop-and-input.md`。

## 1. 主型：A×loop

A 六型（`self_check`）：

| code | 词 |
|---|---|
| A1 | 眼尖的 |
| A2 | 较真的 |
| A3 | 实干的 |
| A12 | 保守的 |
| A13 | 周全的 |
| A23 | 警觉的 |

loop 六模式：

| code | 词 |
|---|---|
| navigator | 探路的 |
| deputy | 协作的 |
| technician | 执行的 |
| scholar | 求知的 |
| autopilot | 托付的 |
| inspector | 验收的 |

36 个固定角色见 [`characters.md`](characters.md)。A 计数为 0 或 loop 缺失就不出主型角色。

## 2. 亚型：A-style × B

B 四象限（`Dr=D+T`，`An=M+V`，默认 `> 2.0` 为高）：

| B | 词 |
|---|---|
| `Dr+An+` | 统筹的 |
| `Dr+An-` | 决断的 |
| `Dr-An+` | 审慎的 |
| `Dr-An-` | 灵性的 |

A-style 由 L1 反馈粒度代理算成 `粗放` / `精细`（见 `a-style.md`）。交叉得到 8 个风格词：

| A-style \ B | 统筹的 | 决断的 | 审慎的 | 灵性的 |
|---|---|---|---|---|
| **粗放** | 草莽的 | 武断的 | 粗中有细的 | 野兽般的 |
| **精细** | 织网的 | 精准的 | 绣花的 | 精灵般的 |

这些是**风格词**，不是新的主型。它们放在主型角色前。

## 3. 最终 label

```text
label = 风格词 + 主型角色
```

- 例：A1 眼尖的 × navigator 探路的 = **猎犬**；B=`Dr-An-` 灵性的，A-style=`粗放` → 风格词 **野兽般的** → label **野兽般的猎犬**。
- 例：A3 实干的 × inspector 验收的 = **试吃员**；B=`Dr+An+` 统筹的，A-style=`精细` → **织网的试吃员**。
- A-style 未定或 B 缺失 → 只写主型角色，例如 **猎犬**；不可退回 B-only 或六组形容词。
- input/health 不进入 label。需要时作为附件写在描述里。

## 4. 数据与脚本

- `data/characters.json`：A×loop → `name` / `description`。
- `data/type-config.json`：A 六型、B 四象限、loop 六模式、`A_style.words`。
- `scripts/type_label.py`：A/B/loop/A-style → label。
- `scripts/a_style.py`：从 L1 反馈标注算 A-style。

运行：

```bash
python scripts/type_label.py metrics.json
python scripts/type_label.py metrics.json --a-style-json astyle-result.json
```

输出包含 `label`、`character`、`style_word`、`main_code`、`subtype_code`、`formal_code`。36×8=288 是完整组合数，但只有 A、loop、B、A-style 都齐时才起完整 label。

## 5. 为什么不再生成 character

36 个角色名已经按 A×loop 的词义冻结，用户要的是能复用、能对齐的类型学，不是每次生成一个不同名字。需要新增名字时改 `characters.json`，不要在运行时让模型临时造词。

## 6. 与旧命名的关系

旧版的 `六组形容词（A/B/core/loop/input/health） + 偏移量选一个` 已废弃。`core` 不单列，B 不产出独立命名词，`offsets` 不再使用。
