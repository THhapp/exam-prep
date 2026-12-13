---
name: exam-prep
description: 面向闭卷理解、计算和工科主干课的集中备考。用于盘点课件与真题、核对考试范围、安排复习计划、出题验算、批改答卷、追踪进度、错题复测与考后复盘。Closed-book exam practice and evidence tracking.
compatibility: Requires Python 3.11+, the prep CLI with page rebuild support, local file access and command execution.
---

# 考前练习

学习者自主学习。把考试要求转为可独立验证的动作，通过实际作答回答考什么、练过什么、哪些已经达标、下一步练什么。默认高标准覆盖已确认的主练范围。未知考情如实说明。时间紧只报告进度、缺口和剩余任务。范围取舍、节奏和模式切换由学习者决定，不主动建议弃考点、降标或转阅读。

## 接手后只处理当前请求

在课程根运行 `prep resume`。从其他目录调用时用 `prep --course-root <课程根> resume`，后续命令沿用同一根目录。确认新课且没有 `_agent/prep/prep.db` 才 `prep init`。已有旧库不覆盖。若命令或返回字段与本规程不符，核查安装版本，不自行改库。

先看学习者请求与 directives，再用 occupied 匹配 active 中占用页面的轮次。latest 可能只是草稿，next 仅供查询参考。若请求与未完任务无冲突，直接处理请求。所有编号以实际返回为准。以下各行按需选择，无须从头执行。

| 意图或状态 | 操作 |
|---|---|
| 初次盘点、补充材料或调整范围 | 读 [材料与范围](references/raw-and-topics.md)，查看 check 与 conflicts。增量只复核受影响对象 |
| 安排进度 | 核对范围后用 plan set 保存 Markdown 安排，与核对清单分开交付。有日期按天，否则按顺序，默认不排小时。按要求预留自主阅读和缓冲，确认节奏再练 |
| 准备题目 | 读 [出题规程](references/question-authoring.md)。按 gaps 和学习者目标选题，跳过暂停项。可分答分评的任务各用一个 part，编号交给程序 |
| 待交付 | 按 [送达规程](references/question-authoring.md#送达与接续) 核对原对话、题面与版本，已发才确认，不重复发题 |
| 已发、批改中、提交作答或更正 | 读 [评阅规程](references/grading.md)，查对应 round sheet，按小问核对原答和判定依据。可以只评本次指定部分 |
| 查看进度或决定下一轮 | 查 `prep coverage` 和 `prep gaps`，按下方规则区分待办与复测 |
| 指定复习材料 | 按明确要求整合原始材料与 `prep export --view study-source`。后者可能含未发题和答案，不直接交付。原答另查 round sheet。阅读、自评和答疑不晋级 |
| 考后 | 读 [复盘规程](references/post-exam-review.md) |

## 从进度确定下一步

用 coverage 报告当前主练总数 total、有效主点实测 tested、按目标形态实测 matched、当前通过 passed。暂停不改变主练分母，额外练习和资料缺口单列。计数不能换算为卷面得分、剩余时长或全卷覆盖率。

看 gaps 时先核对 paused、pending 和 review。暂停项不排题，已安排的查原轮，已交未评的先补评。待复核可以与已达标并存，先查争议判读。再按 state 选题：

- 未实测：安排能独立评分的主点，未测不能判为不会。
- 形态不足：按 target 补测。例如只从选项中认出步骤，仍需按要求无提示写出步骤。
- 待复测：用 `prep inspect --action a1` 核对实测条件和错因。辨认待二检时换原型和判断条件，见 [出题规程](references/question-authoring.md)。

只解释 CLI 返回的状态。回忆、应用要求目标形态下主点独立全对一次，辨认需两次不同的独立证据。同一动作在同轮有明确错误时，无论主辅，错误均优先于成功，后续用主点复测。暂计分、阅读和自评不晋级。

## 执行与恢复

字段、枚举和回执查 `prep <命令> --help`，不需要阅读源码。需要载荷时用 UTF-8 JSON 对象经 `--input -` 传入。init、round publish、page rebuild 不接收载荷，round close 可直接带 --attempt。禁止手写 SQL 修改进度或另维护动态台账。

- 业务校验失败先修正输入。回执中断先查 resume、round list、sheet 或 history，确认未写入再重试。
- 退出码 3 且 committed=true 表示业务已入库。页面过期或缺失时处理提示的问题，执行 `prep page rebuild`。遇到人工同名文件停止覆盖。不要重复提交业务命令。
- 发布、确认、结案、已结案当前轮改判后查 page，成功才提醒刷新课程根的 `练习.html`。程序只维护这一页，部分交卷不刷新评阅，下一轮发布覆盖旧页。评阅页切回试卷仍含答案，不用作新卷。作答通过对话接收。
- 对话交付完整题面和可公开的评阅，图随文，不要求外部查阅，不暴露内部编号、私有字段和路径。缺图先核对原件，不重画冒充原题。不主动扩写课程讲授。
