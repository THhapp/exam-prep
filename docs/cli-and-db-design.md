# CLI 与数据库设计

本文档定义面向 **agent 小粒度读写**的单文件 SQLite 数据库结构、严格时序状态派生引擎、Python CLI 接口与工程实现边界。

> **工程定位与实现约束**
> - **面向 agent 小粒度读写**：底层数据全部经 `prep` CLI 读写，禁止 agent 手改库文件；学习者日常主交互窗口留在对话窗口，温习/速读 `.md` 独立存放在学习者笔记目录。
> - **清晰易用，不按商业标准过度工程化**：基于 Python 标准库 `sqlite3` ＋ `argparse`，无 ORM、无重型迁移框架；报错直白退出（`exit 1`）并打印合法枚举，便于 agent 一步自纠。
> - **能力基准**：所有写入参数压缩至 **DeepSeek v4.1 Flash** 级模型可稳定执行的物理形态级枚举，复杂状态推导 100% 下沉到代码里。
> - **原型开发分工与反过度防御红线**：由**主 agent 负责对接需求与代码审查把关、`codex-cli`（模型 `gpt 6.2 sol`，思考程度 `high`）负责实际动手编码**（启动前务必核实模型与思考程度）。下发任务与审码时严控 Codex 常见的过度防御性编程——拒绝冗余兜底分支、静默吞异常、过度抽象封装与猜测性兼容代码，坚持清晰直白、fail-fast。

---

## 一、模块结构（`src/exam_prep/`）

```text
pyproject.toml              # 本地可编辑安装，注册 `prep` CLI 命令
src/exam_prep/
├── __init__.py
├── db.py                   # SQLite 五表建表与直接读写（标准库 sqlite3）
├── derive.py               # 无副作用纯函数：严格时序状态派生引擎
└── cli.py                  # argparse 命令路由、3 条门禁与可选 --output
tests/
└── test_derive.py          # 覆盖全部状态机反例与关闭门禁的单元测试
```

---

## 二、单文件 SQLite 五表结构（每门课一个 `_agent/prep/prep.db`）

### 1. `manifest`（课程异构材料清单）

| 字段 | 类型 | 说明 |
| --- | --- | --- |
| `doc_id` | TEXT PK | 简短唯一标识（如 `ch6-1`、`hw-2026`、`exam-2022`） |
| `path` | TEXT NOT NULL | 相对课程根目录 `<course_dir>` 的路径（如 `raw/课件/ch6.pdf`、`_agent/prep/parsed/ch6.md`），整包归档不失效 |
| `format` | TEXT NOT NULL | `pdf` / `md` / `docx` / `img` / `audio` / `other` |
| `layer` | TEXT NOT NULL | `原件` / `粗加工稿` |
| `role` | TEXT NOT NULL | 6 类之一：`课程主线` / `范围口令` / `校内真题样卷` / `作业与题源` / `学习者一手材料` / `额外外部参考` |
| `tier` | TEXT NOT NULL | `必查` / `按需` |
| `coverage` | TEXT | 覆盖章节与年份/来源说明（如 `ch6: 6.1-6.2`、`2022 习题课样卷`） |
| `paired_doc_ids` | TEXT | JSON 数组，记录配对关系（粗稿配原件、作业清单配题库汇编） |
| `extraction_risk` | TEXT | 非空表示存在「非纯文本信息提取失真」风险，记录高敏页码与已视觉复核页码 |
| `state` | TEXT NOT NULL | `未处理` / `已建索引` / `已入总表` / `仅按需` |

### 2. `topics`（课程知识总表，客观且相对静态）

| 字段 | 类型 | 说明 |
| --- | --- | --- |
| `topic_id` | TEXT PK | 编号（如 `6.2.8`） |
| `chapter` | TEXT NOT NULL | 章节标识（如 `ch6`） |
| `title` | TEXT NOT NULL | 课件小点或独立可考判定/操作名称 |
| `slide_ref` | TEXT | 原课件 `doc_id`、有效起止页码与有效正文页数 |
| `exam_priority` | TEXT NOT NULL | 单一 5 档：`核心重点` / `一般必考` / `可能考` / `了解` / `明确不考` |
| `scope_unverified` | INTEGER DEFAULT 0 | `0/1`，是否考查范围待核实 |
| `target_level` | TEXT NOT NULL | 2 档物理验收形态：`辨认` / `手写输出`（`了解`/`明确不考` 自动不入待攻克队列） |
| `acceptance_note` | TEXT | 一句直白的验收要点 |
| `evidence_sources` | TEXT | JSON 字符串数组，扁平记录 `[师]`/`[推]` 多源依据与出处 |
| `conflict_note` | TEXT | 多源口径冲突时的裁决说明 |
| `course_conventions` | TEXT | 本校特有定义、方言、符号约定与易混边界 |
| `refs` | TEXT | 映射的作业题号与样卷题号 |

### 3. `rounds`（练习轮次与单题级作答态）

| 字段 | 类型 | 说明 |
| --- | --- | --- |
| `round_id` | TEXT NOT NULL | 轮次号（如 `R07`） |
| `question_id` | TEXT NOT NULL | 单题号（如 `Q07a`），联合主键 `(round_id, question_id)` |
| `q_state` | TEXT NOT NULL | 单题状态：`待作答` / `已作答` / `交白卷` / `未触达` / `已改阅读` |
| `round_closed` | INTEGER DEFAULT 0 | `0/1`，本轮是否已讲评结案 |
| `source_ref` | TEXT | 对话定位或外部原文/答卷路径 |
| `updated_at` | TEXT NOT NULL | ISO 时间戳 |

### 4. `evidence_log`（轻量证据流水，只追加不覆写）

| 字段 | 类型 | 说明 |
| --- | --- | --- |
| `log_id` | INTEGER PK AUTOINCREMENT | 自动递增主键 |
| `round_id` | TEXT NOT NULL | 轮次号（如 `R07`），与 `question_id` 逻辑关联 `rounds` |
| `question_id` | TEXT NOT NULL | 单题号（如 `Q07a`） |
| `topic_id` | TEXT NOT NULL FK | 外键关联 `topics(topic_id)` |
| `role` | TEXT NOT NULL | `主` / `辅`（综合大题构成独立得分步骤可标多 `主`） |
| `q_form` | TEXT NOT NULL | 物理形态：`辨认` / `手写` |
| `result` | TEXT NOT NULL | 5 选 1：`独立全对` / `受提示完成` / `猜对或有疑` / `错或部分错` / `未触达`（审题后交白卷记 `错或部分错`） |
| `note` | TEXT | 一句话客观记录题设情境要点与具体失误/卡点 |
| `is_typo` | INTEGER DEFAULT 0 | `0/1`，经 `mark-typo` 标记后降权不计入掌握降级，但保留原始错因统计 |
| `typo_reason` | TEXT | 笔误或原题歧义说明 |
| `created_at` | TEXT NOT NULL | ISO 时间戳 |

### 5. `status`（个人当前态与诊断线索，拆为 3 张极小表）

不存手工覆盖率，不设 `overrides`（一切纠错统一走 `evidence_log` 的 `mark-typo`）：

- **`course_meta`（键值或单行）**：`target_standard`（默认 `高标准全覆盖` 及学习者具体目标）、`exam_date`、`remaining_budget`、`current_stage`、`learner_scope_directives`（学习者本人明确提出的范围放弃或切速读指令；为空即锁死默认高标准）、`profile_notes`（1～5 条活跃复习画像，JSON 数组）、`next_action`。
- **`chapter_notes`（保留旧章不覆盖）**：`chapter` PK、`note`（仅存不可派生的人工标记，如确认跳过/已读备注）、`updated_at`。
- **`diagnostic_clues`（初始诊断线索，严禁混入 `evidence_log`）**：`clue_id` PK、`source`（`一手薄弱清单` / `摸底大题思路自评` / `粗加工手写笔记`）、`topic_id`（可空）、`chapter`、`detail`、`resolved`（`0/1`，一旦对应 `topic_id` 在 `evidence_log` 出现 `role='主'` 或有效 `错或部分错` 记录，自动置 `1` 消项）。

---

## 三、严格时序派生状态引擎（`derive.py` 纯函数规格）

按 `log_id` 升序重放某 `topic_id` 全部 `is_typo = 0` 且 `result != '未触达'` 的记录，维护内部变量：`state`（初值 `未验证`）、`streak`（连续有效主点独立全对的 `round_id` 集合，初值空）、`aux_fail_flag`（是否仅因 `辅` 点错降级）、`prev_state`（降级前状态）与 `aux_ok_streak`（降级后连续独立 `辅` 点全对次数）：

1. **跳过不入主练项**：若 `exam_priority IN ('了解', '明确不考')`，直接返回内部态 `不纳入主练`（不计入对外「待攻克」）。
2. **遇 `错或部分错`（不论 `主`/`辅`）**：
   - 立刻降级为 `有具体缺口`，清空 `streak` 与 `aux_ok_streak`；
   - 若降级前处于 `能独立完成` 或 `通过变式` 且本次 `role = '辅'`，置 `aux_fail_flag = true` 并记录 `prev_state`；否则 `aux_fail_flag = false`。
3. **遇 `受提示完成` 或 `猜对或有疑`**：
   - 不清空已有高状态、不覆盖 `有具体缺口`；若当前为 `未验证`，推进至 `仅辨认或猜对`。
4. **遇 `独立全对`**：
   - 若 `role = '辅'`：不触发正常升级；但若 `aux_fail_flag = true` 且 `q_form` 满足 `target_level`，`aux_ok_streak += 1`，达到 2 次后恢复至 `prev_state` 并清标志。
   - 若 `role = '主'`：
     - 若 `target_level = '手写输出'` 而 `q_form = '辨认'`：不覆盖 `有具体缺口`；若当前为 `未验证`，推进至 `仅辨认或猜对`。
     - 若 `q_form` 满足 `target_level`（`手写` 满足所有形态，`辨认` 满足 `辨认`）：
       - 清除 `aux_fail_flag`，将本次 `round_id` 记入 `streak`；
       - `len(streak) == 1` → `能独立完成`；
       - `len(streak) >= 2`（不同轮次）→ `通过变式`。
5. **折叠为面向学习者的两档摘要**：
   - **`已达标`**：`target_level = '手写输出'` 且 `state IN ('能独立完成', '通过变式')`；或 `target_level = '辨认'` 且 `state = '通过变式'`（至少 2 轮不同易混点无猜测全对）。后续一旦再出错立刻降回 `待攻克`。
   - **`待攻克`**：其余所有 `核心重点 / 一般必考 / 可能考` 条目。

---

## 四、CLI 命令接口与 3 条门禁（`cli.py`）

统一入口：`prep --db <course_dir>/_agent/prep/prep.db <subcommand>`（默认落于课程 Agent 工作层，若宿主仓库另有约定则从之）。可能输出较多行的查询命令（如 `inspect`）支持可选 `--output <path>` 写文件（临时文件须指向系统临时目录），不做静默截断。

| 命令分组 | 典型用法 | 职责 |
| --- | --- | --- |
| **1. 初始化与材料** | `init` / `manifest add\|list\|update` | 建表；登记或查询只读 `raw/` 原件、`_agent/` 粗加工稿与配对关系及 `extraction_risk` |
| **2. 知识总表** | `topic upsert` / `topic import` | 写入或批量导入知识点，强校验枚举 |
| **3. 渐进式读取** | `overview` | **第 1 层**：输出目标与时间（顶部固定打印高标准红线）、未消项线索、活跃复习画像、各章「已达标 / 待攻克」统计与近期笔误频次 |
| | `inspect --ch <ch> [--only todo\|core] [--output <path>]` | **第 2 层**：返回完整防幻觉上下文（本校口径、验收要点、多源依据、内部精细状态、最近 Log 与高失真提醒） |
| **4. 轮次与证据** | `round open\|set-q\|close` | 登记单题作答态并执行结案门禁 |
| | `log add` / `log mark-typo` | 写入 6 参数证据 Log，自动消项 `diagnostic_clues` 并打印派生状态 diff |
| **5. 状态与线索** | `status set` / `clue add` / `profile set` | 维护目标/时间、学习者显式范围指令、章节备注、诊断线索与复习画像 |
| **6. 后台导出（暂不优先）** | `export --view learner` | 留接口，后续按需实现从 SQLite 提取学习者完整表 |

### 3 条高收益门禁
1. **轮次关闭门禁（`round close`）**：检查该轮所有 `q_state IN ('已作答', '交白卷')` 的单题是否均已在 `evidence_log` 落盘至少 1 条记录，缺则打印缺失题号并 `exit 1`。
2. **笔误降权不抹痕（`log mark-typo`）**：仅置 `is_typo = 1` 并记 `typo_reason`，保留原错因供 `overview` 提示高频粗心。
3. **高失真风险提醒（`inspect` / `manifest`）**：若关联材料存在未视觉复核的 `extraction_risk`，在输出中附带一行醒目提醒。

---

## 五、必测反例清单（`tests/test_derive.py`）

1. **时序重置**：`R1 独立全对 → R2 错 → R3 独立全对` 只能停在 `能独立完成`，严禁跳过直接变 `通过变式`。
2. **动态降级**：已达标项在后续任意有效实测出错，立刻从 `已达标` 降回 `待攻克（有具体缺口）`。
3. **交白卷 vs 未触达**：`未触达` 不改变状态；交白卷记 `错或部分错` 立刻降级为 `有具体缺口`。
4. **受提示 / 猜对不越权**：`受提示完成`、`猜对或有疑` 与 `辨认` 正确均不可覆盖已有 `手写输出` 缺口，亦不可升为 `已达标`。
5. **辅点非对称与恢复**：已达标项因 `辅` 点错降级后，连续 2 次独立 `辅` 点全对可恢复原态；未验证项仅靠 `辅` 点全对保持 `未验证`。
6. **辨认类双轮门槛**：`target_level='辨认'` 仅 1 轮 `独立全对` 对外仍为 `待攻克`，第 2 轮不同 `round_id` `独立全对` 后才转 `已达标`。
7. **诊断线索自动消项**：`diagnostic_clues` 遇到 `role='辅'` 且 `独立全对` 时**不消项**；遇到 `role='主'` 或有效 `错或部分错` 时自动消项。
8. **轮次关闭门禁**：存在 `已作答` 或 `交白卷` 单题未落盘 Log 时 `round close` 报错退出；`未触达` 与 `已改阅读` 单题允许无 Log 正常结案。
