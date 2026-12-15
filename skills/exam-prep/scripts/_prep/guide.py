"""exam-prep v0.4 模块化引擎·内置主流程样例与白名单 guide（仅依赖标准库）。"""
import json

GUIDE_USAGE_NOTE = (
    "每次只取 examples 中对应子项的值，勿整包传入。新库主流程可按以下顺序演练："
    "point_import → course_set → clue_add → clue_resolve → point_update → round_draft → round_update → "
    "round publish <轮次ID> → round_grade → round_grade_regrade（ID 以回执为准）。"
    "point_split 为独立操作示例，可在演练末尾对 p2 使用（拆分后原考点变为已拆分，不可再用于新草稿）。"
)
GUIDE_POINTS = [
    {"chapter": "第1章 力学基础", "code": "1.1", "name": "受力分析与牛顿第二定律",
     "criteria": "给定质点受力条件，能正确隔离受力并列出牛顿第二定律方程求解加速度",
     "scope": "考内", "weight": 3, "source": "通用教材 1.1"},
    {"chapter": "第1章 力学基础", "code": "1.2", "name": "匀变速直线运动位移与时间公式",
     "criteria": "给定初速度、加速度与位移条件，能独立选用运动学公式求出运动时间",
     "scope": "考内", "weight": 2, "source": "通用教材 1.2"},
]
GUIDE_DRAFT = {
    "title": "斜面受力与匀变速运动",
    "questions": [{
        "key": "q1", "title": "斜面上的滑块运动",
        "stem": r"质量 $m = 2\text{ kg}$ 的滑块从倾角 $\theta = 30^\circ$ 的光滑斜面顶端由静止下滑，斜面长 $L = 4\text{ m}$，取 $g = 10\text{ m/s}^2$。",
        "parts": [
            {"key": "q1.1", "prompt": "列出滑块沿斜面与垂直斜面两个方向的受力方程，求滑块沿斜面下滑的加速度大小与方向。",
             "points": [{"point_id": 1, "is_main": True, "is_objective": False}],
             "answer": (r"1. 取沿斜面向下为正，垂直斜面方向受力平衡：$N - mg\cos\theta = 0$。" + "\n"
                        + r"2. 沿斜面方向由牛顿第二定律 $mg\sin\theta = ma$，解得 $a = g\sin\theta = 5\text{ m/s}^2$，方向沿斜面向下。"),
             "rubric": "沿斜面与垂直斜面两个方向的受力方程均完整正确，加速度大小与方向均准确。"},
            {"key": "q1.2", "prompt": "说明滑块下滑过程加速度是否恒定，并列式求滑块滑到底端所用的时间（结果保留两位小数）。",
             "points": [{"point_id": 2, "is_main": True, "is_objective": False},
                        {"point_id": 1, "is_main": False, "is_objective": False}],
             "answer": (r"1. 滑块下滑过程中重力沿斜面分量 $mg\sin\theta$ 恒定、支持力与垂直斜面分量平衡，合力恒定，故加速度 $a = 5\text{ m/s}^2$ 恒定。" + "\n"
                        + r"2. 由 $L = \frac{1}{2}at^2$ 得 $t = \sqrt{2L/a} = \sqrt{8/5} \approx 1.26\text{ s}$。"),
             "rubric": r"依据合力恒定说明加速度恒定，正确选用 $L = \frac{1}{2}at^2$ 并列式求解，得 $t = 1.26\text{ s}$。"},
            {"key": "q1.3", "prompt": "列式求滑块到达底端时的速度大小（结果保留两位小数）。",
             "points": [{"point_id": 2, "is_main": False, "is_objective": False}],
             "answer": (r"1. 由 $v = at$ 代入未舍入时间 $t = \sqrt{8/5}\text{ s}$，得 $v = 5\sqrt{8/5} \approx 6.32\text{ m/s}$。" + "\n"
                        + r"2. 也可由 $v^2 = 2aL$ 直接得 $v = \sqrt{2aL} = 5\sqrt{8/5} \approx 6.32\text{ m/s}$。"),
             "rubric": r"直接由位移公式求速或代入未舍入时间均可，结果保留两位小数（$v = 6.32\text{ m/s}$）。"},
        ],
    }],
}
GUIDE_GRADE = {
    "parts": [
        {"part": "q1.1", "answer_text": "1. 垂直斜面 N - mg cosθ = 0。\n2. 沿斜面 mg sinθ = ma，故 a = 5 m/s²，方向沿斜面向下。",
         "result": "全对", "causes": [],
         "analysis_md": "两个方向的受力方程均完整正确，加速度大小和方向与受力分析一致。"},
        {"part": "q1.2", "answer_text": "1. 合力恒定故 a = 5 m/s² 恒定。\n2. 由 L = 1/2 a t² 得 t = √(8/5) ≈ 1.26 s。",
         "results": [{"point_id": 1, "result": "全对", "causes": []},
                     {"point_id": 2, "result": "全对", "causes": []}],
         "analysis_md": "受力分析与牛顿第二定律应用正确，能判断加速度恒定并正确选用位移公式求出时间，结果按题意保留两位小数。"},
        {"part": "q1.3", "answer_text": "由 v = at，代入 t = 1.26 s 得 v = 5 × 1.26 = 6.30 m/s。",
         "result": "粗心", "causes": ["计算"],
         "analysis_md": "列式 v = at 正确，但求解时代入了提前舍入的 t = 1.26 s 得到 6.30 m/s；代入未舍入时间 t = √(8/5) s 可得 6.32 m/s，结果保留两位小数为 6.32 m/s。\n\n多步计算中间量保留精确值，仅在最终结论处按题意统一舍入。"},
    ],
}
GUIDE_REGRADE = {
    "parts": [{
        "part": "q1.3",
        "correction": {
            "rubric": r"列式 $v = at$ 或 $v^2 = 2aL$ 正确，结果保留两位小数（$v = 6.32\text{ m/s}$）；沿用上一步已按要求舍入的时间 $t = 1.26\text{ s}$ 得 $6.30\text{ m/s}$，按补充评分说明同样给分。",
            "erratum": "复核补充评分说明后确认：沿用上一步已按要求舍入的时间继续计算，不按计算错误扣分。原采分点遗漏此项，标答不变。",
        },
        "result": "全对", "causes": [],
        "analysis_md": "列式正确，沿用上一步已按要求舍入的时间得到 6.30 m/s 属于合理的中间步骤取舍，按补充评分说明改判为全对。",
    }],
}
GUIDE_COURSE_SET = {
    "name": "通用力学与运动学复习",
    "exam_date": "2026-12-30",
    "exam_notes": "闭卷笔试，覆盖受力分析、牛顿运动定律与匀变速直线运动。",
    "roadmap": [
        {"chapter": "第1章 力学基础", "title": "斜面受力与匀变速运动",
         "point_ids": [1, 2], "focus": "受力列式与运动学计算"},
    ],
    "preferences": ["每次练习 3 个小问", "先讲评错因再出下一轮"],
}
GUIDE_CLUE_ADD = [
    {"content": "斜面摩擦系数是否纳入本次考试范围待确认", "chapter": "第1章 力学基础",
     "point_id": 1, "source": "课堂板书"},
]
GUIDE_CLUE_RESOLVE = [
    {"id": 1, "resolution": "已对照考纲确认：本次仅考光滑斜面，摩擦力不计。"},
]
GUIDE_POINT_UPDATE = [
    {"id": 2, "weight": 3,
     "criteria": "给定初速度、加速度与位移条件，能说明匀加速适用条件并独立选用运动学公式求出运动时间。"},
]
GUIDE_POINT_SPLIT = [
    {"name": "匀变速直线运动基本公式", "criteria": "给定初速度、加速度与时间，能求出末速度与位移。"},
    {"name": "位移与速度关系推理", "criteria": "给定初速度、加速度与位移，能求出时间与末速度。"},
]
GUIDE_ROUND_UPDATE = {"title": "斜面受力与匀变速运动（修订版）"}

GUIDE_COMMANDS = {
    "init": ["init --name <课程名> [--exam-date YYYY-MM-DD]", "course show [--json]",
             "course set (--file <path> | --stdin)", "point import (--file <path> | --stdin)",
             "point list [--chapter <c>] [--state <未测|待复测|初步过|已过>] [--ids 1,2] [--detail] [--json]",
             "point update (--file <path> | --stdin)", "point split <id> (--file <path> | --stdin)",
             "point delete <id>", "clue add (--file <path> | --stdin)", "clue list [--all] [--json]",
             "clue resolve (--file <path> | --stdin)", "status [--chapter <c>] [--json]"],
    "practice": ["round draft (--file <path> | --stdin)", "round update <id> (--file <path> | --stdin)",
                 "round publish <id>", "round list [--json]", "round show <id> [--for-grade] [--json]",
                 "round show [<id>] --html", "round delete <id>"],
    "grade": ["round grade <id> (--file <path> | --stdin)", "round show <id> [--for-grade] [--json]",
              "round show --html", "round show <id> --html", "status [--chapter <c>] [--json]",
              "export points [--out <path>]", "export outline [--out <path>]",
              "export feedback --round <id> [--out <path>]", "export mistakes [--all] [--html | --out <path>]",
              "sync [--all-views]"],
}
GUIDE_FIELDS = {
    "init": {
        "course set": (["name", "exam_date", "exam_notes", "roadmap", "preferences"],
                       ["至少提供 1 个字段（省略的字段保留原值）"],
                       "仅更新显式字段；name 必填非空；exam_date 为 YYYY-MM-DD，传 null 或空串清除；"
                       "exam_notes 传 null 或空串清除；"
                       "roadmap 为对象数组，每项字段 chapter/title/point_ids/focus"
                       "（chapter/focus 默认空串；title 与非空有效考内 point_ids 必填，同轮 point_ids 不得重复"
                       "（支持整数或 p 前缀），整组替换，传 [] 清空；提交后非空路线漏排的考内考点以回执 warnings 提示"
                       "（最多预览 10 个 ID）；修订路线请从 course show --json 取完整原数组）；"
                       "preferences 为非空白短句字符串数组（≤8 条、单条 ≤60 字），整组替换，传 [] 清空"),
        "point import": (["chapter", "code", "name", "criteria", "scope", "weight", "scope_note", "source"],
                         ["顶层为非空数组", "chapter", "name"],
                         "scope 取 考内 / 了解 / 不考（默认 考内）；weight 为整数 1 / 2 / 3（默认 2）；"
                         "code/criteria/scope_note/source 默认空串"),
        "point update": (["id", "chapter", "code", "name", "criteria", "scope", "weight", "scope_note", "source", "status"],
                         ["顶层为非空数组", "每项含唯一 id 与至少 1 个改动字段（省略保留原值）"],
                         "仅更新显式字段；scope 取 考内 / 了解 / 不考；weight 为整数 1 / 2 / 3；"
                         "status 仅可写 有效 / 已停用（已拆分 不可再改，仅由 point split 写入）；"
                         "chapter/name 非空，code/criteria/scope_note/source 省略保留原值"),
        "point split": (["chapter", "code", "name", "criteria", "scope", "weight", "scope_note", "source"],
                        ["仅可拆 有效 考点", "顶层为至少 2 个子点的数组", "每项 name 必填"],
                        "chapter/scope/weight 省略继承源点；code/criteria/scope_note/source 等其余可选文本默认空串"),
        "clue add": (["content", "chapter", "point_id", "source"], ["顶层为非空数组", "content"],
                     "chapter/source 默认空串；point_id 可省略或 null，填写时须为已存在考点 ID"),
        "clue resolve": (["id", "resolution"], ["顶层为非空数组", "id", "非空 resolution"],
                         "拒绝重复 id 或已关闭线索"),
    },
    "practice": {
        "round draft": (["title", "questions[].key/title/stem/images",
                         "questions[].parts[].key/prompt/points/answer/rubric",
                         "questions[].parts[].points[].point_id/is_main/is_objective"],
                        ["title", "questions 为非空数组", "大题 key 各异", "小问 key 全卷唯一",
                         "questions[].parts 为非空数组", "questions[].parts[].points 为非空数组",
                         "questions[].parts[].points[].point_id"],
                        "顶层 title 必填非空；questions[].title 与 questions[].stem 默认空串；"
                        "questions[].parts[].answer 与 questions[].parts[].rubric 默认空串"
                        "（程序允许为空，发卷前须填好经核实的标答与采分依据）；"
                        "每个考点的 is_main 默认 true、is_objective 默认 false；"
                        "草稿与发布卷均须至少 1 个 is_main=true 的主测考点（考内且 criteria 非空）；"
                        "images 为本地图片路径数组（默认 []），支持 .png/.jpg/.jpeg/.webp/.gif，复制到 _agent/prep/assets/"),
        "round update": (["title", "questions"], ["至少提供 title 或 questions 之一"],
                         "仅草稿可改；title 必填非空；questions 整组替换并重新校验"),
    },
    "grade": {
        "round grade 首次": (["parts[].part", "answer_text", "answer_refs", "analysis_md", "results[]", "result",
                              "causes", "correction", "point_id", "is_main", "is_objective"],
                             ["顶层 parts 为非空数组，每问由 part 定位且全量覆盖全部小问与考点",
                              "单考点可直接写 result 等判定字段，多考点须用 results[]（二选一，互斥）",
                              "analysis_md（每问非空）",
                              "凡传 correction 时，correction.erratum 必填非空"],
                             "共享字段 answer_text / answer_refs / analysis_md / correction 写在问（part）上；"
                             "单考点可直接写判定字段，多考点用非空 results[]（每项含 point_id 与判定字段），两种写法互斥；"
                             "result 合法枚举（6 档）：全对 / 粗心 / 有错 / 非独立 / 未做 / 废题；"
                             "causes 合法枚举（6 类，不可重复）：能力类 记忆 / 原理 / 方法，执行类 审题 / 计算 / 漏写；"
                             "粗心 只用执行类且 ≥1 项；常规 有错 至少 1 项能力类（可叠加执行类）；"
                             "整问无作答且无附件时，全问各点仅可判 未做 / 废题 或白卷 有错（causes: []）；其余四类传 []；"
                             "correction 可省略，凡传 correction 必给非空 erratum，可同时给非空 answer、rubric 或两者；"
                             "answer_text 默认空串，answer_refs 为字符串或数组；is_main 省略继承卷面（默认 true），"
                             "显式仅允许主降辅 true→false；is_objective 只读继承卷面（默认 false）；"
                             "导出/同步：export points 导全量考点详情，export outline 导纲要，"
                             "export feedback --round <id> 仅导已批卷；文本默认输出到终端，"
                             "--out 相对当前工作目录解析且禁止写入受保护路径；"
                             "export mistakes [--all] --html 固定覆写 _agent/prep/views/mistakes.html 且与 --out 互斥"),
        "round grade 改判": (["parts[].part", "answer_text", "answer_refs", "analysis_md", "results[]", "result",
                              "causes", "correction", "point_id", "is_main", "is_objective"],
                             ["顶层 parts 为非空数组，每问由 part 定位（仅既有键，禁补插）",
                              "改 result 时显式提供新 causes",
                              "凡传 correction 时，correction.erratum 必填非空"],
                             "共享字段 answer_text / answer_refs / analysis_md / correction 写在问（part）上；"
                             "单考点可直接写判定字段，多考点用非空 results[]（每项含 point_id 与判定字段），两种写法互斥；"
                             "result 合法枚举（6 档）：全对 / 粗心 / 有错 / 非独立 / 未做 / 废题；"
                             "causes 合法枚举（6 类，不可重复）：能力类 记忆 / 原理 / 方法，执行类 审题 / 计算 / 漏写；"
                             "粗心 只用执行类且 ≥1 项；常规 有错 至少 1 项能力类（可叠加执行类）；"
                             "整问无作答且无附件时全问各点仅可判 未做 / 废题 或白卷 有错（causes: []）；其余四类传 []；"
                             "仅更新显式字段；is_main 仅允许单向主降辅 true→false，禁止辅升主；"
                             "is_objective 只读继承冻结卷面；"
                             "correction 可省略，凡传 correction 必给非空 erratum，可同时给非空 answer、rubric 或两者；"
                             "导出/同步：export points 导全量考点详情，export outline 导纲要，"
                             "export feedback --round <id> 仅导已批卷；文本默认输出到终端，"
                             "--out 相对当前工作目录解析且禁止写入受保护路径；"
                             "export mistakes [--all] --html 固定覆写 _agent/prep/views/mistakes.html 且与 --out 互斥"),
    },
}
GUIDE_EXAMPLES = {
    "init": {"point_import": GUIDE_POINTS, "course_set": GUIDE_COURSE_SET, "clue_add": GUIDE_CLUE_ADD,
             "clue_resolve": GUIDE_CLUE_RESOLVE, "point_update": GUIDE_POINT_UPDATE, "point_split": GUIDE_POINT_SPLIT},
    "practice": {"round_draft": GUIDE_DRAFT, "round_update": GUIDE_ROUND_UPDATE},
    "grade": {"round_grade": GUIDE_GRADE, "round_grade_regrade": GUIDE_REGRADE},
}
GUIDE_PHASES = ("init", "practice", "grade")


def cmd_guide(args):
    phase = args.phase or "all"
    if args.phase:
        commands = list(GUIDE_COMMANDS[args.phase])
        fields = GUIDE_FIELDS[args.phase]
        examples = dict(GUIDE_EXAMPLES[args.phase])
    else:
        commands = [c for ph in GUIDE_PHASES for c in GUIDE_COMMANDS[ph]]
        fields = {name: spec for ph in GUIDE_PHASES for name, spec in GUIDE_FIELDS[ph].items()}
        examples = {k: v for ph in GUIDE_PHASES for k, v in GUIDE_EXAMPLES[ph].items()}
    if args.json:
        print(json.dumps({"phase": phase, "commands": commands, "fields": fields, "examples": examples,
                          "usage_note": GUIDE_USAGE_NOTE}, ensure_ascii=False))
        return 0
    print(f"== exam-prep v0.4 guide（{phase}）==")
    print("合法命令：")
    for c in commands:
        print("  prep " + c)
    print("\n字段白名单与缺省规则：")
    for name, (whitelist, required, defaults) in fields.items():
        print(f"  [{name}]")
        print("    字段：" + ", ".join(whitelist))
        if required:
            print("    必填：" + "；".join(required))
        print("    缺省/规则：" + defaults)
    print("\n样例说明：")
    print("  " + GUIDE_USAGE_NOTE)
    print("\n主流程样例与独立操作示例（--json 可从 examples 中按子项键取出后喂给对应命令）：")
    print(json.dumps(examples, ensure_ascii=False, indent=2))
    return 0
