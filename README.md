# exam-prep

面向闭卷理解、计算和工科主干课的集中备考工具。宿主 Agent 读材料、判断题意、组织练习和讲评。标准库 CLI `prep` 用每课一个 SQLite 文件保存原题、作答与判读，自动计算进度、漏评和复测清单。

Python 3.11+ · MIT · 无运行时第三方依赖。第二代采用新库格式。旧库保留原样，不能直接升级。无须提供考试日期、分值或历年卷。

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
