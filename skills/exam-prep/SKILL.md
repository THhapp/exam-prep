---
name: exam-prep
description: >-
  Structured concentrated exam-preparation workflow for closed-book technical,
  computational, and engineering university courses. Use when the user asks to
  organize course exam scope from slides/homework/past exams, run low-burden
  diagnostics, build high-standard study plans, generate and grade timed
  practice rounds with per-topic evidence logging, prepare final-sprint reading
  sheets, or conduct a post-exam workflow retrospective.
---

# Exam Prep Workflow (`exam-prep`)

面向**闭卷理解 / 计算 / 工科主干课**的考前集中备考协作流程。底层课程知识、作答证据与状态全部经 `prep` CLI（单文件 SQLite）读写，禁止手改底层库文件。

## 核心红线（全流程生效）

1. **默认高标准高质量，取舍由学习者主动发起**：默认按高标准全覆盖排程、出题与验收，显式对齐考试目标与时间约束。严禁因“速通/时间紧”擅自降低标准、水化核心要求，**默认也不主动提议放弃范围或切换为定向速读**。若高标准体量明显超出预算，仅客观说明所需体量并按高权重优先排满；范围放弃与模式切换一律由学习者自行提出并说明边界后再执行。
2. **独立读课件边界**：学校原课件由学习者独立阅读与重读，不另制课程学习笔记；读课件不纳入 AI 协作流程，学习者可带入一手「印象薄弱清单」作为初始线索。
3. **学习者交付自包含、零检索负担**：面向学习者的对话、复习计划、题目、讲评与考前速读材料必须独立完整、**不包含外链**。原件路径、页码与题号定位保存在内部记录供 agent 溯源即可，不向学习者过多展示。
4. **工作区三层隔离与临时文件零污染**：
   - **人读层**（`<course_dir>/`）：学习者按需查看的温习/速读 `.md`，以及平时已有的整理笔记。
   - **只读原始底座**（`<course_dir>/raw/`）：人类导入或亲手写的一手资料（课件、真题、作业、实验/项目过程笔记等）。**对 Agent 严格只读不改**，任何由脚本或 Agent 生成的粗加工稿不得写回 `raw/`。
   - **Agent 工作层**（默认 `<course_dir>/_agent/prep/`，按需建立，不预建空目录；若宿主仓库另有约定则从之）：存放 `prep.db`（课程 SQLite 库）与 MinerU 等工具转换出的课件/题库粗加工 Markdown。`manifest.path` 统一记录**相对于 `<course_dir>` 的路径**，确保整门课迁移或归档时不失效。
   - **出题验算优先纯内存执行**（如 `python -c "..."` 配合 `sqlite3.connect(':memory:')`），不落盘临时文件；必须落盘的临时文件（如按页渲染的复核 PNG、临时验算脚本或中间输出）统一放入**系统临时目录**（如 `%TEMP%/exam-prep/<course>/` 或 `/tmp/exam-prep/<course>/`），**严禁散落在课程目录、笔记库或代码仓库中**。

## 接手与渐进式读取顺序

接续一门课的备考时，**先拉摘要、再按需下钻**：

1. 先弄清学习者本轮意图（建总表 / 摸底 / 排计划 / 出题 / 讲评 / 考前速读 / 考后复盘）。
2. 运行 `prep --db <course_dir>/_agent/prep/prep.db overview` 获取全局摘要（目标与时间、高标准红线提示、未消项诊断线索、活跃复习画像、各章「已达标 / 待攻克」统计）。
3. 仅在涉及具体章节或出题讲评时，运行 `prep --db <course_dir>/_agent/prep/prep.db inspect --ch <chapter>` 下钻该章的知识总表、本校口径、验收要点与历史证据。

## 六阶段工作流与按需参考文档

按当前所处阶段，**仅在进入对应阶段时读取下方 `references/` 文档**：

| 阶段 | 核心动作 | 按需读取的规程 |
| --- | --- | --- |
| **阶段 1 · 定目标与定范围** | 对齐考试目标（默认高标准）与时间；扫描只读 `raw/`（及同单元已有的粗加工稿与人读笔记）登记 `manifest`；一次性基于现有资料建全 `topics` 知识总表，接入一手印象薄弱清单 | [raw-and-topics.md](./references/raw-and-topics.md) |
| **阶段 2 · 低负担摸底（15～20 分钟）** | 有合适近期校内样卷做**半卷轻摸底**（只做选择与简答，大题不手写、仅标思路自评写入 `diagnostic_clues`，严禁写进 `evidence_log`）；无样卷做**两步漏斗摸底**（明确不会的不测，只探模糊项与自以为稳的高权重核心） | [question-authoring.md](./references/question-authoring.md) |
| **阶段 3 · 制定可执行计划** | 按高标准全覆盖排程交学习者确认。呈报保持精简：① 显式复述考试目标与剩余时间；② 覆盖账单对学习者仅呈 **「已达标」vs「待攻克」** 两档；默认不主动提放弃或切速读 | — |
| **阶段 4 · 分轮练习** | 约 20 分钟限时轮换（高区分度概念短题交叉 ＋ 主应用题攻坚），答案留交卷后。严格执行三步出题工序与 4 项发题前门禁（含外部确定性验算） | [question-authoring.md](./references/question-authoring.md) |
| **阶段 5 · 当轮讲评与证据更新** | 按「题号＋知识点」从第一处偏差推导讲评；**当轮直接对点经 `prep log add` 写入轻量证据 Log**，并用 `prep round close` 通过结案门禁；仅在跨题习惯变化时更新 `profile` | — |
| **阶段 6 · 考前收尾** | 默认维持高标准练习；仅在学习者自行提出切换并明确时间与取舍边界后，输出按时间分档、独立完整不含外链的考前定向速读 `.md` | — |
| **尾程 · 考后工作流复盘** | **面向备考工作流本身**（非知识温习），按 4 维检查失真点、摩擦点、交付质量与反哺落点 | [post-exam-review.md](./references/post-exam-review.md) |

## `prep` CLI 精确命令速查

所有读写操作统一通过 `prep --db <course_dir>/_agent/prep/prep.db <subcommand>` 执行（报错即 `exit 1`，按提示自纠）：

```text
init
manifest add --doc-id ID --path PATH --format {pdf,md,docx,img,audio,other}
             --layer {原件,粗加工稿} --role ROLE --tier {必查,按需} --state STATE
             [--coverage TEXT] [--paired-doc-ids JSON] [--extraction-risk TEXT]
manifest list [--output PATH]
manifest update --doc-id ID [...可选更新字段]

topic upsert --topic-id ID [--chapter CH] [--title TEXT] [--slide-ref TEXT]
             [--exam-priority {核心重点,一般必考,可能考,了解,明确不考}]
             [--scope-unverified {0,1}] [--target-level {辨认,手写输出}]
             [--acceptance-note TEXT] [--evidence-sources JSON]
             [--conflict-note TEXT] [--course-conventions TEXT] [--refs TEXT]
topic import PATH                                 # 读取 UTF-8 JSON 对象数组

overview [--output PATH]
inspect [--ch CH] [--topic ID] [--only {todo,core}] [--output PATH]

round open --round ID --question Q1 [--question Q2 ...] [--source-ref TEXT]
round set-q --round ID --question ID --state {待作答,已作答,交白卷,未触达,已改阅读} [--source-ref TEXT]
round close --round ID                            # 结案门禁：已作答/交白卷题均须已落盘 Log

log add --round ID --question ID --topic ID --role {主,辅} --form {辨认,手写}
        --result {独立全对,受提示完成,猜对或有疑,错或部分错,未触达} [--note TEXT]
log mark-typo --log-id INT --reason TEXT          # 降权不抹除原始错因统计

status set [--target-standard TEXT] [--exam-date DATE] [--remaining-budget TEXT]
           [--current-stage TEXT] [--learner-scope-directives TEXT]
           [--next-action TEXT] [--chapter CH --chapter-note TEXT]
clue add --clue-id ID --source {一手薄弱清单,摸底大题思路自评,粗加工手写笔记}
         --chapter CH --detail TEXT [--topic ID]
profile set --note TEXT [--note TEXT ...]         # 1～5 条非空活跃复习画像
```

### 证据判定与派生口径要点（由 CLI 确定性计算）
- `result` 5 选 1：`独立全对` / `受提示完成`（不升级不覆缺） / `猜对或有疑`（不升级不覆缺） / `错或部分错`（**审题后不会放弃/交白卷必须记此项**，触发立即降级与连胜归零） / `未触达`（不入证，不消项诊断线索）。
- 综合大题凡构成独立得分步骤均允许标多个 `主` 点；`辅` 点错照降级（连续 2 次独立 `辅` 点全对可恢复原态与有效轮次），`辅` 点对不触发正常升级。
- 对外「已达标」：`手写输出` 类至少 1 次主考点无提示 `独立全对`；`辨认` 类至少 **2 轮不同易混点无猜测 `独立全对`**；后续一旦再出错立刻降回「待攻克」。
- 事后确认笔误统一用 `log mark-typo`（降权不抹除原始错因统计），不另设手工状态覆写。
