"""Local command line. Reads never create a database."""

import argparse
import json
import sqlite3
import sys
from collections import Counter
from contextlib import closing
from pathlib import Path

from . import page
from .db import Store, connect, dump
from .derive import FORMS, coverage
from .practice import CAUSES, Practice, paper

WRITES = """init,page rebuild,status set,directive add,directive revoke,material import,material revise,material retire,
clue import,clue resolve,catalog import,catalog link,catalog revise,claim import,plan set,
round prepare,round publish,round confirm,attempt receive,round grade,round close,
round cancel,review resolve,correct,course finish,course reopen""".replace(
    "\n", ""
).split(",")
READS = """status show,material scan,material list,clue list,catalog show,claim list,
scope show,scope diff,plan show,overview,inspect,coverage,gaps,round list,round show,
round sheet,review list,history,resume,check,stats,export""".replace("\n", "").split(
    ","
)
GUIDE = (
    "用法 · prep [--course-root 目录] [--db 库] <命令> [选项]\n"
    "载荷 · 写命令经 --input -（标准输入）或 --input 文件接收 UTF-8 JSON 对象；"
    "init、round publish、page rebuild 不收载荷。\n"
    "输出 · 写命令回执 JSON；读取按结果输出文本或 JSON，--json 强制 JSON；"
    "--output 只写新文件。退出码 3 表示业务已提交、页面未更新，"
    "修复后运行 prep page rebuild。\n"
    "筛选 · 部分读取命令支持 --chapter --topic --action、--round 或 --attempt。\n"
    "预览 · catalog、directive、claim 写命令支持 --preview。\n"
    "帮助 · prep <命令> --help 查看字段、枚举与回执。\n"
    "命令 · " + ", ".join(WRITES + READS)
)


def query(c, cmd, o):
    actions = [
        a
        for a in c.actions()
        if all(
            not getattr(o, k) or getattr(o, k) == a["id" if k == "action" else k]
            for k in ("chapter", "topic", "action")
        )
    ]
    ids = {a["id"] for a in actions}
    rounds = c.all("round")
    current = [
        j
        for j in c.current()
        if j["action"] in ids
        and (not o.round or j["round"] == o.round)
        and (not o.attempt or "t" + str(j["order"]) == o.attempt)
    ]
    if cmd == "material scan":
        return [
            p.relative_to(c.root).as_posix()
            for p in (c.root / "raw").rglob("*")
            if p.is_file() and not p.name.startswith(("~", "."))
        ]
    if cmd == "status show":
        return c.info
    if cmd in ("material list", "claim list"):
        return c.all(cmd.split()[0])
    if cmd == "clue list":
        return c.clues()
    if cmd == "scope diff":
        return c.all("scope")
    if cmd == "plan show":
        return c.info.get("plan", [])
    if cmd == "coverage":
        return coverage(actions)
    if cmd == "stats":
        return {
            "coverage": coverage(actions),
            "historical": Counter(k for j in current for k in j.get("causes", [])),
            "affected": Counter(
                k
                for a in ids
                for k in {
                    k for j in current if j["action"] == a for k in j.get("causes", [])
                }
            ),
            "excluded": sum(j["disposition"] == "排除" for j in current),
            "open": Counter(
                k for a in actions if a["scope"] != "退场" for k in a["causes"]
            ),
            "rounds": len({j["round"] for j in current if j["disposition"] == "有效"}),
        }
    if cmd == "gaps":
        return [
            a
            for a in actions
            if a["scope"] in ("主练", "额外练习")
            and (a["state"] != "已达标" or a["review"])
        ]
    if cmd == "inspect":
        return {
            "actions": actions,
            "evidence": current,
            "links": [l for l in c.all("link") if l["action"] in ids],
        }
    if cmd == "history":
        return [
            j
            for j in c.history()
            if j["action"] in ids
            and (not o.round or o.round == j["round"])
            and (not o.attempt or o.attempt == "t" + str(j["order"]))
        ]
    if cmd == "review list":
        return [j for j in current if j["disposition"] == "待复核"]
    if cmd == "round list":
        return [{k: v for k, v in r.items() if k != "questions"} for r in rounds]
    if (
        cmd in ("round sheet", "round show")
        or cmd == "export"
        and o.view in ("paper", "feedback")
    ):
        r = c.attempt(o.attempt) if o.attempt else c.get(o.round, "round")
        if o.round and r["id"] != o.round:
            raise ValueError("轮次与尝试不匹配")
        if cmd == "round sheet":
            return c.sheet(r)
        c.apply_answers(r)
        if cmd == "round show" and o.internal:
            return r
        if cmd == "export" and o.view == "feedback":
            if "number" not in r:
                raise ValueError("未发题，无法讲评")
            return paper(
                r,
                c.responses(r["number"]),
                [j for j in c.current() if j["round"] == r["id"]],
                c.slots(r["id"]),
            )
        return paper(r)
    if cmd == "check":
        stored = {p for r in rounds for q in r["questions"] for p in q["images"]}
        stored.update(
            a["locator"]
            for r in rounds
            for a in c.responses(r.get("number")).values()
            if a.get("locator")
        )
        return {
            "orphans": [
                p.relative_to(c.root).as_posix()
                for p in (c.root / "_agent/prep/assets").glob("*")
                if p.relative_to(c.root).as_posix() not in stored
            ],
            "missing": [
                m["path"]
                for m in c.all("material")
                if m.get("path") and not (c.root / m["path"]).exists()
            ],
            "images": [p for p in stored if not (c.root / p).is_file()],
            "unmapped": [a["id"] for a in actions if not a.get("source")],
            "segments": [
                s
                for m in c.all("material")
                for s in m.get("segments", [])
                if not s.get("outcome")
            ],
            "foreign_keys": c.db.execute("pragma foreign_key_check").fetchall(),
        }
    if cmd in ("resume", "overview"):
        active = [r for r in rounds if r["state"] not in ("已结案", "已撤销")]
        return {
            "course": c.info,
            "coverage": coverage(actions),
            "directives": [d for d in c.all("directive") if not d.get("revoked")],
            "page": page.status(c),
            "occupied": next((r["id"] for r in active if r["state"] != "草稿"), None),
            "latest": rounds[-1]["id"] if rounds else None,
            "next": [
                "round sheet --attempt " + r["attempt"]
                if "attempt" in r
                else "round show --round " + r["id"]
                for r in active
            ]
            or ["gaps"],
            "conflicts": [a["id"] for a in actions if a["conflict"]],
            "active": [
                dict(c.sheet(r), round=r["id"], version=r["version"]) for r in active
            ],
            "review": query(c, "review list", o),
            "check": query(c, "check", o),
            "clues": [l for l in c.clues() if not l["resolved"]],
        }
    if cmd == "export":
        if o.view == "study-source":
            selected = []
            for r in rounds:
                if o.round and o.round != r["id"]:
                    continue
                parts = {s["part"] for s in c.slots(r["id"]) if s["action"] in ids}
                r["questions"] = [
                    q
                    for q in r["questions"]
                    if any(p["key"] in parts for p in q["parts"])
                ]
                if r["questions"]:
                    c.apply_answers(r)
                    selected.append(r)
            return {
                "actions": actions,
                "claims": c.all("claim"),
                "evidence": current,
                "rounds": selected,
            }
        if o.view == "plan":
            return "# 复习计划\n\n" + str(c.info.get("plan", "尚未安排"))
        if o.view == "summary":
            v = coverage(actions)
            return (
                f"# 复盘\n\n主练 {v['total']} 项，实测 {v['tested']} 项，达标 {v['passed']} 项。\n\n"
                + "\n".join(
                    f"- {a['requirement']} · {a['state']} · {'、'.join(a['causes'])}"
                    for a in actions
                )
            )
        return "|章节|知识点与动作|训练范围|验收形态|\n|---|---|---|---|\n" + "\n".join(
            "|"
            + "|".join(
                v.replace("|", "\\|").replace("\n", "<br>")
                for v in [
                    a["chapter"],
                    a["topic"] + " · " + a["requirement"],
                    a["scope"],
                    a["target"],
                ]
            )
            + "|"
            for a in actions
            if not a.get("retired")
        )
    return actions


def run(c, cmd, o, x):
    if cmd in READS:
        return query(c, cmd, o)
    if c.info.get("closed") and cmd != "course reopen":
        raise ValueError("课程已结案")
    if cmd == "round prepare":
        return c.prepare(x, o.publish)
    if cmd in ("round publish", "round confirm", "round cancel"):
        result = c.transition(cmd, o.round, x)
        if cmd == "round publish":
            result["version"] = c.get(o.round, "round")["version"]
        return result
    if cmd in ("round grade", "attempt receive", "round close"):
        if cmd == "attempt receive" and set(x) != {"responses"}:
            raise ValueError("只接收 responses")
        return c.grade(o.attempt, x, o.close or cmd == "round close")
    if cmd in ("review resolve", "correct"):
        return c.correct(x)
    if (
        cmd.startswith(("catalog ", "directive ", "claim "))
        or cmd == "status set"
        and "scene" in x
    ):
        before = c.actions()
        result = c.change(cmd, x)
        after = c.actions()
        old = {a["id"]: a["scope"] for a in before}
        changes = {
            a["id"]: [old.get(a["id"]), a["scope"]]
            for a in after
            if old.get(a["id"]) != a["scope"]
        }
        diff = {
            "command": cmd,
            "changes": changes,
            "before": coverage(before)["total"],
            "after": coverage(after)["total"],
            "reason": x.get("reason", result),
        }
        if o.preview:
            c.db.rollback()
            return diff
        c.add("scope", "scope", diff)
        return result
    return c.change(cmd, x)


HELP = {
    "init": "仅新库；已有文件拒绝覆盖。回执 db。不接收载荷。",
    "page rebuild": "按当前轮重建练习.html，不重复提交判读。不接收载荷。",
    "status set": "可选 name phase date profile scene exam；date 用 YYYY-MM-DD，scene 决定适用口径。",
    "material import": "items[{role,path 或 reference,pairs,segments}]。path 相对课程根；库外材料用 reference；pairs 为已有材料 ID 数组；segments 项可含 locator risk checked outcome。回执 ID 数组。"
    '示例 {"items":[{"role":"课件","path":"raw/第一章.pdf"}]}',
    "material revise": '整组替换该材料的 segments。{"id":"m1","segments":[{"locator":"p1","outcome":"a1"}]}',
    "material retire": '保留旧引用的退场标记。{"id":"m1","reason":"依据"}',
    "clue import": "items[{source,text,action 或 chapter}]。回执 ID 数组。",
    "clue resolve": '记录核查结论。{"id":"l1","reason":"结论"}。resolved 由判读计算，不等于通过。',
    "catalog import": "按章导入动作。target 取 "
    + FORMS
    + "；缺 source 进入待核候选；批内 key 只用于映射，回执 key→动作 ID。source 为一个或多个 {material,locator}；动作可带 source、candidate、condition。"
    '{"chapter":"章","source":{"material":"m1","locator":"p1"},"topics":[{"title":"主题","actions":[{"key":"x","target":"应用","requirement":"给定闭区间两端，独立求出整数个数并正确计入端点"}]}]}',
    "catalog revise": "修订动作或 split 替换。改 requirement 必须用 split。"
    '{"action":"a1","reason":"补核","target":"回忆"}',
    "catalog link": '用当前判读 id 复核退场动作的证据。{"id":"j1","action":"a2","reason":"原答第二步"}',
    "claim import": "items[{target,rule,basis,source,scene?,replaces?}]。rule 取 主练 明确排除 了解 未知；降档需 basis=当期明示；replaces 为被替代 claim 的 id。",
    "directive add": "保存学习者原话。target 支持 course、动作 ID、唯一名称或 {chapter,topic}；mode 取 加练 暂停 阅读 移出 恢复。"
    '{"target":"course","mode":"暂停","reason":"学习者原话"}',
    "directive revoke": '撤回指令。{"id":"d1","reason":"依据"}',
    "plan set": '保存 Markdown 正文。{"plan":"第一天阅读，第二天综合练习"}',
    "round prepare": "必填 phase、questions。phase 为训练目的；questions[{key,stem,parts,images?,origin?}]；"
    "images 可选，为课程内 PNG、JPEG、WebP 相对路径；origin 标同原型，redo 指向原轮次。part key 整轮唯一。"
    "可独立作答、评阅的小问各用一个 part；同一动作可分属多个 part，同一 part 只登记一次。"
    "公共条件与并排短表放 stem，prompt 只写本问要求，编号由程序生成。"
    "slots[{action,role,form,condition?}]，role 取 主 辅，form 取 "
    + FORMS
    + "；辨认需 condition，应用需 private.check.method 与 result。"
    "private.answer 为标答与必要解法，points 为采分点。--publish 生成待交付题面。回执 round version paper。"
    '示例 {"phase":"首测","questions":[{"key":"q1","stem":"闭区间 [2,7]。","parts":[{"key":"p1","prompt":"写出端点规则。","slots":[{"action":"a1","role":"主","form":"回忆"}],"private":{"answer":"两端都包含","points":["规则"]}}]}]}',
    "round publish": "--round r1 发布草稿，不传载荷。待实际送达后 confirm。回执含 version。",
    "round confirm": '--round r1 实际发出后传 {"version":"v1"}；回执 attempt。',
    "attempt receive": "只收作答。--attempt t1。"
    '{"responses":[{"part":"p1","state":"已作答","answer":"原答"}]}。'
    "state 取 已作答 交白卷 未触达 已改阅读；可附课程相对路径 locator。",
    "round grade": "--attempt t1 [--close]。responses 同 attempt receive，已收的不重传；追加 extra 后先查 sheet。"
    "judgements[{slot,disposition,result?,causes?,note?,role?,form?,condition?}]；"
    "disposition 取 有效 待复核 未触达 已改阅读 漏出 无效题。有效时 result 取 独立全对 受提示完成 猜对或有疑 错或部分错；"
    "错或部分错必填 causes 数组与 note，受提示完成、猜对或有疑必填 note；causes 取 "
    + CAUSES
    + "；初判非有效处置需 note 且不判正误。"
    "交白卷仍须给有效处置，程序自动判 错或部分错（causes=[归因待查]）。"
    "extra 追加 part action role form reason 映射，辨认补 condition。"
    "按 part 核对原答与标答等价性，有疑义时才在 note 给出反例；能执行的穷举验算实际执行。回执 sheet 与 judged。"
    '示例 {"responses":[{"part":"p1","state":"已作答","answer":"两端都包含"}],"judgements":[{"slot":"s1","disposition":"有效","result":"受提示完成","note":"提示端点后作答"}]}',
    "round close": "--attempt t1 所有槽位已处置后结案，无须重复交卷。待复核可继续存在。",
    "round cancel": '--round r1 传 {"reason":"依据"}；仅 草稿、待交付、已发 可撤销。',
    "correct": "用当前判读 id 更正。顶层 reason 只存内部 history 的 revision_reason，不写入公开 note。"
    "judgement 需 disposition（纯笔误用 排除，不产生成功）；有效时按新处置给 result，错或部分错、受提示完成、猜对或有疑须显式给公开 note，独立全对可省略；非有效处置可只给 reason。"
    "更正标答须同时给顶层 answer 与非空 points 数组；原题有 check 时还须给全新 check（method、result，必要时 counterexample），原题无 check 时 check 可选。"
    "未指定的实测 role、form、condition 沿用；同问其余有效判读自动转待复核，只存 revision_reason。"
    '排除示例 {"id":"j1","reason":"笔误","judgement":{"disposition":"排除"}}；'
    '换标答示例 {"id":"j1","reason":"原标答漏端点","judgement":{"disposition":"待复核"},"answer":"闭区间两端都包含","points":["端点规则"],"check":{"method":"代入端点","result":"x=2 与 x=7 均满足"}}',
    "course finish": '结案前须无未结轮次。{"reason":"依据"}',
    "course reopen": '重新开放课程。{"reason":"依据"}',
    "export": "--view topics|plan|paper|feedback|summary|study-source。paper 和 feedback 需 --round 或 --attempt，只按整轮导出。--output 新文件路径。",
    "round sheet": "--attempt t1。responses 为已收作答，missing 为未判槽位。只补缺项。",
    "round show": "--round r1 或 --attempt t1 默认公开题面。--internal 包含答案，禁止直接交付。",
    "resume": "接续摘要：course coverage directives page occupied latest next conflicts active review check clues。",
    "gaps": "主练和额外练习的未达标、未测或待复核项，含暂停项。选题须检查 paused。",
    "coverage": "只统计主练：total 动作数、tested 有效主点实测、matched 形态匹配、passed 达标。",
    "check": "列出已登记但缺去向的片段、无来源动作、缺失附件与失联配图，不能判断未登记资料。",
    "stats": "historical 为当前版本错因次数，affected 按动作去重，open 为未消项错因，excluded 为排除数，rounds 为有效轮数。",
    "status show": "返回课程元信息，完整接续用 resume。",
    "overview": "与 resume 共用摘要。可按章、主题或动作筛选统计。",
    "material scan": "只读扫描 raw 下的候选文件，不入库。",
    "material list": "列出已登记材料及退场依据。",
    "clue list": "resolved 为是否已核查，不代表通过。",
    "catalog show": "查看动作、当前范围、达标状态与待复核项。",
    "claim list": "按登记顺序回取考试依据、场景和替代关系。",
    "scope show": "查看范围、暂停状态和冲突。ambiguous 为旧版歧义记录，需人工复核。",
    "scope diff": "查看历次变更前后分母和范围变化。",
    "plan show": "读取已保存的计划正文，未设置时返回空数组。",
    "inspect": "--action a1 查看实测证据、动作状态和拆分关联。",
    "round list": "列出所有轮次与状态，不含题面。",
    "review list": "返回当前待复核判读，用其 id 追加复核。",
    "history": "按尝试顺序查看判读及历次更正，含内部 revision_reason；--round、--attempt 限定。",
}
HELP["claim import"] += (
    ' target 支持 course、动作 ID、唯一名称或 {"chapter":"章","topic":"主题"}。'
)
HELP["review resolve"] = HELP["correct"]


def main():
    p = argparse.ArgumentParser(
        description="课程备考工具。",
        epilog=GUIDE,
        formatter_class=argparse.RawTextHelpFormatter,
    )
    p.add_argument("command", nargs="+")
    for name in (
        "db",
        "course-root",
        "chapter",
        "topic",
        "action",
        "round",
        "attempt",
        "input",
        "output",
    ):
        p.add_argument("--" + name)
    for name in ("publish", "close", "json", "internal", "preview"):
        p.add_argument("--" + name, action="store_true")
    p.add_argument(
        "--view",
        choices=["topics", "plan", "paper", "feedback", "study-source", "summary"],
        default="topics",
    )
    if "--help" in sys.argv:
        for name in sorted(WRITES + READS, key=len, reverse=True):
            if " " + name + " " in " " + " ".join(sys.argv[1:]) + " ":
                p.epilog = name + " · " + HELP[name]
                if name in WRITES:
                    p.epilog += (
                        "\n"
                        + (
                            "无须载荷。"
                            if name
                            in ("init", "round publish", "page rebuild", "round close")
                            else "使用 --input - 传 UTF-8 JSON。"
                        )
                        + " 退出码 3 表示已入库，只重建页面。"
                    )
                p.epilog += "\n全局约定见 prep --help。"
                break
    o = p.parse_args()
    cmd = " ".join(o.command)
    if (
        cmd == "export"
        and o.view in ("feedback", "paper")
        and not (o.round or o.attempt)
    ):
        p.error("需要 --round 或 --attempt")
    if (
        cmd == "export"
        and o.view in ("feedback", "paper")
        and any((o.chapter, o.topic, o.action))
    ):
        p.error("试卷和评阅按整轮导出，不支持章节、主题或动作筛选")
    if cmd not in WRITES + READS:
        p.error("未知命令 " + cmd)
    path = Path(o.db or Path(o.course_root or ".") / "_agent/prep/prep.db").resolve()
    root = Path(o.course_root or ".").resolve()
    if o.db and not o.course_root and len(path.parents) > 2:
        root = path.parents[2]
    if not o.course_root and path.parent.parts[-2:] != ("_agent", "prep"):
        p.error("自定义库需 --course-root")
    if o.preview and not cmd.startswith(
        (
            "catalog import",
            "catalog revise",
            "catalog link",
            "directive ",
            "claim import",
        )
    ):
        p.error("仅范围变更支持 --preview")
    if cmd in ("round grade", "attempt receive", "round close") and not o.attempt:
        p.error("需要 --attempt")
    if not o.db and path.parent != root / "_agent" / "prep":
        p.error("默认工作层路径越界")
    if path.is_relative_to(root / "raw") or path.is_relative_to(
        (root / "raw").resolve()
    ):
        p.error("raw 只读")
    try:
        x = {}
        if o.input:
            x = json.loads(
                sys.stdin.buffer.read()
                if o.input == "-"
                else Path(o.input).read_bytes()
            )
        write = cmd in WRITES
        if o.input and (not write or cmd in ("init", "round publish", "page rebuild")):
            p.error("此命令不接收载荷")
        if o.close and cmd != "round grade" or o.publish and cmd != "round prepare":
            p.error("检查 --close 或 --publish")
        if not isinstance(x, dict):
            p.error("输入应为对象")
        if write and o.output:
            p.error("写命令不支持 --output")
        with closing(connect(path, cmd == "init", write)) as db, db:
            db.execute("begin immediate" if write else "begin")
            if cmd == "init":
                Store(db).add("course", "c", {"name": root.name})
                result = {"db": str(path)}
            else:
                c = Practice(db, root)
                refresh = write and page.schedule(c, cmd, o, x)
                result = {} if cmd == "page rebuild" else run(c, cmd, o, x)
                if refresh:
                    page.mark(c, cmd, result)
                    db.commit()
                    if not isinstance(result, dict):
                        result = {"data": result}
                    try:
                        result["page"] = page.publish(c)
                    except (ValueError, OSError) as exc:
                        sys.stdout.reconfigure(encoding="utf8")
                        print(
                            dump(
                                dict(
                                    result,
                                    committed=True,
                                    page={"updated": False, "error": str(exc)},
                                )
                            )
                        )
                        p.exit(
                            3,
                            "已入库，页面未更新。请修复后执行 prep page rebuild · "
                            + str(exc)
                            + "\n",
                        )
        out = (
            result
            if not write and isinstance(result, str) and not o.json
            else dump(result)
        )
        if o.output:
            dest = Path(o.output).resolve()
            if (
                dest.is_relative_to((root / "raw").resolve())
                or dest.is_relative_to(root / "raw")
                or dest.is_relative_to(root / "_agent")
                or dest == path
            ):
                p.error("禁止覆盖原件或工作层")
            if cmd == "export" and o.view in ("paper", "feedback") and not o.json:
                import re
                import shutil

                if dest.exists():
                    raise ValueError("目标已存在")
                names = re.findall(r"!\[附图\]\(<(_agent/prep/assets/[^>]+)>\)", out)
                for name in names:
                    if (
                        not (root / name)
                        .resolve()
                        .is_relative_to(root / "_agent/prep/assets")
                        or not (root / name).is_file()
                    ):
                        raise ValueError("缺少题面附件 " + name)
                for name in names:
                    target = dest.parent / (dest.stem + ".assets") / Path(name).name
                    if target.resolve().parent.parent != dest.parent:
                        raise ValueError("输出路径越界")
                    target.parent.mkdir(exist_ok=True)
                    if not target.exists():
                        shutil.copyfile(root / name, target)
                    elif target.read_bytes() != (root / name).read_bytes():
                        raise ValueError("附件冲突")
                    out = out.replace(name, target.relative_to(dest.parent).as_posix())
            with dest.open("x", encoding="utf8") as f:
                f.write(out + "\n")
        else:
            sys.stdout.reconfigure(encoding="utf8")
            print(out)
    except (ValueError, KeyError, sqlite3.Error, OSError) as e:
        p.error(f"{cmd} · {e}")
