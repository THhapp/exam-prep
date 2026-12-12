---
name: exam-prep
description: Closed-book exam preparation for technical, computational and engineering courses. Use for organizing slides, homework and past exams, building revision plans, running practice rounds, grading answers, tracking gaps, and preparing self-contained final review material. 面向闭卷理解、计算、工科主干课的考前集中备考。
---

# 集中备考

学习者决定范围取舍、训练模式、作答方式和节奏。默认高标准全覆盖。时间紧时说明进度、缺口和剩余工作，不擅自降标，不主动提议弃考点、切速读或以阅读替代练习。所有面向学习者的材料在对话中独立完整。避免内部编号、路径、外链和无关统计。

## 接手

在课程根执行 `prep resume`。仅新课执行 `prep init`，已有旧库保留原样。可用 `prep --course-root <课程根> ...`。所有写入用 UTF-8 JSON 经 `--input -` 管道传入，字段查 `prep <命令> --help`。不写 SQL，不手维护进度或错题清单。程序负责覆盖、掌握、复测和漏评检查。读取失败先查原因，不自动重试写操作。

1. 查看 active、学习者指令、资料缺口和待复核项。已撤回指令不再执行。核实待交付版是否真的发过，再补确认。已发轮次先取 `round show --round r1` 与 `round sheet --attempt t1`。编号一律用实际返回值。未收到答卷不代答，未评不算错。
2. 初始化和补材料读 [材料与范围](references/raw-and-topics.md)。无权威资料也可从已确认授课内容开练。交付四列核对清单，列出未知边界。可用旧卷部分题摸底，学习者可跳过。自评和答疑只作线索。
3. `plan set` 保存独立阅读、首测、补练、综合复打和缓冲的宏观安排。有日期按天，无日期按顺序。默认不排小时，先确认节奏。若学习者先自行看完课件，等其准备好再练。计划与范围清单分别交付。
4. 读 [出题与验算](references/question-authoring.md)。按 `gaps`、`inspect --action a1` 和指令选题。先按章找遗漏，再针对缺口，最后交叉验证迁移。阶段可交错。暂停项保留分母，额外练习单列。按独立推理步数和讲评负担控制单轮，优先最小充分题组，允许分批答。纯大题考试也可用辨认题诊断，但须按目标形态复测。

## 发题和评阅

- `round prepare --publish` 一次登记题面、配图、每问私有答案与评分点、主辅动作及实测计划。可独立评分的步骤各列主点。辨认登记原题 origin 和易混 condition，同题重做保留原标识，只换数字沿用条件。应用题填写实际验算方法、结果和典型错解。材料有歧义先核查。只向学习者展示返回的 paper 与附图。实际发出后用 `round confirm --round r1` 登记版本，必要时下一回合补记。
- 交卷后取批改单和 `round show --round r1 --internal`。核对原图、手写原答、等价解与条件，按第一处偏差归责，后续推演独立判分。小问可有多槽位。题面自带数据不算临时提示，泄露答案的步骤不能证明独立回忆。仅确认审题后不会才记交白卷。字迹不清或题源冲突挂待复核。实测形态和主辅改变时显式给出。暂计分和掌握分开。
- 用 `round grade --attempt t1 --close` 同批提交 responses 与 judgements。分批可先 `attempt receive` 或不带 --close，按 missing 续评。不得替漏出的槽位填错。用 `correct` 追加更正，纯笔误排除不会自动产生成功。辅点失败需主点复测，辨认要跨轮、跨原题、跨条件二检。
- 用 `export --view feedback --attempt t1` 取讲评底稿。未交齐的共享题不提前公布解法。按进度一句话、完整题干与附图、逐问原答和标答对照、首处偏差与下轮目标交付。正确项简短确认，长推导单列。缺附件先定位受影响小问，不能重写冒充原题。学习者看进度和下步，避免反复堆叠指标。

## 考前与考后

学习者主动要求阅读时，保留未完成点，按需要从 `export --view study-source` 内部素材组织真题精读、简答、易错辨析或精简类课件全览。按章拆分，先给可直接阅读的内容。每题含完整条件、解法、关键推导、适用边界和易错对照。核对原页与第三方答案，清除转写残链，保留教学所需 URL 字面量。图随文，公式可读，不要求点开、翻查或互动。阅读不晋级。恢复训练先查 resume。

考后按 [复盘规程](references/post-exam-review.md) 输出只读结论。
