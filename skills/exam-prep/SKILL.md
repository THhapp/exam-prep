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

面向闭卷理解、推导与计算类课程考试拿分。把考试要求转成可独立验证的考点与轮次预安排，通过一轮轮闭卷作答、逐问评阅与错题渐进滚动复测，回答考什么、练过什么、哪些已达标、下一步练什么。一门课（或一个独立考试科目）对应一个独立课程目录与独立数据库。

下文以 `prep` 简写 `python "<SKILL_DIR>/scripts/prep.py" --dir "<COURSE_DIR>"`（`--dir` 省略时默认当前目录）。JSON 输入用 `--file <path>` 或 `--stdin` 二选一；字段白名单与可串行样例直接跑 `prep guide <init|practice|grade>` 获取。

## 默认高标准

按高标准规划、出题与验收，覆盖全部已确认的考内范围。时间紧或题目难时照常报告进度、缺口与剩余任务；一切范围取舍与策略降级由学习者主动提出。绝不主动建议放弃章节、切速读或做考试耐力训练。

## 数据与文件边界

- 账本、状态计算与页面渲染一律经 `prep.py`；做长尾统计时可只读查询 `prep.db`，严禁绕过 `prep.py` 直接写库。
- 程序自动维护三份根目录文件：`练习.html` 随 `prep init` 立即生成；`考点.md`（分章 4 列表）在首次 `prep point import` 后生成；`备考纲要.md`（考情口径、轮次预安排表、待补疑点表）在首次写入非空 `exam_notes`、`roadmap` 或线索后生成（全空时不创建）。按天 `复习计划.md` 为可选独立文件，仅在学习者确认需要按天排期时在根目录创建维护；学习者也可随时要求生成速查表、易错点等自定义笔记，未经要求绝不向根目录散落过程性草稿。`raw/` 严格只读，临时验算脚本落 `<系统临时目录>/exam-prep/<course>/`（Windows 为 `%TEMP%`）。
- 与学习者沟通统一用直白汉语：考点、第 N 轮、错因；状态说成「未测 / 待复测 / 初步过 / 已过」对应「还没测 / 需再练 / 接近达标 / 已达标」。内部程序术语留在内部。

## 证据与偏好

- 闭卷独立作答是唯一的掌握证据；阅读、示范题、看答案、自评与外部聊天记录只作参考。
- 范围、考频、题型与作业题号只写有材料依据的内容，缺处如实标未知，绝不编造。
- 跨轮呈现与节奏偏好先从 `prep course show --json` 读取 `course.preferences`，合并同义项、更新冲突项、保留其他项，再用 `prep course set` 整组替换。最多 8 条，每条 1–60 字且非空白；仍超限时保留原组，请学习者选择取舍。偏好只留在库内供内部遵守，不写入 `备考纲要.md`；不写入能力/人格标签，也不写入会覆写渐进滚动配额（如“先清空全部错题再推新章”）或改变闭卷验收标准的条目。

## 接手第一步

每次接手先执行 `prep status`，按返回值分流：

- 返回未初始化（`--json` 中 `initialized: false`）→ 进入阶段 1 建库；先按 `references/scope-and-plan.md` 输出情报现状卡并停笔，收到学习者回复前不 `prep init`、不导入考点、不出题。
- 存在 `待批改` 轮次 → 从 `active_round.id` 用 `prep round show <id> --for-grade` 取回冻结卷面，按学习者意图仅重述公开题面（不泄露标答）或收卷批改；已有待批改卷时不直接发布第二份。
- 需要完整轮次纲要 `roadmap`、按章筛选或未截断队列/线索时补读 `prep status --json`（按章加 `--chapter "<完整章名>"`，同时筛选覆盖、队列、线索与涉及该章的 `roadmap` 轮次）；若 `has_study_plan_file` 为 `true` 且本次涉及出题或调计划，一并读取根目录 `复习计划.md`。

建库后在停顿 2 与学习者充分共商考点范围、轮次预安排与是否制定按天 `复习计划.md`（支持多轮讨论），确认后再按学习者明确指令开练（仅当学习者首句明确同时放弃考点确认、路线确认与按天计划询问时，可先落盘并在对话中给 1 行摘要后直接开练；「直接开始练习」「不用先看课件」不构成此例外）；复习中途遇边界、节奏或计划偏离时，同样先短问建议再动手推进。

## 阶段路由

每份规程按「进入取什么 → 做什么判断 → 何时停止写入 → 产出什么结果」组织，只从本文件单层引用。

| 当前任务 | 读取规程 | 配合入口 |
| --- | --- | --- |
| 建库、补料、调范围/权重、共商与修订纲要/计划 | [references/scope-and-plan.md](references/scope-and-plan.md) | `prep guide init` |
| 出题、改草稿、验算、发布 | [references/question-authoring.md](references/question-authoring.md) | `prep guide practice` |
| 收卷、批改、争议改判 | [references/grading.md](references/grading.md) | `prep guide grade` |
| 考后复盘 | [references/post-exam-review.md](references/post-exam-review.md) | `prep status --json` |

## 9 入口速查

| 入口 | 常用写法与职责 |
| --- | --- |
| `guide` | `prep guide [阶段] [--json]`（阶段取 `init` / `practice` / `grade`）：取白名单字段与端到端 JSON 样例 |
| `init` | `prep init --name <课程名> [--exam-date YYYY-MM-DD]`：初始化课程库 |
| `course` | `prep course show [--json]`、`prep course set`（输入走 `--file <p>` 或 `--stdin`）：课程名、考试日期、考情、轮次纲要 `roadmap`、偏好 |
| `point` | `prep point` 下辖 `import` / `list [--ids 1,2]` / `update` / `split` / `delete`：考点目录与调整 |
| `clue` | `prep clue` 下辖 `add` / `list` / `resolve`：待补疑点与可追踪线索 |
| `round` | `prep round` 下辖 `draft` / `update` / `publish` / `grade` / `show` / `list` / `delete`（仅撤草稿/待批改）：练习轮次 |
| `status` | `prep status [--chapter <c>] [--json]`：进度、队列、轮次纲要进度（含 `course.has_roadmap`）、线索、`has_study_plan_file`、活跃轮 |
| `sync` | `prep sync [--all-views]`：只读重建 `练习.html`（总是）、`考点.md`（有有效点或文件存在时）、`备考纲要.md`（有考情/纲要/未关线索或文件存在时）；加 `--all-views` 同时重建全部已批历史页，不触碰 `复习计划.md`、自定义笔记与 `views/mistakes.html` |
| `export` | `prep export` 下辖 `points` / `outline` / `feedback` / `mistakes`：导出材料 |

参数细节与载荷结构一律走 `prep guide <phase>`。报错明确已建库或已提交时，绝不重复提交写命令，排除占用后按报错提示只重建派生文件：页面重建用 `prep round show --html`（初始化/发布/删卷）或 `prep round show <id> --html`（批改/改判），`考点.md` / `备考纲要.md` 或整套派生文件重建用 `prep sync`，并用 `prep status --json` 核对当前轮；未提交的校验错误按提示修正输入。
