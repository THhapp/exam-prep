# exam-prep

面向 **AI Agent 协作备考**的开源工作流 Skill 与命令行工具包（Python CLI ＋ 单文件 SQLite），聚焦**闭卷理解 / 计算 / 工科主干课**的考前集中备考。

## 核心理念

- **原课件为主线，不造笔记负担**：学习者独立阅读学校原课件，不另制冗长 Markdown/HTML 学习笔记；作业与校内样卷用于校准范围、题型与难度。
- **透明的课程知识管理**：按原课件章节小点与「独立可考判定 / 独立操作」建全课程知识总表，显式区分 `[师]`（教师明示）与 `[推]`（agent 推断），不漏项、不凭印象跳过。
- **默认高标准高质量，取舍权归学习者**：agent 默认按高标准全覆盖排程与验收，绝不因“时间紧/速通”擅自降标准或主动提议砍范围、切速读；范围取舍与模式切换一律由学习者主动发起。
- **三层隔离与确定性状态机**：课程目录严格区分人读层、只读原始底座 `raw/` 与按需 Agent 工作层（默认 `_agent/prep/`，存放 `prep.db` 与解析粗稿）；一题多点在当轮讲评时直接对点写入 `evidence_log`，由程序按严格时序规则自动派生掌握度，消除手工同步重复维护，并通过渐进式披露控制 agent 上下文体量。
- **学习者交付自包含、零检索负担**：面向学习者的对话、计划与考前速读材料独立完整、不甩外链。

## 仓库结构

```text
exam-prep/
├── README.md
├── pyproject.toml                   # Python 包配置（零第三方依赖）
├── src/exam_prep/                   # `prep` CLI 源码（db.py / derive.py / cli.py）
├── scripts/                         # 可选辅助脚本（如 MinerU v4 API 转 Markdown）
│   └── mineru_convert.py
├── tests/                           # 状态机、门禁与辅助脚本单元测试
├── docs/                            # 工程设计、工具选型与路线图
│   ├── cli-and-db-design.md
│   ├── tooling-and-mineru.md
│   └── roadmap.md
└── skills/
    └── exam-prep/                   # 标准开源 Agent Skill 包
        ├── SKILL.md
        └── references/
            ├── raw-and-topics.md
            ├── question-authoring.md
            └── post-exam-review.md
```

## 安装与测试

要求 Python `>=3.11`（纯标准库，零运行时依赖）：

```bash
# 使用 uv 全局安装可编辑 CLI（推荐）
uv tool install --editable .

# 或使用 pip 本地安装
pip install -e .

# 运行单元测试
PYTHONPATH=src python -m unittest discover -s tests -v
```

## Skill 挂载方式（兼容主流 Agent 工具）

`skills/exam-prep/` 遵循开放 Agent Skills 规范，可按所用工具复制或软链至对应目录：

- **Antigravity**：全局 `~/.gemini/config/skills/exam-prep` 或项目内 `.agents/skills/exam-prep`
- **Codex**：全局 `~/.agents/skills/exam-prep` 或项目内 `.agents/skills/exam-prep`
- **Claude Code**：全局 `~/.claude/skills/exam-prep` 或项目内 `.claude/skills/exam-prep`

## 当前状态

`prep` CLI 原型（SQLite 五表、严格时序派生引擎与 3 条门禁）、可选辅助脚本 `scripts/mineru_convert.py`（MinerU 云端 API v4 转换与页码锚点）及 `skills/exam-prep/` 已完成实现并纳入单元测试；详见 `docs/roadmap.md`。
