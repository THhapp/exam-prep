# prep 使用与数据约定

<a id="install"></a>

## 从源码安装与试用

初次使用可直接[下载完整安装包](../INSTALL.md)。以下步骤适用于保留源码目录的开发者。

宿主需要能加载本地 Skill、读取课程文件并执行终端命令。配套的 `prep` 使用 Python 3.11+ 标准库。请使用同一版本的 Skill 和 CLI。

1. 将整个 [skills/exam-prep/](../skills/exam-prep/) 复制到宿主的 Skill 搜索目录，保留 references 子目录。
2. 从仓库根选择一种安装方式。
   - 长期使用可运行 `uv tool install --editable .`。先确认不会替换其他项目使用的 `prep`。可编辑安装需要保留源码目录。
   - 临时试用可运行 `python -m venv .venv`，激活环境后运行 `python -m pip install -e .`。让宿主在该环境中执行命令，避免覆盖全局安装。
3. 在宿主中运行 `prep --help`，核对命令可用。按[开始使用](../README.md#开始使用)准备课程材料。第一代数据库请原样保留，另建新库。

## 命令约定

`prep --course-root <课程根> <命令>` 默认使用该目录的 `_agent/prep/prep.db`。省略课程根时使用当前目录。自定义 `--db` 位置请同时传课程根。只有 init 新建，既有文件拒绝覆盖。init、round publish 和 page rebuild 不收载荷，round close 可直接指定 --attempt。其余需要输入的命令接收 UTF-8 JSON 对象，用 `--input -` 或 `--input <文件>`。正文默认直接输出，--json 强制 JSON 字符串，--output 仅写新文件。命令失败检查标准错误。写入以单个命令为事务，校验失败时整批撤销。退出码 3 表示数据库已提交，见下文页面恢复，附件孤儿由 check 报告。每个命令的必填字段、可选字段、枚举和回执用 `prep <命令> --help` 查看，不需要阅读源码。

## 按工作顺序调用

| 任务 | 命令与约定 |
|---|---|
| 开始 | init 后 status set 登记 name、phase、date、scene、exam、profile。date 可空，scene 决定适用口径。status show 查看 |
| 材料 | material scan 列 raw 文件，import 登记原件和转写稿，list 回查，revise 整组更新 segments，retire 带 id、reason 保留旧引用。check 仅列已登记但缺去向的片段、无来源动作、缺文件与失联配图，不证明材料完整。退场不清除历史来源，需核对关联动作 |
| 训练范围 | catalog import 按章导入，show 查询。每个动作自动得到稳定 ID，局部 key 在批内唯一。source 可为一个或多个 material 与 locator 对象。claim import 登记口径，list 回查。target 用 course、章名、主题名或动作 ID，名称写入时绑定范围。旧记录若无法区分重名目标，会在 ambiguous 中列出并暂停应用，需按原意明确重登。重名主题用 {"chapter":"章名","topic":"主题名"}，章级可只给 chapter。course 和动作 ID 优先于同名标题。场景缺省为通用。只有适用于当期的权威明示能降档，包括正式大纲 |
| 调整 | directive add 保存学习者原意，revoke 用 id、reason 撤回。scope show 给出现行范围，scope diff 查询变更。写入前用 --preview 预览。catalog revise 的 split 使用新动作数组，即使只有一项也可替换旧要求。catalog link 逐条复核退场证据 |
| 计划 | clue import/list/resolve 登记或关闭线索。plan set/show 保存人工安排的 Markdown 正文。overview、coverage、gaps、inspect 支持 --chapter、--topic、--action。暂停只影响排程，仍计入分母 |
| 发题 | round prepare 可加 --publish，或另用 round publish --round r1。配图用 questions[].images 相对路径数组。每轮内 part 的 key 唯一。可独立作答、独立评阅的小问各用一个 part；同一动作可分属多个 part，在每个 part 中只登记一次。公共条件、单位和并排短表放 stem，prompt 只写本问要求。题号与小问号由程序生成，stem、prompt 不手写编号。重做传 redo 指向原轮次并沿用原题 key。修改已准备的题面时先 cancel 写明 reason，再 prepare 新版本。publish 与 prepare 回执均含 version，实际送达后 round confirm --round r1 提交 |
| 评阅 | round list/show 查看，show 加 --internal 才显示评分依据。round sheet --attempt t1 取待评槽位。attempt receive 可分批提交。round grade 的 extra 数组按 part、action、role、form、reason 追加事后映射，先入库再取批改单。最后一次带 --close 或单独 round close --attempt t1。评阅按 part 核对原答与标答的等价性，有疑义时用反例或代入结果核查。交白卷仍需提供有效处置 |
| 纠错 | review list 查存疑，review resolve 与 correct 用当前判读 ID、内部修订原因 reason 和替代 judgement。有效判读的 note 会进入可公开的评阅。更正标准答案必须同时提供顶层 answer、新的非空 points 数组。原有 check 时同步替换 check（method、result），不得沿用旧核验。同问其余有效判读回到待复核。history 保留历次版本。stats 显示错因、实练次数与覆盖 |
| 交付 | export --view 取 topics、plan、paper、feedback、summary 或内部 study-source。paper 和 feedback 传 --round 或 --attempt，保存 Markdown 时配图随文复制。讲评不提前展开未交齐的共享题。course finish/reopen 带 reason。结束课程不删除资料 |

写入示例见各命令 --help 及下方合成流程。回执丢失先查 resume、round list 或 history，禁止自动重发。手写答卷可提供课程相对路径 locator，另给 answer 摘要便于讲评。仅把已确认可以公开的文字放入 stem、prompt 和题图。程序无法保证题意唯一、图片语义或验算结论正确。

## 读写语义

- resume 和 overview 返回相同结构。occupied 为占用练习页的活动轮次，course.page_round 是页面对应轮次，latest 为最后创建的轮次。active 含草稿。next 仅提示查询。check、review、conflicts 和 clues 分开核对。
- coverage 只统计当前主练。total 为动作总数，tested 为有效主点实测数，matched 为至少一次形态匹配的实测数，passed 为当前通过数。后两者不能混用。gaps 含主练及额外练习的未通过或待复核项，选题排除 paused。恢复只解除暂停，移出须撤回原指令。
- stats 的 historical 按当前版本的错因次数计，affected 按动作去重，open 为当前未消项错因，excluded 为排除数，rounds 为有有效判读的轮数。全部版本查 history。--round 与 --attempt 限定判读记录，不能把整体动作状态当作当轮统计。
- export 的 paper、feedback 只按整轮导出，拒绝章节、主题与动作过滤。study-source 为内部素材，可能包含未发布答案，无完整 responses。原答用 round sheet 回取。--output 仅用于读取命令，不能覆盖原件、工作层或现有文件。
- 作答状态、判读处置、有效表现及异常组合见 [评阅规程](../skills/exam-prep/references/grading.md)。missing 是未评槽位，awaiting_response 是待收小问，awaiting_grade 是已交未评槽位。接收后不重传同一小问。更正沿用未显式变更的实测形态、主辅和条件。

### 改判时区分修订原因和评语

`correct` 与 `review resolve` 将顶层 `reason` 留在内部记录中，可通过 `history` 的 `revision_reason` 追溯。它不能代替有效判读需要的 `judgement.note`。例如复核手写答案后，内部原因可以是“重新核对答卷第二行”，公开评语则写“5 是间隔数，计入起点共有 6 个样本”。

旧版已将原因与评语拼入同一字段的改判记录仍可在历史中查询。重新生成的评阅不展示这些无法可靠拆分的旧评语。已有静态文件不会自动改变。

## 合成流程

在新目录执行 `prep init`。以下每条命令附加 `--input -`，将紧随其后的对象作为标准输入。示例假设实际送达后再确认，练习完成后 coverage 为 1 项主练、1 项通过。

`prep material import`

```json
{"items": [{"role": "课堂", "reference": "第一节"}]}
```

`prep catalog import`

```json
{"chapter": "甲", "source": {"material": "m1", "locator": "定义"}, "topics": [{"title": "区间", "actions": [{"key": "ends", "target": "回忆", "requirement": "无提示写出闭区间端点规则"}]}]}
```

`prep round prepare --publish`

```json
{"phase": "首测", "questions": [{"key": "q", "stem": "按实数区间定义回答。", "parts": [{"key": "p", "prompt": "闭区间是否包含端点？", "slots": [{"action": "a1", "role": "主", "form": "回忆"}], "private": {"answer": "包含两个端点", "points": ["两端均包含"]}}]}]}
```

`prep round confirm --round r1`

```json
{"version": "v1"}
```

`prep round grade --attempt t1 --close`

```json
{"responses": [{"part": "p", "state": "已作答", "answer": "两端均包含"}], "judgements": [{"slot": "s1", "disposition": "有效", "result": "独立全对"}]}
```

<a id="page"></a>

## 当前轮次的离线练习页

课程根固定生成 `练习.html`。草稿不占用页面。同一时间只允许一个待交付、已发或批改中的轮次。发布给出无答案试卷，确认后补轮号。部分提交不更新，整轮结案才生成评阅。当前轮改判自动替换，历史纠错不换卷。撤销当前卷显示提示。关闭课程仍可重建页面。

写命令提交后返回 page，包含文件名、状态、字节数和更新结果。若页面写入失败，退出码 3 和 committed=true 表示业务已提交，保留旧文件。用 `prep resume` 查看 page，解决问题后只运行 `prep page rebuild`。浏览器需手动刷新。程序用课程与修订标记识别自己的文件，不接受同名人工文件。工作层的 page.pending 为待替换成品，需与课程根同卷。设置环境变量 PREP_PAGE_MAX_BYTES 可按最终文件字节数限制体积，默认 0 不限。

页面只嵌入题面 PNG、JPEG、WebP，按摘要核对资源。原答取 answer，不公开 locator 文件。共用条件下有未交齐小问时整组不发解答。待复核小问隐藏争议答案。评阅文件含答案，切换视图只供个人重看。打印输出当前完整视图，不受筛选限制。

正文支持行内代码、代码围栏、简单竖线表格、行内 `\(...\)` 和块级 `$$...$$`。仅含公式的页面内嵌 KaTeX 0.16.25（MIT，分发文件 katex.min.js 与 KaTeX-LICENSE.txt），使用浏览器原生 MathML 排版，不下载字体。建议用支持 MathML 的现代浏览器。关闭脚本时可读公式原文。浏览器不读数据库、不发送作答，也不从网络加载内容。
