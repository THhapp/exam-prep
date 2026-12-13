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
        return c.transition(cmd, o.round, x)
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
    "page rebuild": "按当前轮重建练习.html，不重复提交判读。",
    "init": "仅新库。prep --course-root . init",
    "status set": '课程元信息，可选 phase date profile scene exam name。{"phase":"首测"}',
    "material import": '批量材料。{"items":[{"role":"课件","path":"raw/a.pdf","segments":[{"locator":"p1"}]}]}。库外用 reference 替换 path，pairs 填已有材料 ID 数组。',
    "material revise": '补录片段去向。{"id":"m1","segments":[{"locator":"p1","outcome":"a1"}]}',
    "clue import": '批量线索。{"items":[{"source":"答疑","chapter":"第一章","text":"边界条件易漏"}]}。可用 action 代替 chapter。',
    "claim import": '当期明示方可降档。rule 取 主练 明确排除 了解 未知。{"items":[{"target":"a1","rule":"了解","basis":"当期明示","source":"课堂第3页"}]}',
    "directive add": 'mode 取 加练 暂停 阅读 移出 恢复。{"target":"course","mode":"暂停","reason":"学习者原话"}',
    "catalog import": "目标形态 "
    + FORMS
    + '。缺来源进入候选。{"chapter":"章","source":{"material":"m1","locator":"p1"},"topics":[{"title":"主题","actions":[{"key":"x","target":"应用","requirement":"给定闭区间两端，独立求出整数个数并正确计入端点"}]}]}',
    "catalog revise": '修订或 split 动作数组。{"action":"a1","reason":"补核","target":"回忆"}',
    "catalog link": '复核退场证据。{"id":"j1","action":"a2","reason":"原答第二步"}',
    "plan set": '宏观安排。{"plan":"第一天阅读，第二天综合练习"}',
    "round prepare": "--publish 生成待交付题面。主辅取 主 辅。形态 "
    + FORMS
    + '。同原型沿用 question.origin，原题重做用 redo，辨认加 slot.condition，应用在 private 加 check 对象，含 method 和 result。{"phase":"首测","questions":[{"key":"Q1","stem":"写出定义","parts":[{"key":"p1","prompt":"写出闭区间的端点规则。","slots":[{"action":"a1","role":"主","form":"回忆"}],"private":{"answer":"两端都包含","points":["规则"]}}]}]}',
    "round confirm": '--round r1 实际发出后确认。{"version":"v1"}',
    "attempt receive": '--attempt t1。已作答 交白卷 未触达 已改阅读。{"responses":[{"part":"p1","state":"已作答","answer":"原答"}]}',
    "round grade": "--attempt t1 [--close]。处置 有效 待复核 未触达 已改阅读 漏出 无效题。表现 独立全对 受提示完成 猜对或有疑 错或部分错。错误需 note 与 causes 数组，取 "
    + CAUSES
    + '。{"responses":[{"part":"p1","state":"已作答","answer":"原答"}],"judgements":[{"slot":"s1","disposition":"有效","result":"独立全对"}]}',
    "correct": '以当前判读 ID 更正。{"id":"j1","reason":"纯笔误","judgement":{"disposition":"排除"}}',
    "export": "--view topics|plan|paper|feedback|summary|study-source。题面和讲评需 --round r1。--output 新文件路径。",
    "round sheet": "--attempt t1。responses 为已收作答，missing 为未判槽位。只补缺项。",
    "round show": "--round r1 默认公开题面。--internal 包含答案，禁止直接交付。",
    "round publish": "--round r1 发布草稿，不传 JSON。待交付后核实送达再 confirm。",
    "round close": "--attempt t1 所有槽位已处置后结案，无须重复交卷。待复核可继续存在。",
    "round cancel": "--round r1 仅草稿、待交付或已发可撤销。传 reason。",
    "resume": "occupied 为占用轮次，latest 可能为草稿。page 过期时用 page rebuild。",
    "gaps": "主练和额外练习的缺口或待复核项，含暂停项。选题须检查 paused。",
    "coverage": "当前主练动作数 total、有效实测 tested、形态匹配 matched、达标 passed。",
    "check": "列出已登记但缺去向的片段及缺失附件，不能判断未登记资料。",
    "stats": "historical 统计当前版本的错因次数，affected 按动作去重，open 为未消项错因。",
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
    "history": "按尝试顺序查看判读及历次更正。",
}
for name in ("claim import", "directive add"):
    HELP[name] += (
        ' target 支持 course、动作 ID、唯一名称或 {"chapter":"章","topic":"主题"}。'
    )
HELP["round grade"] += (
    " 非有效、提示或猜对需 note。已收 responses 不重传。追加 extra 后先查 sheet。"
)
HELP["correct"] += " 未指定的实测 role、form、condition 沿用前判。"

HELP["review resolve"] = HELP["correct"]


def main():
    p = argparse.ArgumentParser(
        description="课程备考工具", epilog="命令 · " + ", ".join(WRITES + READS)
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
                p.epilog = (
                    name
                    + " · "
                    + HELP.get(
                        name,
                        '{"id":"目标编号","reason":"依据"}'
                        if name
                        in ("directive revoke", "material retire", "clue resolve")
                        else '{"reason":"依据"}'
                        if name in ("round cancel", "course finish", "course reopen")
                        else "按需提供筛选参数。",
                    )
                )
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
                p.formatter_class = argparse.RawTextHelpFormatter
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
