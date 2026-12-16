# loop、input 与 health

## 1. loop（现在是主型的一部分）

```
U_i 用户输入（语义/形态/情绪）
  -> A_i Agent 行动（计划/工具/验证）
  -> R_i 结果（回答/产物/变更）
  -> F_i 人的反馈（接受/纠正/追问/放弃）
  -> U_{i+1}
```

loop 是这段 task/session 的典型分工；**A×loop = 36 个主型**，各有一个固定角色名，见 [`characters.md`](characters.md)。

| code | 名字（别名） | 人的典型输入 | 判定线索 |
|---|---|---|---|
| navigator | 领航员（探路者） | “看看/查下/这是什么” | 探索、读多写少、问答多 |
| deputy | 副驾驶（搭子） | “先这样，再改，不要…” | 多轮迭代、约束/纠正多、共建 |
| technician | 技师（包工头） | “在 X 加 Y；跑这个命令” | 短指令、实现细节、定点执行 |
| scholar | 学者（课代表） | “为什么/有什么区别” | 解释/学习、少改文件 |
| autopilot | 自动驾驶（甩手掌柜） | “帮我做完 X” | 一轮目标、Agent 多工具执行 |
| inspector | 验收员（人肉 CI） | “这个不对/测试没过/我来验” | 证据、复跑、`ran_and_missed` 高 |

前 5 个借自 Copilot 的 5 种 interaction mode（Navigator / Autopilot / Deputy / Technician / Scholar；Richards et al., ICSME 2026）；`inspector` 是我们为 A 族加的扩展。

一个 task 里可以混合多个模式：取**主模式**（占比最高）计入 A×loop；报告可显示前 2 个的占比。不要只看一句用户话判定。loop 缺失或 A 计数为 0 时不出主型角色。

## 2. input：暂不进入 label

- 目标语义是**当前会话的心情**，不是人格/心理测量；目前 `type-config.json` 仍保留旧的「语义家族 × 语气」气象字段，后续可收紧成单值 mood。
- 旧气象：4 家族（交代/抓证/追问/反馈）× 3 语气（冷静/急迫/玩心），共 12 格；只作可选附注。
- 它不进入 36 个主型、不进入 8 个风格词、也不进入最终 label。

输入标注 prompt 仍可按需运行：

```json
{
  "seq": 123,
  "semantic": ["direction", "evidence"],
  "form": ["one_liner", "artifact"],
  "tone": "urgent",
  "non_collab": ["incomplete_utterance", "impatience"],
  "evidence": "原话<=40字",
  "confidence": "high|medium|low"
}
```

规则：

- `semantic` 可多选：direction（目标/约束）、evidence（报错/日志/数据/复现）、question（追问/理解）、feedback（验收/评论/闲聊）、correction（指出错误）、other。
- `form` 可多选：`one_liner`、`structured`、`artifact`、`fragment`、`example`。
- `tone` 单选：`calm` / `urgent` / `playful` / `uncertain` / `unknown`；只记当下语气。
- `non_collab` 可空：`incomplete_utterance`、`impatience`、`tangential`、`unavailable_service`；是输入条件，不用于排名/绩效。

## 3. health：动作提示，暂不进入 label

循环健康度是**任务级结果**，可作动作提示（类似“正在……”），不归属给单方：

| code | 健康度 | 可选形容词 |
|---|---|---|
| one_pass | 一圈过 | 顺遂的 |
| converge | 收敛 | 收敛的 |
| oscillate | 拉锯 | 徘徊的 |
| stall | 掉线 | 搁浅的 |

可从 WorkBuddy 会话轨迹的轮次、工具调用、失败数、等待、Token，以及我们自己的 rework/false_pass 算：

- `rework`：接受后又被要求修改的次数。
- `false_pass`：`self_check = ran_and_missed` 条数。
- `accepted`：最终是否验收/交付。

## 4. 与最终 label 的关系

```text
主型角色 = lookup(A × loop)
风格词   = A-style × B
label    = 风格词 + 主型角色
```

input / health 不进入这行；需要时写在报告附注或角色描述里。完整规则见 [`naming-system.md`](naming-system.md)。

## 5. 在 WorkBuddy 里接

- WorkBuddy Skill 的结构是 `SKILL.md + scripts/ + references/ + assets/`，放在 `.codebuddy/skills/` 或从设置页导入；与当前技能同构。
- 会话轨迹读取已有会话 JSONL，展示各轮模型/工具/等待/Token；适合做 loop-health 数据源。
- 结果区有“产物 / 全部文件 / 变更 / 预览”，适合在任务结束后挂一张「协作复盘」卡。
- 需要一份 WorkBuddy 会话 JSONL 样例，写 `export_workbuddy.py` 把事件映射成同一套 episode 字段（现成适配器：DSH 的 `export_dsh.py`、Claude Code 的 `export_claude_code.py`，见 [`claude-code.md`](harness/claude-code.md)）。
