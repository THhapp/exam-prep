"""exam-prep v0.4 模块化引擎·内置可端到端串行样例 guide（仅依赖标准库）。"""
import json

GUIDE_POINTS = [
    {"chapter": "第1章 力学基础", "code": "1.1", "name": "受力分析与牛顿第二定律",
     "criteria": "给定质点受力条件，能正确隔离受力并列出牛顿第二定律方程求解加速度",
     "scope": "考内", "weight": 3, "source": "通用教材 1.1"},
    {"chapter": "第1章 力学基础", "code": "1.2", "name": "匀变速直线运动公式",
     "criteria": "给定初速度、加速度与位移条件，能独立选用运动学公式求出时间与速度",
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
             "answer": r"取沿斜面向下为正，沿斜面方向 $mg\sin\theta = ma$，垂直斜面方向 $N - mg\cos\theta = 0$，解得 $a = g\sin\theta = 5\text{ m/s}^2$，方向沿斜面向下。",
             "rubric": "沿斜面与垂直斜面两个方向的受力方程均完整正确，加速度大小与方向均准确。"},
            {"key": "q1.2", "prompt": "说明滑块下滑过程加速度是否恒定，并列式写出代入过程，求滑块滑到底端所用的时间与到达底端时的速度大小（结果保留两位小数）。",
             "points": [{"point_id": 2, "is_main": True, "is_objective": False},
                        {"point_id": 1, "is_main": False, "is_objective": False}],
             "answer": r"下滑过程中重力与支持力的合力 $mg\sin\theta$ 恒定，故加速度 $a = 5\text{ m/s}^2$ 恒定。由 $L = \frac{1}{2}at^2$ 得 $t = \sqrt{2L/a} = \sqrt{8/5} \approx 1.26\text{ s}$，由 $v = at$ 得 $v = 5\sqrt{8/5} \approx 6.32\text{ m/s}$。",
             "rubric": "依据合力恒定说明加速度恒定；公式与代入过程正确；最终时间与速度按精确值保留两位小数（t = 1.26 s，v = 6.32 m/s）。"},
        ],
    }],
}
GUIDE_GRADE = {
    "parts": [
        {"part": "q1.1", "answer_text": "取沿斜面向下为正，沿斜面 mg sinθ = ma，垂直斜面 N - mg cosθ = 0，故 a = 5 m/s²，方向沿斜面向下。",
         "result": "全对", "causes": [],
         "analysis_md": "两个方向的受力方程均完整正确，加速度大小和方向与受力分析一致。"},
        {"part": "q1.2", "answer_text": "合力恒定故 a = 5 m/s² 恒定。由 L = 1/2 a t² 得 t = √(8/5) ≈ 1.26 s；v = at = 5 × 1.26 = 6.30 m/s。",
         "results": [{"point_id": 1, "result": "全对", "causes": []},
                     {"point_id": 2, "result": "粗心", "causes": ["计算"]}],
         "analysis_md": "依据合力恒定判断匀加速与运动学列式均正确，但计算速度时直接代入已舍入的 t = 1.26 s 得到 6.30 m/s，直接用未舍入时间计算，速度保留两位小数为 6.32 m/s。\n\n多步计算保留中间精确值或至少多留一位有效数字，仅在最终结论处统一舍入。"},
    ],
}
GUIDE_REGRADE = {
    "parts": [{
        "part": "q1.2",
        "correction": {"rubric": "依据合力恒定说明加速度恒定，列式与代入正确，时间为 1.26 s。按本题补充评分说明，使用未舍入时间得 6.32 m/s，或明确沿用上一步两位小数时间得 6.30 m/s，均给分。",
                       "erratum": "复核本例课程的补充评分说明后，确认允许沿用上一步已按要求舍入的时间。原采分点遗漏此项，标答不变。"},
        "results": [{"point_id": 2, "result": "全对", "causes": []}],
        "analysis_md": "你正确判断了合力恒定，也写清了沿用 1.26 s 计算速度的过程，按补充评分说明可得全分。",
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
     "criteria": "给定初速度、加速度与位移条件，能独立选用运动学公式求出时间与速度，并说明公式适用条件。"},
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
        "course set": (["name", "exam_date", "exam_notes", "roadmap", "preferences"], [],
                       "仅更新显式字段；exam_date 为 YYYY-MM-DD 或 null；"
                       "roadmap 为对象数组，每项字段 chapter/title/point_ids/focus"
                       "（title 与非空 point_ids 必填，需为有效考内点 ID，整组替换，传 [] 清空；"
                       "同一轮 point_ids 不得重复（支持整数或 p 前缀）；仅接受有效考内点；"
                       "提交后未覆盖考内点以 warnings 提示）；"
                       "preferences 为短句字符串数组，≤8 条、单条 ≤60 字，整组替换"),
        "point import": (["chapter", "code", "name", "criteria", "scope", "weight", "scope_note", "source"],
                         ["chapter", "name"], "scope 默认 考内；weight 默认 2；code/criteria/scope_note/source 默认空串"),
        "point update": (["id", "chapter", "code", "name", "criteria", "scope", "weight", "scope_note", "source", "status"],
                         ["id"], "仅更新显式字段；scope/weight 同 point import；status 仅可写 有效/已停用（已拆分只由 split 写入）"),
        "point split": (["chapter", "code", "name", "criteria", "scope", "weight", "scope_note", "source"],
                        ["name（数组至少 2 个子点）"], "chapter/scope/weight 省略时继承源点；code/criteria/scope_note/source 默认空串"),
        "clue add": (["content", "chapter", "point_id", "source"], ["content"],
                     "chapter/source 默认空串；point_id 可省略或 null"),
        "clue resolve": (["id", "resolution"], ["id", "resolution"], "无（resolution 必填非空）"),
    },
    "practice": {
        "round draft": (["title", "questions[].key/title/stem/images",
                         "questions[].parts[].key/prompt/points/answer/rubric",
                         "questions[].parts[].points[].point_id/is_main/is_objective"],
                        ["title", "questions", "questions[].key", "questions[].parts",
                         "questions[].parts[].key", "questions[].parts[].prompt",
                         "questions[].parts[].points", "questions[].parts[].points[].point_id"],
                        "顶层 title 必填非空；questions[].title 与 questions[].stem 默认空串；questions[].parts 与 questions[].parts[].points 均须为非空数组；questions[].parts[].answer 与 questions[].parts[].rubric 默认空串；每个考点的 is_main 默认 true，is_objective 默认 false；images 支持 .png/.jpg/.jpeg/.webp/.gif，复制到 _agent/prep/assets/"),
        "round update": (["title", "questions"], [],
                         "至少提供 title 或 questions 之一；仅草稿可改，questions 为整组替换并重新校验"),
    },
    "grade": {
        "round grade 首次": (["parts[].part", "answer_text", "answer_refs", "analysis_md", "results[]", "result",
                              "causes", "correction", "point_id", "is_main", "is_objective"],
                             ["parts[].part 全量覆盖全部小问与考点", "result（单考点）或 results[]（多考点）", "analysis_md（每问非空）", "仅传 correction 时，correction.erratum 必填非空"],
                             "result 合法枚举（6 档）：全对 / 粗心 / 有错 / 非独立 / 未做 / 废题；"
                             "causes 合法枚举（6 类）：能力类 记忆 / 原理 / 方法，执行类 审题 / 计算 / 漏写；"
                             "causes 默认 []；answer_text 默认空串，analysis_md 必填非空；answer_refs 为字符串或数组；is_main 省略继承卷面（默认 true），显式仅允许主降辅 true→false；is_objective 只读继承卷面（默认 false）；correction 可省略，提供时可改 answer 或 rubric，并须给非空 erratum"),
        "round grade 改判": (["parts[].part", "answer_text", "answer_refs", "analysis_md", "results[]", "result",
                              "causes", "correction", "point_id", "is_main", "is_objective"],
                             ["parts[].part（仅既有键，禁补插）", "改 result 时显式提供新 causes", "仅传 correction 时，correction.erratum 必填非空"],
                             "result 合法枚举（6 档）：全对 / 粗心 / 有错 / 非独立 / 未做 / 废题；"
                             "causes 合法枚举（6 类）：能力类 记忆 / 原理 / 方法，执行类 审题 / 计算 / 漏写；"
                             "仅更新显式字段；is_main 仅允许单向主降辅 true→false，禁止辅升主；is_objective 只读继承冻结卷面；correction 可省略，提供时可改 answer 或 rubric，并须给非空 erratum"),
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
        print(json.dumps({"phase": phase, "commands": commands, "fields": fields, "examples": examples},
                         ensure_ascii=False))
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
    print("\n可串行样例（--json 可直接取出 examples；以下 JSON 可直接喂给对应命令）：")
    print(json.dumps(examples, ensure_ascii=False, indent=2))
    return 0
