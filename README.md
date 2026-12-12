# exam-prep

面向闭卷理解、计算和工科主干课的考前练习工具。学习者自主学习，exam-prep 帮助你看清**考什么、练过什么、掌握到什么程度、接下来练什么**。

备考 Agent 从课件、作业和试卷中提取可独立考查的动作，明确通过标准，出题、验算并评阅作答。标准库 CLI `prep` 用每课一个 SQLite 文件保存原题、作答和判读，自动检查漏评、统计进度并列出复测项。考情不完整时，进度只针对已确认的训练范围。

例如，能根据窗口边界算出还能发送多少字节，只能证明这一项通过。能否根据速率和往返时延反推窗口大小，需要另行验证。读过相关课件也不会让这项自动达标。

评阅给出标答、必要解法、失分原因和下一步练习建议，不主动展开系统讲授。你决定学习方式和复习深度，也可以按需指定范围，让 Agent 整理真题、错题或其他考前材料。

Python 3.11+ · MIT · 无运行时第三方依赖。第二代采用新库格式。旧库保留原样，不能直接升级。无须提供考试日期、分值或历年卷。

## 每轮只看一份练习页

发卷后双击课程根目录的 **练习.html**。纸笔作答，在原对话交卷。整轮评阅结束后刷新同一标签页，逐问对照原答和标答，筛选有误或待复核的小问。下一轮发布时程序替换同一个文件。历史记录留在数据库，已有 Markdown 导出照常使用。

页面可离线查看和打印，无需启动服务。评阅页切回试卷只是隐藏答案，不能作为保密试卷分发。请勿手工修改程序生成的文件。若更新失败，先看 `prep resume`，修复提示的问题后执行 `prep page rebuild`，不要重复交卷。

## 安装与试用

在仓库根执行 `python -m pip install -e .` 或 `uv tool install --editable .`。将 [skills/exam-prep](skills/exam-prep/SKILL.md) 所在目录完整复制到宿主的 Skill 搜索目录。文档、图片和手写答卷交给宿主读取，本项目不上传资料。

在新的课程目录执行下面的命令。JSON 示例使用支持单引号的 shell，Windows 管道请使用 UTF-8。

```sh
prep init
echo '{"items":[{"role":"课堂","reference":"课堂笔记"}]}' | prep material import --input -
echo '{"chapter":"运输层","source":{"material":"m1","locator":"窗口例题"},"topics":[{"title":"滑动窗口","actions":[{"key":"size","target":"应用","requirement":"给定速率和时延，计算所需窗口"}]}]}' | prep catalog import --input -
prep export --view topics
prep gaps
prep resume
```

从 `prep round prepare --help` 查看第一轮模板，或按 [完整示例](docs/field-evaluation.md#interface) 从新库登记一份材料后依次发题、评阅。每次接手先查 `resume`。练过一个动作不会覆盖同主题的其他动作。

- 课程根留给人读成稿，`raw/` 只读，工作区为 `_agent/prep/`。数据库和附件均为本地明文，保留时一起备份。
- [CLI 与数据约定](docs/cli-and-db-design.md) · [设计与实战评估](docs/field-evaluation.md) · [维护范围](docs/roadmap.md)
- 在仓库根运行测试。PowerShell 使用 `$env:PYTHONPATH='src'; python -m unittest discover -s tests -v`，POSIX 使用 `PYTHONPATH=src python -m unittest discover -s tests -v`。测试只使用合成数据。
