# 安装做题王 · exam-prep

需要 Python 3.11 或更高版本，以及能加载本地 Skill、读取文件、执行命令的 Agent。普通网页聊天窗口无法单独完成本地练习记录和页面生成。

从 [GitHub Releases](https://github.com/THhapp/exam-prep/releases/latest) 下载 **exam-prep.zip** 并解压。GitHub 自动提供的 Source code 是源码包，安装方式见[开发说明](https://github.com/THhapp/exam-prep/blob/main/docs/cli.md#install)。

想先看效果，可以直接用浏览器打开解压后的 `demo.html`，在试卷和评阅之间切换。示例使用虚构数据，无需安装或联网。

## 让 Agent 帮你安装

在解压目录打开 Agent，可以直接发送下面这段话。

> 请为当前宿主安装这份 exam-prep。先检查本地 Skill 目录、Python 版本和已有的 prep 命令。使用包内的 wheel 安装配套工具，完整复制 exam-prep 文件夹，保留 references。如果已有其他版本，先告诉我差异，不要直接覆盖。请在临时目录验证 prep --help 和 Skill 是否可用，不要初始化真实课程。

## 自己安装

1. **安装配套工具。** 在解压目录打开终端。先用 `prep --help` 检查是否已有同名工具。若尚未安装并且有 uv，运行以下命令。

   ```sh
   uv tool install ./exam_prep-0.2.0-py3-none-any.whl
   ```

   没有 uv 时，也可以在宿主实际使用的 Python 环境中运行 `python -m pip install ./exam_prep-0.2.0-py3-none-any.whl`。两种方式任选一种。若 uv 提示命令目录未加入 PATH，按提示处理后重启宿主。

2. **安装 Skill。** 将解压后的 `exam-prep/` 文件夹完整复制到宿主的 Skill 搜索目录，确保复制后能看到 `exam-prep/SKILL.md` 和 `exam-prep/references/`。保留这层文件夹，避免多套一层目录。

3. **验证。** 新开一次对话，确认 Agent 能找到 `exam-prep`，并能在课程目录运行 `prep --help`。若终端中可用而 Agent 找不到命令，检查宿主是否使用同一个环境。

## 开始第一轮

每门课程建一个目录，把课件、作业等放在其中的 `raw/`。在课程目录里告诉 Agent：

> 请用 exam-prep 盘点现有材料，区分本次考试已明确的要求和仍不确定的部分。先和我核对范围，再安排第一轮练习。

练习时在对话中交卷。`练习.html` 用于阅读当前试卷和评阅。升级前备份课程的 `_agent/prep/`，同步更新 Skill 和配套工具。第一代课程库请原样保留，另建新库。
