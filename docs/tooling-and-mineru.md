# 辅助工具链与脚本说明

本文档记录核心 `prep` CLI（见 `docs/cli-and-db-design.md`）之外的外部辅助工具选型与实操约定。

> **安全与工程原则**：优先复用成熟开源/免费工具；所有 API Key 一律通过环境变量或本地未入库配置传入，**严禁写入任何文档或代码仓库**；涉及编写工具脚本时，由主 agent 对接把关、`codex-cli`（`gpt 6.2 sol`，思考程度 `high`）动手实现，并显式约束禁止过度防御性编程。

---

## 一、辅助工具链选型

### 1. PDF 课件 / 扫描题库提取（主力解决「非纯文本信息提取失真」）
- **主力工具**：**MinerU 官方云端 API v4**（独立脚本 `scripts/mineru_convert.py`，纯 Python 标准库、零第三方依赖），将本地 PDF 课件与扫描题库转为带 `<!-- page: N -->` 页码锚点、LaTeX 公式、HTML 表格与代码/列表块的 Markdown。
  - **认证方式**：仅从环境变量 `MINERU_API_KEY` 读取（严禁通过命令行参数传入或写入仓库）。
  - **常用用法**：
    ```bash
    # PowerShell（输出至课程 Agent 工作层，严禁写回只读 raw/）
    $env:MINERU_API_KEY = "<your-mineru-api-key>"
    python scripts/mineru_convert.py path/to/raw/slides.pdf --out-dir path/to/_agent/prep/parsed

    # 扫描版开启 OCR，并按需导出切图与原始结果压缩包（日常同步库默认不加 --save-images 以控制体积）
    python scripts/mineru_convert.py scan.pdf --out-dir path/to/_agent/prep/parsed --ocr --save-images --keep-zip
    ```
  - **常用参数**：`--out-dir DIR`（必填）、`--model {vlm,pipeline}`（默认 `vlm`）、`--ocr`、`--save-images`（导出至 `<stem>_images/` 并重写链接）、`--keep-zip`、`--poll-interval`（默认 `5` 秒）、`--timeout`（默认 `600` 秒）。
  - **网络排查提示**：若步骤 1～3（申请上传 URL、上传、轮询）正常，但在下载结果包阶段报 `SSL: UNEXPECTED_EOF_WHILE_READING`，通常是本机代理 / TUN 将 MinerU 结果 CDN（`cdn-mineru.openxlab.org.cn`）分流到了海外节点，在代理规则中为 `openxlab.org.cn` 与 `mineru.net` 添加 `DIRECT` 直连规则即可。
- **本地兜底**：
  - **`PyMuPDF`（`pymupdf`）**：不做复杂公式硬抽，仅用于按指定页码快速渲染 PNG 至系统临时目录（`%TEMP%/exam-prep/<course>/`），供高敏处视觉复核原件；
  - **`MarkItDown`（可选）**：遇 `.docx` / `.pptx` 原件（如历年 Word 试卷）时一键转 Markdown。
- **残余失真兜底**：手写体或复杂定制图示仍可能有误差，高敏处（结构图景、关键公式/符号、考纲裁决、出题题干）坚持「粗稿广覆盖、原件定终审」。

### 2. 前置「粗加工」衔接（零本地 ASR 开发）
- 不搭建本地语音转文字（ASR）工具链；学习者可直接提供由外部工具提取、可能含识别误差的划重点转写文本，由主 agent 对照原课件与总复习校偏后归入「范围口令（粗加工稿）」。
- 零代码顺手约定：
  - 所有自动生成的粗稿统一落在单元 Agent 工作层（如 `_agent/prep/parsed/` 或同层 `_agent/*/`），保持与原件同名便于 `manifest.paired_doc_ids` 配对，**严禁写回只读 `raw/`**；
  - 使用廉价模型粗加工手写笔记/扫描照片时，顺手附一句提示词：**“保留原页码；看不清的字迹、图表或公式严禁脑补，直接标 `[存疑]`”**。

### 3. 发题前确定性验算（零额外框架）
- 涉及数值计算、公式推导、集合/图/算法演练、SQL 或代码的新编题，发题前直接用本地 **Python（标准库 `sqlite3` ＋ 按需 `SymPy` / `NetworkX`）** 在纯内存中（`python -c` / `:memory:`）跑通正解并校验常见错解差异，不在课程或仓库目录落盘临时文件。

### 4. 面向学习者的全课程完整表后台导出（暂不优先）
- 保留为 `prep export --view learner` 接口，由后台脚本直接从 SQLite 提取渲染，绕开 agent 二次手写漂移，当前暂不优先实现。

---

## 二、资料接入实操备忘

- **分级扫描**：冷启动区分「必查层」（原课件、总复习、划重点转写、当期作业、近期校内样卷、历轮讲评）与「按需层」（多年旧卷、原版教材、历史答卷原图），未展开项在核对深度中显式标注。
- **跨章笔记与有效篇幅**：课堂笔记按日期建档常跨章混记，按内容反向映射而非按文件名归章；评估课件篇幅时剔除封面、目录、过渡与重复回顾页。
