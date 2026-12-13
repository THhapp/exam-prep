# 材料与范围

课程根的人读层只放学习者需要的成稿。`raw/` 永远只读，`_agent/prep/` 按需存单课库、附图和工作稿。遵守宿主同步大小限制，超限原件只登记逻辑引用和可用性。用宿主直接读取文档和图片，不自动上传。必要临时文件放系统临时目录下的 `exam-prep/<course>/`。

## 盘点材料

1. 用 `prep status show` 核对课程。用 `prep status set` 只补已知信息，日期 date 用 YYYY-MM-DD，考试场景 scene 决定哪些口径适用。未知日期、题型、分值留空，不阻塞开练。
2. 对照 `prep material scan` 和 `prep material list`。扫描只列文件。用 `prep material import` 分批登记，path 相对课程根，库外材料用 reference。先登记原件，再把转写稿的 pairs 指向原件编号数组。
3. 用 segments 记录片段。locator 区分电子页、印刷页和题号，risk 标注 OCR 风险，checked 说明已核内容。对照原件检查目录、图形页、公式、表格、否定词和教师原话。无法读取的部分列为缺口，先推进其他内容。
4. 外部答疑、自评、印象用 `prep clue import`，关联动作或章节。核实后用 `prep clue resolve` 记录结论。线索关闭不代表通过。

## 建立训练目录

先分清本课教了什么和本场考什么。核对试卷是否提供公式、表格、语法或数据。缺少权威考情时，从可核实的授课内容建立主练，明确未知边界，不推断考频。

按章用 `prep catalog import` 登记。每个动作的 requirement 写清给定条件、独立操作和通过标准。target 取辨认、回忆或应用。能独立失分且补练方式不同就拆开，检查改变解法的条件和并列子类型。表面数值变化不拆。

- source 指向材料和位置，例如 `{"material":"m1","locator":"第 3 页例题第二问"}`。整章共用来源可放顶层，例外在动作上单列。外部假设标 candidate 或暂不填来源。无有效课程依据时示范练习单列。
- 批内 key 只用于对应导入结果。后续用返回的动作 ID。用 `prep catalog show` 回查，再登记针对这些对象的考试依据。

## 核对考试范围

- 用 `prep claim import` 记录规则、依据、原话出处和适用场景。场景限定的依据填 scene，省略表示通用。只有适用于本场的权威明示（包括正式大纲、教师明确要求）才能定为了解或明确排除。模糊措辞、往届未考、他校习题均不可。冲突保留主练，明确替代旧依据时填 replaces。
- 范围的 target 用动作 ID、整章 `{"chapter":"章名"}`、章内主题 `{"chapter":"章名","topic":"主题名"}` 或全课 `course`。遇到 conflicts，用 `prep scope show` 查看 basis 和 ambiguous，对照 `prep claim list` 和 resume 的 directives 核查。旧歧义记录未生效，确认原意后按明确路径重登，不猜章名。
- 学习者明确指示才用 `prep directive add`。暂停和阅读只影响排程，恢复只解除暂停，撤回移出用 `prep directive revoke`。影响已有范围时先给对应的 claim、directive 或 catalog 写命令加 `--preview`，核对变化后去掉该参数提交。

## 反查与交付

逐问反查作业、例题、真题和重点。用 `prep material revise` 整组替换 segments，保留其他片段，outcome 写动作编号、待核原因、重复出处或不训练的依据。用 `prep check` 查已登记的缺口，另查目录外图页和捆绑动作。空清单不能证明无遗漏。

用 `prep export --view topics` 交付章节、动作、训练范围和验收形态，另列未知信息与冲突。按需汇总材料数量、可读性和范围变化，指出哪些缺失会影响判断。计划单独交付。补材料时只复核受影响对象。改变要求用 `prep catalog revise` 的 split 替换，退场保留历史。仅有原答独立步骤支撑才用 `prep catalog link` 复核关联。变更后重查范围和进度。
