# 从会话记录看「超越 Agent」：方法说明（可分享）

**一句话**：轨道 A 用脚本 + 少量手标算「纠正率族」；轨道 B 把难测的「方向 / 建模」交给 Agent 评。最后合并成一张报告。

## 0. 三步用起来

不同 harness 只差「怎么把会话导出来」；分析口径不变。

1. **找到会话源**：本地会话日志、导出的 JSON/JSONL、数据库或 API 都行。要能按时间顺序拿到：真人输入、Agent 输出、工具调用/结果；没有这三样，至少也要有前两样，工具证据可以先用工具名代替。
2. **归一成 episode**：写一个适配脚本，把 harness 自己的事件名映射成同一套字段，导出 `episodes.json`。每条至少：`seq`、`time`、`user`、`agent_before`、`tools`；能拿到更好的是 `agent_after`、`tool_evidence`（命令 + 退出码/结果摘要）、`turn`。参考 schema 与切分见第 1 节。Claude Code 与 DSH 的现成适配器见 §5，其他 harness 只需替换读取和字段映射。
3. **交给评测**：把 `episodes.json` 和下面「Agent 评测提示词」一起发给 Agent；按第 4 节模板汇总。

关键不是日志格式，而是**分清谁说的**：只保留真人输入，系统提示、记忆、检索、技能目录、运行时上下文、工具说明一律不算人。只按 `role=user` 过滤通常不够——很多 harness 把注入也标成 user。

## 1. 数据与切分

### 1.1 最小事件模型

不用管 harness 的内部格式；把事件归一成下面几类即可（名字可换，语义别丢）：

| 通用概念 | 用来算什么 | 常见形态 / 例子 |
|---|---|---|
| 真人输入 | episode 的「中」；纠正率的分母来源 | user/input/prompt，需排除系统、记忆、技能、运行时注入 |
| Agent 输出 | episode 的「前/后」；判断人对 Agent 做了什么 | assistant/agent/model 的最终文本（有 reasoning 可选保留） |
| 工具调用 | 判断 `self_check`：Agent 验没验、验了什么 | 工具名 + 参数/命令（跑测试、读文件、执行命令、搜索） |
| 工具结果 | 判断「跑了但漏」：命令/测试到底过没过 | exit code、测试摘要、输出片段；拿不到至少留工具名 |
| 轮次/会话边界 | 切「前」和「后」；跨天的旧回复不要误当同一轮 | turn/step/round 或 thread/session id；没有就用时间窗切 |
| 人审/授权（可选） | 谁批准了什么 | approval / confirm / permission |
| 交付/改动（可选） | 验证交付、diff、后续是否被改回 | deliverable / diff / workspace change |

**episode** = 一条真人输入 + 它回应/引发的 Agent 段：

- 前：上一条 Agent 最终文本 + 它调用过的工具（名字；有命令/结果更好）
- 中：这条真人输入本身
- 后：Agent 因此做的改动或新答复（记为下一条 episode 的「前」；导出时直接带 `agent_after` 更省事）
- 没有「前」的是新任务，不入纠正库；跨天的「前」按 turn/thread 或时间窗判断，不要只看最近一条 Assistant 文本。

### 1.2 过滤：只留真人输入

- 过滤很关键：注入消息可能比真人消息还多——一次实测里 32 条标记为 user 的消息只有 16 条来自人，其余是记忆、指令、运行时上下文、技能目录、时间戳等注入。**不过滤，分母就错。**
- 通用判断：看消息的**来源**（human/user/speaker），不要只看 `role=user`；系统、记忆、检索、技能目录、运行时上下文、工具说明、时间戳注入都应剔除。不同 harness 标记不同，需要维护一张「来源 → 是否真人」的映射表。
- 审批、交付、工具结果不要当真人输入，但可以当「外部证据」。

### 1.3 切分

- 有 turn/step 就用；没有就用「两条真人输入之间」切。
- 长会话跨天/重启时，上一条 Agent 输出可能不是本轮上下文；优先用 turn id / thread id，其次时间窗（如同轮 10 分钟内），最后才用「最近一条 Assistant 文本」。
- `agent_before` 只取**同轮** Agent 最终文本；`tools` 取同轮工具调用（含参数更好）。

### 1.4 DSH 映射（示例，不是硬要求）

| 通用概念 | DSH 事件 |
|---|---|
| 真人输入 | `user/message` 且 `data.source.kind == "user"` |
| Agent 输出 | `assistant/message`（`data.message.content`） |
| 工具调用 / 结果 | `tool/call` / `tool/result` |
| 轮次 | `turn/start`、`turn/end`、`step/start`、`step/end` |
| 人审 | `approval/asked`、`approval/decided` |
| 交付 / 改动 | `deliverables/presented`、`workspace/changes` |

DSH 会话文件是 zstd 压缩 JSONL，按 `seq` 排序，每条 `{type, seq, time, data}`；可直接用 §5 的适配器导出。其他 harness 按 1.1 归一即可。DSH 的 `user/message` 里，`data.source.kind` 区分 `user` 与 `node-memory`、`agent-instructions`、`runtime-context`、`skill-catalog`、`time-context` 等注入。操作细节（依赖、清单、已知限制）见 [`harness/dsh.md`](harness/dsh.md)。

### 1.5 Claude Code 映射（第二个现成例子）

会话在 `~/.claude/projects/<cwd-slug>/<session-id>.jsonl`，一行一个 JSON 对象，字段直接挂在记录上（没有 `data` 包一层）。

| 通用概念 | Claude Code 记录 |
|---|---|
| 真人输入 | `type=user` 且：无 `toolUseResult`、非 `isMeta`、非 `isSidechain`、文本不以注入标签开头；**排队消息在 `attachment{type:"queued_command", commandMode:"prompt"}` 里** |
| Agent 输出 | `type=assistant` 的 `message.content`（`text` / `thinking` / `tool_use`） |
| 工具调用 / 结果 | `content[].tool_use` ↔ 下一条 `type=user` 的 `tool_result`（`tool_use_id` 配对，另有 `sourceToolAssistantUUID`） |
| 轮次 | `promptId`（一次用户提交一个）；`type=system` 的 `subtype=compact_boundary` 是上下文断点 |
| 人审 | `permission-mode` / `mode` 记录、`AskUserQuestion` 的 `toolUseResult.answers` |
| 交付 / 改动 | `Edit`/`Write` 的 `structuredPatch`、`file-history-*` |

注入形态比 DSH 更杂：工具结果、元消息（`isMeta`）、`<system-reminder>`、斜杠命令、整类 `attachment`（token 提醒、技能清单、后台通知）都不算人说的话。完整判定顺序、工具结果字段表和本机实测数字见 [`claude-code.md`](harness/claude-code.md)。

```bash
python scripts/export_claude_code.py --inventory --since 30d                        # 先看有什么
python scripts/export_claude_code.py ~/.claude/projects/-home-armstrong -o episodes.json
```

## 2. 轨道 A：纠正率族（手标 + 脚本计数）

### 标注表（每条纠正一行）

| 字段 | 取值 | 说明 |
|---|---|---|
| `human_kind` | new / correct / question / accept / constrain | 只把 `correct` 和导致返工的 `constrain` 入库 |
| `corr_type` | correctness / verification / spec-PMF / architecture / security / style | `style` 不计收益 |
| `self_check` | none / ran / ran_and_missed | Agent 当时有没有验证；「跑了但漏」含金量最高 |
| `positive` | yes / no + 依据 | 只看外部事实：测试红转绿、验收通过、后续未再改、回滚或事故记录 |
| `beyond` | A / B / C | A=Agent 没查（兜底）；B=Agent 查了但检查假过（穿透）；C=需求/取舍/外部信息，Agent 无从判断（选对） |

只有 B、C 算严格意义的「超越」。

### 算率

- 纠正率 = 纠正条数 / 可纠正输入条数（先过滤注入 / 寒暄 / 确认 / 纯执行；分母不要用全部真人输入）
- 实现验收率 = positive / 纠正（`positive` 只看外部事实：测试绿、验收过、没回滚）
- 有效纠正率 = 有效纠正 / 候选纠正（有效 = 真正改变了目标 / 口径 / 计划 / 判断；style 不计；候选纠正 = 去掉噪声后的纠正/约束尝试）
- 误纠率 = 被回退或被证明无收益的纠正 / 纠正
- 超越率 = (B + C) / 纠正
- 兜底率 = A / 纠正
- 固化率 = 转成测试 / 规则 / 文档的纠正 / 纠正（要看后续 diff）
- 有缺陷台账时：拦截覆盖率 = 人提前拦下的 /（人提前拦下 + 事后暴露）
- 有发布记录时：逃逸率 = 签收后暴露的 / 变更数

「总纠正率」别当 KPI：高可能只是规格不清或 Agent 太弱。报数带 N、任务类型、模型与工具版本。

> 2026-12-14 补：`positive` 只证明「改完验收过」，不等于「有效纠正」。一次长会话测试里，同一批纠正按 `positive` 是 17/18 = 94.4%，按「是否真的改了目标/口径/计划/判断」复核只有 10/20 = 50.0%；两个口径分开报。分母要先收紧——56 条机器注入、确认、追问、纯执行都不进候选。

### 小例子（虚构，演示字段）

| 人的输入 | human_kind | corr_type | self_check | positive | beyond |
|---|---|---|---|---|---|
| 「先别加排行榜，评测要对着 PMF 判断，不是刷分」 | correct | spec-PMF | none | yes：改了验收口径 | C |
| 「你的测试 mock 掉了真实接口，过了不算验证」 | correct | verification | ran_and_missed | yes：补了集成测试 | B |
| 「这个方向不值得做，先砍掉」 | constrain | spec-PMF | none | yes：省了两周 | C |
| 「我其实不手写代码了」 | correct | correctness | none | yes：改材料口径 | C |

## 3. 轨道 B：难测项（交给 Agent 评）

方向、建模、取舍这些东西，**没法在会话当时判「对不对」**——正确性只在未来出现。所以 Agent 在这里只评两件事：

1. 这条输入有没有真的改变口径 / 计划 / 判断；
2. 这条输入作为「决策记录」质量如何（目标能否判定、假设是否显式、有没有对比方案和验证手段）。

「事后对不对」不靠 Agent 当时评：有历史会话就直接回溯（见 3.5）；新决策先留空，N 个月后回填。

### 3.1 Agent 评测提示词（复制即可）

```text
你是「人机协作增量」评测员。输入是 episodes JSON：每条字段为 seq、time、user、agent_before、tools（均为会话原文）。

先筛：只有 user 的话真的改变了目标、口径、计划或判断时才入表。追问、确认、纯风格修改不入。

对每条入表的输入，判断类别并打分（0=没有或错，1=有但不完整，2=完整且可验证）：
- direction 方向：目标、成功判据、边界（非目标）是否说清，能否被证伪；
- modeling 建模：约束/假设/未知是否显式；拆解是否先暴露最大不确定性；有没有验证手段；
- tradeoff 取舍：是否给出 ≥2 个方案、比较标准、风险；
- verification 验证设计：是否定义「怎么算对」——判据、红线、可复跑检查。

输出 JSON 数组，每项：
{"seq":0,"category":"direction|modeling|tradeoff|verification",
 "changed_plan":"yes|no|unclear","score":0,"evidence":"原话≤40字",
 "assumptions":["最多3条"],"agent_default_guess":"没有人这条，Agent 大概率会做什么（标 speculative）",
 "confidence":"high|medium|low","needs_human_review":"具体要人看什么","outcome":null}

约束：
- 没有证据填 null，不脑补；不改写原话；
- 不要因为最终采用了这个方向就给高分；
- 不评风格、不评结果对错（outcome 留空）；
- 最后汇总：各类条目数、平均分、低置信条数、人工复核清单。
```

### 3.2 输出样例

```json
{"seq": 42, "category": "direction", "changed_plan": "yes", "score": 2,
 "evidence": "先别做排行榜，把评测目标定成 PMF 判断",
 "assumptions": ["当前阶段留存比分数重要", "排行榜会诱导刷分"],
 "agent_default_guess": "Agent 大概率会按原请求直接做分数榜（speculative）",
 "confidence": "medium", "needs_human_review": "3 个月后看留存/方向有没有被推翻", "outcome": null}
```

### 3.3 人怎么把关

- 抽 10–20% 盲复核（或至少 10 条），记一致率（分级一致 / 差一档）。
- 低置信度条目必看；「Agent 赢」的格子（采纳 Agent 方案且事后正确）也要记。
- 评分者最好不是被评会话的同一个 Agent / 模型；至少打乱顺序再评，减少自偏好。
- `outcome`：新决策留空、N 个月后回填；历史会话直接回溯（见 3.5）。方向命中率、被推翻率、校准（Brier）只能这样得到。

### 3.4 进阶：反事实基线

同一原始请求另起一个 fresh Agent，拿它的默认方案，与人的方向并排盲评谁更贴近实际目标。这是唯一能把「方向」变成对照的办法，但成本高，做完再和上面的 Agent 评分对照着看。

### 3.5 回溯模式：历史会话里 outcome 已经发生

手上有几个月前的会话就不用等 N 个月——把 t0 之后的证据找出来就行：

1. 定 t0：取某条方向/建模输入（seq、时间）。
2. 在 t0 之后的时间窗（30/90 天）找三样：
   - 同 workspace 的后续 session：有没有按这个方向继续、有没有改回；
   - git log / diff：方向有没有落地、后来有没有被推翻；
   - 缺陷/验收记录、产品指标、daily/digest 复盘。
3. 每条填 `outcome`（adopted / reverted / never_landed / unknown）与 `days_to_change`。
4. 指标：方向命中率 = 存活或达成判据的 / 可判条目；被推翻率；中位存活天数；当时记了 confidence 再算校准。

两个偏差要防：

- **选择偏差**：只翻「还活着」的项目会高估；死掉、砍掉、没落地的也要进样本。
- **跨人或跨会话比较**：别人的历史会话任务/模型/工具不同，只能看模式，不能直接排名；要排名就抽同一批任务。

优点：时间不是成本，是现成数据。缺点：没有当时模型的默认方案——反事实只能用当前模型重跑原始请求，标 `now-model baseline`。

## 4. 汇总模板

> 报告正文版式优先按 [`report-format.md`](report-format.md) 的带注释模板：标题用 `你的agent协作风格：{角色名}`，类型卡先行，再放数据图示，最后放一句结论。
>
> 下面这个文本是数字底账：`scripts/report.py` 会把能算的都填好（含每个率的 N），分析说明留空给 Agent 写。把底账里的数字重排进报告模板即可；原始表格可留作附录。

```text
# 会话评测报告（日期 / 项目 / 模型 / 工具版本）
- 配置：harness / model / tools / plugins / skills / sandbox

## 整体原始指标（先写，不是逐会话平均）
- 会话数 / 真人输入 / 注入 / events / tool calls
- A：A 库 n；self_check 各类计数与比例；实现验收 / beyond / corr_type
- B：各类 n 与均分；Dr / An；置信度 / 低置信
- A-style：feedback n；detail_level 分布；evidence 分布；fine_score
- loop：按 episode 或真人轮数加权的各模式占比；主导项；是否过半

## 轨道 A：纠正率族
- 会话数 / 原始真人输入数 / 过滤后可纠正输入数 / 候选纠正数
- 纠正率 = __%（分母 = 可纠正输入）
- 实现验收率 = __%（positive / 纠正）   有效纠正率 = __%（有效 / 候选纠正）
- 误纠率 = __%
- 超越率 = __%       兜底率 = __%
- 固化率 = __%
- 例子：……

## 轨道 B：Agent 评（难测项）
- direction：n 条，均分 __，低置信 __ 条
- modeling：n 条，均分 __，低置信 __ 条
- tradeoff：n 条，均分 __，低置信 __ 条
- verification：n 条，均分 __，低置信 __ 条
- 人工抽检：n 条，一致 __%
- 待回填（N 个月后）：n 条（outcome 均为空）
- 历史会话回溯：n 条已填 outcome（adopted / reverted / never_landed / unknown）

## 之后回填
- 方向命中率 = __%   被推翻率 = __%   校准（Brier）= __

## 角色命名（可选）
- **风格词+角色**：____（`A×loop`；`风格词 = A-style×B`；Dr=__，An=__；样本不足时写“样本不足”）
- 缺 A-style 或 B 时只写主型角色；input/health 不进入 label
```

## 5. 现成适配器

两个 harness 的适配器已经写好，输出同一套 episode 字段；这里不再贴代码副本，避免和脚本漂移。

| harness | 适配器 | 会话位置 | 说明 |
|---|---|---|---|
| Claude Code | `scripts/export_claude_code.py` | `~/.claude/projects/<cwd-slug>/<session-id>.jsonl` | 明文 JSONL，无额外依赖；[`harness/claude-code.md`](harness/claude-code.md) |
| DSH | `scripts/export_dsh.py` | `~/.dsh/sessions/<workspace>/session-<id>/session.v4.jsonl.zstd` | zstd，需要 `zstandard`；[`harness/dsh.md`](harness/dsh.md) |

```bash
python scripts/export_claude_code.py ~/.claude/projects/<project> -o episodes.json --inventory
python scripts/export_dsh.py <session.v4.jsonl.zstd> -o episodes.json
```

写新适配器时照抄这两个的骨架即可：**读 → 只留真人输入 → 按 turn 切 → 配工具证据 → 吐 episode**。三条不能省的判断：

1. **只留真人输入**：按来源判定，不按 `role`。注入通常比人话多得多。
2. **按 turn 切**：只按「最后一条 assistant 文本」抓 `agent_before`，会被定时记忆整理 / 后台任务通知顶掉。
3. **上下文断点**：compaction、长间断之后「前」不可信，要断开或至少标出来。

### 5.1 从标注到 metrics

标注结果不用手抄成 metrics。`scripts/aggregate_labels.py` 吃标注行（JSON / JSONL / CSV），按字段自动分流：带 `human_kind`/`self_check` 的进 A 库，带 `category`/`score` 的进 B，带 `detail_level` 的进 A-style，带 `loop_mode` 的算 loop 分布；`--episodes` 传入导出结果用来取真人输入分母。

```bash
python scripts/aggregate_labels.py labels.json --episodes episodes.json -o metrics.json
python scripts/type_label.py metrics.json
```

输出除了 `type_label.py` 要的 `A.counts` / `B.n+means` / `loop.mode` / `A_style`，还带一节 `raw`：真人输入数、可纠正输入、候选纠正，以及纠正率、实现验收率、有效纠正率、误纠率、超越率、兜底率——每个率旁边都有 N，正好对上 §4 模板。跨会话整体分析加 `--by-session --cohort median`（用同批会话的 Dr/An 中位数当相对阈值）。

## 6. 基准还是记录工作配置（跨 harness）

两者都要，但回答的问题不同：

- **记录工作配置（必做）**：回答「在这套 harness / 模型 / 工具 / 上下文里，人贡献了多少」。不同配置的原始纠正率不能直接比——弱 Agent 的纠正率天然更高，不说明人强。
- **共同基准（按需）**：要回答「谁更会驾驭」时才需要。固定同一套任务、同一套配置（harness、模型、工具、起始状态），才控制住变量；样本小，只当定性对照，不当排名。

### 6.1 每次会话至少记这些

| 字段 | 例 / 怎么取 |
|---|---|
| Harness / 版本 | 名称 + 版本（DSH、Claude Code、Codex CLI、Cursor、自研…） |
| 模型 + 参数 | 模型名/版本、温度、reasoning 档、上下文窗口、是否开联网等 |
| 工具与扩展 | 工具清单、MCP server、插件/扩展、浏览器/终端/文件系统 |
| 指令与技能 | 系统指令、项目规则（AGENTS.md/CLAUDE.md/等）、技能包、agent preset |
| 上下文注入 | 记忆、检索、文件、工具说明等自动注入的内容与来源 |
| 权限与执行环境 | 读写范围、沙箱、审批策略、网络、工作目录、操作系统 |
| 任务与起点 | 任务描述、任务类型、起始 commit/文件/数据 |
| 时间 / 轮次预算 | 给多少时间、最多多少轮或工具调用（若有限制） |

拿不到的标 `unknown`；历史会话配置经常缺，别补猜。

### 6.2 没有基准时的折中：给每个配置做一次「基线探针」

同一小套任务（3–5 个）只用 Agent 跑一遍，记录该配置的 agent-only 水平；再把人 + 该配置的成绩相对它报（例如「有效纠正比该配置基线高/低多少」）。这比全员统一基准便宜，也比直接跨配置排名可信。

### 6.3 实验最小设计（要跨人 / 跨 harness 比时）

- 同一套 3–5 个任务、同一起点、同一 harness / 模型 / 工具配置、同样时间与轮次预算；
- 每人：agent-only 一遍 + 人 + agent 一遍（同人同任务），对照；
- 指标：有效纠正率、误纠率、超越率、验收通过、token / 时间、Agent rubric 分；
- 报告里写清「这是固定配置下的结果，不是这个人的全部」；
- 统计：N 小就只报描述性结果，不拿 3 个人的率做排名。

### 6.4 历史会话怎么用

- 先把不同 harness 的事件归一成同一套 episode 字段，再比；字段不同、切法不同，率就不可比；
- 配置能补就补（模型版本、工具/插件清单、指令文件），补不到标 unknown；
- 同配置内比；跨配置 / 跨 harness 只比方向 / 模式，不做排名；
- 不同人的会话混在一起时，先按配置分层；
- 想做正式比较就抽同一批任务重跑。

## 7. 九个坑

- 注入没过滤：系统 / 记忆 / 技能 / 运行时注入不是人说的话（DSH 里是 `node-memory`、`skill-catalog` 这类 `user/message`）。
- 分母没收紧：算纠正率用全部真人输入，会把寒暄、确认、纯执行混进去；先过滤，分母用可纠正输入 / 候选纠正。
- 把「实现验收」当「有效纠正」：`positive` 只证明改完测试绿 / 验收过；有效要看是否真的改了目标 / 口径 / 计划 / 判断。
- 纠正率高 ≠ 人强：可能是任务规格不清，或 Agent 本身弱。
- `positive` 必须用外部判据：测试、验收、回滚、后续是否再改；自评不算。
- Agent 评的是「决策记录质量」，不是「方向对不对」；后者只能事后回填。
- 只统计人的纠正会偏心：也要记误纠率和 Agent 赢的格子。
- 配置没记：不同模型/插件/上下文混在一起比，纠正率没有意义。
- 别用会话时间戳算人的投入：等待、思考、挂机混在一起。

## 8. 结果里的角色命名（可选）

A 维 6 型 × loop 6 模式 = 36 个主型，每个主型一个固定角色名；B × A-style = 8 个风格词。只作角色命名，不替代指标，不作人格或能力判定。完整定义与阈值校准见技能 `human-bench` 的 `references/type-system.md`、`references/naming-system.md`、`references/characters.md`。

**整体请求（跨会话）**：先在原始输入层聚合，再算一次角色——A 计数求和；B 条目合并算均分；A-style 的 feedback 合并后重算 fine_score；loop 按 episode 或真人轮数加权取最大项（没有过半就标 mixed / dominant，但仍用它算 A×loop）。整体 label 必须给出，逐会话表只能作附注；不要因为 loop 混合就写“整体不合成角色”。整体原始指标放底账；主报告按 `report-format.md` 把类型卡放开头、整体图表放后面。

- **A 维**（默认用 `self_check` 的计数；不含 style）：`1 = ran_and_missed`、`2 = ran`、`3 = none`。
  - 单项显著：某类 > 50% → A1 / A2 / A3；
  - 联合显著：没有单项 > 50%，前两类合计 > 66.7% → A12 / A13 / A23；
  - 没有任何纠正 → 不出 A 型，写“样本不足”。
  - 若内部 1/2/3 不是 `self_check`，改映射（例如 `beyond` 的兜底/穿透/选对）。
  - 当前形容词：`A1 眼尖的 / A2 较真的 / A3 实干的 / A12 保守的 / A13 周全的 / A23 警觉的`。
- **loop 维**：`navigator 探路的 / deputy 协作的 / technician 执行的 / scholar 求知的 / autopilot 托付的 / inspector 验收的`。
  - 主型 = A×loop，查 `data/characters.json`；A 计数为 0 或 loop 缺失时不出角色。
- **B 维**：`Dr = D + T`、`An = M + V`（B 族四类均分；0–2）。默认 `> 2.0` 为高。
  - 四象限只留形容词：`灵性的`（双低）、`决断的`（Dr 高/An 低）、`审慎的`（Dr 低/An 高）、`统筹的`（双高）；B 不单独配命名。
  - 默认阈值会偏“双高”：0–2 里 1 是「有但不完整」的默认分。多人分析用同批人的 `Dr` / `An` 中位数做阈值；单会话保持 2.0 并标“未校准”。
- **A-style**：由 feedback 的 L1 粒度代理算 `粗放 / 精细`；与 B 交叉出 8 个风格词：粗放×统筹 草莽的、粗放×决断 武断的、粗放×审慎 粗中有细的、粗放×灵性 野兽般的；精细×统筹 织网的、精细×决断 精准的、精细×审慎 绣花的、精细×灵性 精灵般的。
- **最终标签**：`风格词 + 主型角色`，如 `野兽般的猎人`；A-style 未定或 B 缺失时只写主型角色。不再用六组形容词、core 或 offsets，也不再动态生成 character。
- **样本门槛**：A < 4、B < 4 或 A-style feedback < 5 时标“小样本/未定，仅供娱乐”。

**loop 判定、input/health 口径、WorkBuddy 落地**见技能 `human-bench/references/loop-and-input.md`。input/health 暂不进入最终 label。

例子：A3 实干的 × inspector 验收的 = **大厨**；B=`Dr+An+` 统筹的，A-style=`精细` → 风格词 **织网的** → 最终标签 **织网的大厨**。
