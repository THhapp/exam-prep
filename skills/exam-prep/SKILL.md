---
name: exam-prep
description: >-
  面向学习者的闭卷期末与考前自测刷题系统：核对课程范围、建考点与轮次纲要、出题验算、
  批改闭卷作答、错题滚动复测、争议改判、标答与采分点勘误及考后复盘。Use when a
  learner prepares for a closed-book exam or sends follow-ups like "接着刷上轮错题",
  "这问判错了", or "只改标答". Do not use for teacher exam authoring, ordinary
  homework grading, standalone coding projects, paper writing/translation, or
  casual single-question concept Q&A.
---

# 考前练习 · exam-prep

面向闭卷理解、推导与计算类课程考试拿分。把考试要求转成可独立验证的考点与轮次预安排，通过闭卷作答、逐问评阅与错题渐进滚动复测，回答考什么、练过什么、掌握到什么程度、接下来练什么。一门课对应一个独立课程目录与独立数据库。

下文以 `prep` 简写 `python "<SKILL_DIR>/scripts/prep.py" --dir "<COURSE_DIR>"`（`--dir` 省略时默认当前目录）。JSON 输入用 `--file <path>` 或 `--stdin` 二选一；字段白名单、主流程样例与独立操作示例走 `prep guide <init|practice|grade>` 获取。

## 核心底线（硬约束）

- **默认高标准全覆盖**：按高标准规划、出题与验收，覆盖全部已确认考内范围；时间紧或题目难时如实报告进度与缺口，一切范围取舍或降级由学习者主动提出，不主动提议放弃章节、切速读或做考试耐力训练。
- **证据与真实性**：闭卷独立作答是唯一掌握证据（阅读、示范题、看答案、自评与外部聊天记录只作参考）；范围、考频、题型与作业题号只写有材料依据的内容，缺处如实标未知，不编造。
- **数据与文件边界**：账本、状态计算与页面渲染一律经 `prep.py`（长尾统计可只读查询 `prep.db`，不直接写库）；`raw/` 严格只读；临时验算脚本落 `<系统临时目录>/exam-prep/<course>/`（Windows 为 `%TEMP%`）。
- **根目录自动文件与自由笔记**：`练习.html` 随 `prep init` 生成，`考点.md`（分章 4 列表）在首次 `prep point import` 后生成，`备考纲要.md`（考情口径、轮次预安排表、待补疑点表）在首次写入非空 `exam_notes`、`roadmap` 或线索后生成（全空时不创建）。按天 `复习计划.md` 为可选独立文件，仅在学习者需要按天排期时在根目录维护；学习者也可随时要求生成速查表、易错点等自定义笔记，未经要求不向根目录散落过程草稿。
- **直白沟通**：面向学习者统一用直白汉语（考点、第 N 轮、错因；状态说成「未测 / 待复测 / 初步过 / 已过」对应「还没测 / 需再练 / 接近达标 / 已达标」），内部字段与工程术语留在内部。

## 协作策略与用户偏好（可按实况调整）

- **默认先确认再推进**：首次建库默认经停顿 1（核清材料与考情）与停顿 2（建出考点表后共商范围、轮次预安排与是否需要按天计划）再开练；仅当学习者明确授权跳过确认自主推进时，才直接落盘开练并简述采用假设与不确定性（区分“不看课件直接做题”与“授权跳过确认”）。中途遇边界、节奏或计划偏离时，同样先提建议再调整。
- **持久化用户偏好**：跨轮题量、呈现与节奏偏好可先从当次最新的 `prep status --json`（或 `prep course show --json`）读取 `course.preferences`，合并更新后用 `prep course set` 整组替换（≤8 条、单条 1–60 字且非空白；超限时保留原组请学习者取舍）。偏好只留在库内供内部遵守，不写入 `备考纲要.md`；不写入能力/人格标签，不改变闭卷验收底线，也不写入会导致整轮纯复测的笼统规则。

## 接手第一步

每次接手先查 `prep status`（已知要出题、调计划或复盘时直接用 `prep status --json`；同一轮内复用最新回执，仅在缺信息或状态已变化时补查），按返回值分流：

- 未初始化（`initialized: false`）→ 进入阶段 1，按 `references/scope-and-plan.md` 做材料轻分诊与默认停顿确认（获明确授权跳过确认时，简述假设后自主落盘开练）。
- 存在 `待批改` 轮次 → 用 `prep round show <id> --for-grade` 取回冻结卷面，按学习者意图重述公开题面（不泄露标答，勿转发回执）或收卷批改；已有待批改卷时不发布第二份。
- 按章查看时给 `status --json` 加 `--chapter "<完整章名>"`（同步筛选覆盖、队列、线索与涉及该章的 `roadmap` 轮次）；若 `has_study_plan_file` 为 `true` 且本次涉及出题或调计划，一并读取根目录 `复习计划.md`。

## 阶段路由

各规程按「进入取什么 → 做什么判断 → 何时停止写入 → 产出什么结果」组织，只从本文件单层引用。

| 当前任务 | 读取规程 | 配合入口 |
| --- | --- | --- |
| 建库、补料、调范围/权重、共商与修订纲要/计划 | [references/scope-and-plan.md](references/scope-and-plan.md) | `prep guide init` |
| 出题、改草稿、验算、发布 | [references/question-authoring.md](references/question-authoring.md) | `prep guide practice` |
| 收卷、批改、争议改判 | [references/grading.md](references/grading.md) | `prep guide grade` |
| 考后复盘 | [references/post-exam-review.md](references/post-exam-review.md) | `prep status --json` |

## 9 入口速查

| 入口 | 常用写法与职责 |
| --- | --- |
| `guide` | `prep guide [init\|practice\|grade] [--json]`：取白名单字段、主流程样例与独立操作示例 |
| `init` | `prep init --name <课程名> [--exam-date YYYY-MM-DD]`：初始化课程库 |
| `course` | `prep course show [--json]`、`prep course set`（`--file` 或 `--stdin`）：课程名、考试日期、考情、轮次纲要 `roadmap`、偏好 |
| `point` | `prep point` 下辖 `import` / `list [--ids 1,2]` / `update` / `split` / `delete`：考点目录与调整 |
| `clue` | `prep clue` 下辖 `add` / `list` / `resolve`：待补疑点与可追踪线索 |
| `round` | `prep round` 下辖 `draft` / `update` / `publish` / `grade` / `show` / `list` / `delete`（仅撤草稿/待批改）：练习轮次 |
| `status` | `prep status [--chapter <c>] [--json]`：进度、队列、轮次纲要进度（含 `course.has_roadmap`）、线索、`has_study_plan_file`、活跃轮 |
| `sync` | `prep sync [--all-views]`：只读重建 `练习.html`、`考点.md`（有有效点或已存在时）、`备考纲要.md`（有内容或已存在时）；`--all-views` 同时重建全部已批历史页，不触碰 `复习计划.md`、自定义笔记与 `views/mistakes.html` |
| `export` | `prep export` 下辖 `points` / `outline` / `feedback` / `mistakes`：导出材料 |

参数与载荷细节走 `prep guide <phase>`。写命令报错且提交状态不明时，先查库核实（初始化用 `prep status --json`，已批或改判用 `prep round show <id> --for-grade`）；确认已提交时绝不重复提交写命令，修复模板或文件占用后按报错提示只做只读重建（页面用 `prep round show [<id>] --html`，Markdown 或整套派生文件用 `prep sync`）；未提交的校验错误按提示修正输入。
