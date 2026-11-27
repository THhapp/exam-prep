# Roadmap 与迭代追踪

## 已完成里程碑

- [x] **方法论收敛（v0.3）**：定型闭卷理解/计算/工科主干课的 6 阶段集中备考流程、前置独立读课件边界、高标准默认与学习者决策权红线、尾程四维工作流复盘。
- [x] **`raw/` 异构材料与粗加工规范**：定型 6 类信息角色、外部参考不扩权铁律、「粗稿广覆盖、原件定终审」双层规则与半路增量接入。
- [x] **Flash 基准重构与红队对抗审查**：以 DeepSeek v4.1 Flash 为稳健性基准收口 SQLite 五表 Schema、严格时序派生引擎、单题级作答态（区分交白卷与未触达）与 3 条门禁。
- [x] **出题与验算规程定型**：融合外部 STEM 出题 Skill、Haladyna 命题规范与 2025～2026 实证研究，形成三步出题工序、4 项发题前硬门禁及纯内存/`%TEMP%` 临时核算隔离规范。
- [x] **仓库与标准 Agent Skill 骨架落盘**：建立 `skills/exam-prep/`（`SKILL.md` ＋ 3 份按需 `references/`）及工程设计文档 `docs/`。

- [x] **实现 `prep` CLI 原型（`src/exam_prep/` ＋ `tests/`）**：已通过 `codex-cli`（`gpt-6.2-sol` / `high`）实现 `db.py`、`derive.py`、`cli.py` 与 `tests/test_derive.py`，完成人工审码纠偏与 15 项单元测试及可编辑安装验证。

- [x] **实现可选辅助脚本 `scripts/mineru_convert.py`**：已通过 `codex-cli`（`gpt-6.2-sol` / `high`）基于 MinerU 官方云端 API v4 实现批量本地文档转换与页码锚点渲染，补齐 `list`/`code` 块解析与单元测试，并完成真实 API 申请上传、OSS 裸 `PUT` 与任务轮询实测（待本机代理放行 `openxlab.org.cn` 直连后复验结果 ZIP 下载）。

## 下一步计划

- [ ] **挂载并实测 `skills/exam-prep`**：将 Skill 联接至本机 Agent 全局目录，结合单章历史真实样本做自然语言端到端实测。
- [ ] **后续低优先项**：
  - 按需实现 `prep export --view learner`（后台自动提取全课程完整表）；
  - 结合后续实战课程考后四维复盘，进一步细化学习者交付零检索负担排版细节。
