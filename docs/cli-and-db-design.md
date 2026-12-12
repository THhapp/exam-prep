# prep 第二代使用与数据约定

`prep --course-root <课程根> <命令>` 默认使用该目录的 `_agent/prep/prep.db`。省略课程根时使用当前目录。自定义 `--db` 位置请同时传课程根。只有 init 新建，既有文件拒绝覆盖。所有载荷为 UTF-8 JSON 对象，用 `--input -` 或 `--input <文件>`。正文默认直接输出，--json 强制 JSON 字符串，--output 仅写新文件。命令失败检查标准错误。写入以单个命令为事务，失败时整批撤销，附件孤儿由 check 报告。

## 按工作顺序调用

| 任务 | 命令与约定 |
|---|---|
| 开始 | init 后 status set 登记 name、phase、date、scene、exam、profile。date 可空，scene 决定适用口径。status show 查看 |
| 材料 | material scan 列 raw 文件，import 登记原件和转写稿，list 回查，revise 整组更新 segments，retire 带 id、reason 保留旧引用。check 查缺页去向、无来源动作、缺文件与失联配图 |
| 训练范围 | catalog import 按章导入，show 查询。每个动作自动得到稳定 ID，局部 key 在批内唯一。source 可为一个或多个 material 与 locator 对象。claim import 登记口径，list 回查。target 用 course、章名、主题名或动作 ID，重名时改用动作 ID。场景缺省为通用。只有当期明示能降档 |
| 调整 | directive add 保存学习者原意，revoke 用 id、reason 撤回。scope show 给出现行范围，scope diff 查询变更。写入前用 --preview 预览。catalog revise 的 split 使用新动作数组，即使只有一项也可替换旧要求。catalog link 逐条复核退场证据 |
| 计划 | clue import/list/resolve 登记或关闭线索。plan set/show 保存人工安排的 Markdown 正文。overview、coverage、gaps、inspect 支持 --chapter、--topic、--action。暂停只影响排程，仍计入分母 |
| 发题 | round prepare 可加 --publish，或另用 round publish --round r1。配图用 questions[].images 相对路径数组。每轮内 part 的 key 唯一。重做传 redo 指向原轮次并沿用题号。修改已准备的题面时先 cancel 写明 reason，再 prepare 新版本。实际送达后 round confirm --round r1 提交 version |
| 评阅 | round list/show 查看，show 加 --internal 才显示评分依据。round sheet --attempt t1 取待评槽位。attempt receive 可分批提交。round grade 的 extra 数组按 part、action、role、form、reason 追加事后映射，先入库再取批改单。最后一次带 --close 或单独 round close --attempt t1。交白卷仍需提供有效处置 |
| 纠错 | review list 查存疑，review resolve 与 correct 用当前判读 ID、reason 和替代 judgement。更正标准答案同时提供顶层 answer，同问其余已有判读回到待复核。history 保留历次版本。stats 显示错因、实练次数与覆盖 |
| 交付 | export --view 取 topics、plan、paper、feedback、summary 或内部 study-source。paper 和 feedback 传 --round 或 --attempt，保存 Markdown 时配图随文复制。讲评不提前展开未交齐的共享题。course finish/reopen 带 reason。结束课程不删除资料 |

写入示例见各命令 --help 及 [完整流程](field-evaluation.md#interface)。回执丢失先查 resume、round list 或 history，禁止自动重发。手写答卷可提供课程相对路径 locator，另给 answer 摘要便于讲评。仅把已确认可以公开的文字放入 stem、prompt 和题图。程序无法保证题意唯一、图片语义或验算结论正确。

## 状态如何产生

SQLite user_version 为 2。records 按类型保存课程、材料、动作、依据、指令、不可变题面内容与轮次元信息。slots 唯一约束轮次、小问、动作。attempts 固定实际顺序，responses 保存分批作答，judgements 通过 previous 追加修正。外键、唯一约束和写入时的业务检查共同维护关联。单人轮流接手，无后台服务。

派生只取每条判读链的末端，按尝试顺序重放。明确错误优先于同轮成功，主辅失败均清空成功序列。只有目标形态下的主点独立全对才晋级。辨认要求两次成功的轮次、原题和条件均不同。更正不会新增尝试。课程范围与掌握分开，分母只统计当前主练。零分母显示计数，不推算全卷覆盖率。

<a id="page"></a>

## 当前轮次的离线练习页

课程根固定生成 `练习.html`。草稿不占用页面。同一时间只允许一个待交付、已发或批改中的轮次。发布给出无答案试卷，确认后补轮号。部分提交不更新，整轮结案才生成评阅。当前轮改判自动替换，历史纠错不换卷。撤销当前卷显示提示。关闭课程仍可重建页面。

写命令提交后返回 page，包含文件名、状态、字节数和更新结果。若页面写入失败，退出码 3 和 committed=true 表示业务已提交，保留旧文件。用 `prep resume` 查看 page，解决问题后只运行 `prep page rebuild`。浏览器需手动刷新。程序用课程与修订标记识别自己的文件，不接受同名人工文件。工作层的 page.pending 为待替换成品，需与课程根同卷。设置环境变量 PREP_PAGE_MAX_BYTES 可按最终文件字节数限制体积，默认 0 不限。

页面只嵌入题面 PNG、JPEG、WebP，按摘要核对资源。原答取 answer，不公开 locator 文件。共用条件下有未交齐小问时整组不发解答。待复核小问隐藏争议答案。评阅文件含答案，切换视图只供个人重看。打印输出当前完整视图，不受筛选限制。

正文支持行内代码、代码围栏、简单竖线表格、行内 `\(...\)` 和块级 `$$...$$`。仅含公式的页面内嵌 KaTeX 0.16.25（MIT，分发文件 katex.min.js 与 KaTeX-LICENSE.txt），使用浏览器原生 MathML 排版，不下载字体。建议用支持 MathML 的现代浏览器。关闭脚本时可读公式原文。浏览器不读数据库、不发送作答，也不从网络加载内容。
