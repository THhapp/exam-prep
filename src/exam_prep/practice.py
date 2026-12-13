import hashlib
import re

from .course import Course, choice, fields, local
from .db import dump
from .derive import FAIL, FORMS

CAUSES = "概念遗忘 原理误区 方法盲区 计算与审题失误 归因待查"

PART_NUMBER = re.compile(
    r"^([（(][0-9]+[）)])\s*(?=(?:查询|计算|写出|求出|判断|证明|列出|求解|说明|"
    r"分析|推导|画出|绘制|化简|解释|确定|估算|比较|描述|求|证))"
)


def duplicated_part_number(prompt):
    """Handwritten sub-question number followed by an explicit task."""
    m = PART_NUMBER.match(prompt)
    return m.group(1) if m else None


def can_reveal(grades, slots, part):
    """Only settled judgements can disclose the solution and free-text notes."""
    expected = {s["id"] for s in slots if s["part"] == part}
    return (
        bool(expected)
        and expected == {j["slot"] for j in grades}
        and all(j["disposition"] == "有效" for j in grades)
    )


def public_note(j):
    """Public note. Legacy revisions may have the internal reason mixed into it."""
    if j.get("previous") and "revision_reason" not in j:
        return ""
    return j.get("note", "")


def paper(r, responses=None, grades=(), slots=()):
    lines = []
    for n, q in enumerate(r["questions"], 1):
        lines.append(f"## 第 {n} 题\n\n{q['stem']}")
        for path in q.get("images", []):
            lines.append(f"![附图](<{path}>)")
        complete = responses is not None and all(
            responses.get(p["key"], {}).get("state") in ("已作答", "交白卷")
            for p in q["parts"]
        )
        for i, p in enumerate(q["parts"], 1):
            lines.append(f"**({i})** {p['prompt']}")
            if complete:
                a = responses[p["key"]]
                selected = [j for j in grades if j["part"] == p["key"]]
                reveal = can_reveal(selected, slots, p["key"])
                notes = []
                for j in selected:
                    note = public_note(j) if reveal else ""
                    notes.append(note or j.get("result", j["disposition"]))
                solution = p["private"]["answer"] if reveal else "暂不判定"
                cells = [
                    a.get(
                        "answer", "原答见提交材料" if a.get("locator") else a["state"]
                    ),
                    solution,
                    "、".join(notes),
                ]
                lines.append(
                    "|你的作答|正确答案|核对|\n|---|---|---|\n|"
                    + "|".join(
                        str(v).replace("|", "\\|").replace("\n", "<br>") for v in cells
                    )
                    + "|"
                )
    text = "\n\n".join(lines)
    if re.search(r"\]\(\s*<?(?:https?://|//)|<img\s", text, re.I):
        raise ValueError("题面和讲评需自包含，请移除远程链接或内嵌图片标签")
    return text


class Practice(Course):
    def apply_answers(self, r):
        answers = {a["part"]: a for a in self.all("answer") if a["round"] == r["id"]}
        for q in r["questions"]:
            for part in q["parts"]:
                a = answers.get(part["key"])
                if not a:
                    continue
                part["private"]["answer"] = a["answer"]
                for key in ("points", "check"):
                    if key in a:
                        part["private"][key] = a[key]
                    else:
                        part["private"].pop(key, None)

    def image(self, name):
        data = local(self.root, name).read_bytes()
        if not data:
            raise ValueError("空附件")
        path = (
            self.root
            / "_agent/prep/assets"
            / (hashlib.sha256(data).hexdigest() + local(self.root, name).suffix)
        )
        if not path.resolve().is_relative_to(self.root / "_agent/prep/assets"):
            raise ValueError("附件路径越界")
        path.parent.mkdir(parents=True, exist_ok=True)
        if not path.exists():
            path.write_bytes(data)
        return path.relative_to(self.root).as_posix()

    def prepare(self, x, publish):
        fields(x, "questions phase", "source redo")
        if x.get("redo"):
            self.get(x["redo"], "round")
        actions = {a["id"]: a for a in self.actions()}
        rid = self.add("round", "r", {})
        if len({q["key"] for q in x["questions"]}) != len(x["questions"]):
            raise ValueError("重复题号")
        parts = set()
        for n, q in enumerate(x["questions"], 1):
            fields(q, "key stem parts", "origin images")
            q["images"] = [self.image(path) for path in q.get("images", [])]
            if x.get("redo"):
                old = self.get(x["redo"], "round")
                origins = {z["key"]: z["origin"] for z in old["questions"]}
                q["origin"] = origins[q["key"]]
            if "origin" not in q:
                identity = [
                    q["stem"],
                    q["images"],
                    [part["prompt"] for part in q["parts"]],
                ]
                q["origin"] = hashlib.sha256(dump(identity).encode()).hexdigest()[:20]
            for p in q["parts"]:
                fields(p, "key prompt slots private")
                marker = duplicated_part_number(p["prompt"])
                if marker:
                    raise ValueError(
                        f"第 {n} 题小问 {p['key']} 的 prompt 以手写小问号"
                        f"“{marker}”和任务动词开头；"
                        "请删除该编号，多个小问请拆为独立 part 后重试"
                    )
                if p["key"] in parts:
                    raise ValueError("轮内小问键必须唯一")
                parts.add(p["key"])
                private = p["private"]
                fields(private, "answer points", "check")
                for s in p["slots"]:
                    fields(s, "action role form", "condition")
                    choice(s, "role", "主 辅")
                    choice(s, "form", FORMS)
                    if s["form"] == "应用":
                        fields(
                            private.get("check", {}), "method result", "counterexample"
                        )
                    if s["form"] == "辨认" and not s.get("condition"):
                        raise ValueError("辨认缺 condition")
                    if actions[s["action"]]["scope"] in (
                        "明确排除",
                        "退场",
                        "学习者移出",
                    ):
                        raise ValueError("动作不在训练范围")
                    num = (
                        self.db.execute("select count(*) from slots").fetchone()[0] + 1
                    )
                    self.db.execute(
                        "insert into slots values(?,?,?,?,?)",
                        (
                            f"s{num}",
                            rid,
                            p["key"],
                            s["action"],
                            dump(dict(s, origin=q["origin"])),
                        ),
                    )
        r = dict(
            x, id=rid, state="待交付" if publish else "草稿", version="v" + rid[1:]
        )
        self.update(rid, r)
        return {"round": rid, "version": r["version"], "paper": paper(r)}

    def attempt(self, t):
        row = self.db.execute(
            "select round_id from attempts where seq=?", (int(t.removeprefix("t")),)
        ).fetchone()
        if not row:
            raise ValueError("未知尝试")
        return self.get(row[0], "round")

    def check_publish(self, r):
        allowed = {
            a["id"]
            for a in self.actions()
            if a["scope"] not in ("退场", "学习者移出", "明确排除")
        }
        if any(s["action"] not in allowed for s in self.slots(r["id"])):
            raise ValueError("范围已变化，请重新选题")
        for q in r["questions"]:
            for name in q["images"]:
                if not local(self.root, name).is_file():
                    raise ValueError("缺少配图 " + name)

    def transition(self, cmd, rid, x):
        r = self.get(rid, "round")
        if cmd == "round cancel":
            fields(x, "reason")
            if r["state"] in ("批改中", "已结案", "已撤销"):
                raise ValueError("无法撤销")
            r.update(state="已撤销", reason=x["reason"])
        elif cmd == "round publish":
            choice(r, "state", "草稿")
            self.check_publish(r)
            r["state"] = "待交付"
        else:
            fields(x, "version")
            choice(r, "state", "待交付")
            if r["version"] != x["version"] or any(
                z["state"] in ("已发", "批改中") for z in self.all("round")
            ):
                raise ValueError("版本冲突或已有未结轮次")
            seq = self.db.execute(
                "insert into attempts(round_id) values(?)", (rid,)
            ).lastrowid
            r.update(state="已发", attempt=f"t{seq}", number=seq)
        self.update(rid, r)
        return {
            "round": rid,
            "state": r["state"],
            "attempt": r.get("attempt"),
            "paper": paper(r),
        }

    def sheet(self, r):
        slots = self.slots(r["id"])
        done = {j["slot"] for j in self.current() if j["round"] == r["id"]}
        responses = self.responses(r.get("number"))
        pending = [s for s in slots if s["id"] not in done]
        return {
            "attempt": r.get("attempt"),
            "state": r["state"],
            "responses": responses,
            "awaiting_response": list(
                dict.fromkeys(s["part"] for s in pending if s["part"] not in responses)
            )
            if r.get("attempt")
            else [],
            "awaiting_grade": [s["id"] for s in pending if s["part"] in responses],
            "missing": pending,
        }

    def judge(self, r, j, previous=None, revision_reason=None):
        fields(j, "slot disposition", "role form result causes note score condition")
        choice(j, "disposition", "有效 待复核 未触达 已改阅读 漏出 无效题 排除")
        s = next((s for s in self.slots(r["id"]) if s["id"] == j["slot"]), None)
        if not s:
            raise ValueError("槽位不属于本轮")
        a = self.responses(r["number"]).get(s["part"], {})
        state = a.get("state")
        if "role" in j:
            choice(j, "role", "主 辅")
        if "form" in j:
            choice(j, "form", FORMS)
        if state in ("未触达", "已改阅读") and j["disposition"] != state:
            raise ValueError("未作答处置须与状态一致")
        if j["disposition"] == "待复核" and not state:
            raise ValueError("待复核须先登记答卷")
        if j["disposition"] == "有效":
            if state not in ("已作答", "交白卷"):
                raise ValueError("没有可评分的作答")
            if state == "交白卷":
                j.update(result=FAIL, causes=["归因待查"], note="交白卷")
            choice(j, "result", "独立全对 受提示完成 猜对或有疑 错或部分错")
            if j["result"] == FAIL:
                if not j.get("causes") or not j.get("note"):
                    raise ValueError("错误需 causes 和 note")
                for c in j["causes"]:
                    choice({"cause": c}, "cause", CAUSES)
                j["causes"] = list(dict.fromkeys(j["causes"]))
            elif "causes" in j or j["result"] != "独立全对" and not j.get("note"):
                raise ValueError("检查 causes 或 note")
        elif (
            "result" in j
            or "causes" in j
            or (not j.get("note") and not revision_reason)
            or j["disposition"] == "排除"
            and not previous
            or j["disposition"] in ("未触达", "已改阅读")
            and state != j["disposition"]
        ):
            raise ValueError("非有效处置须与作答一致，初判需 note，且不判正误")
        if (
            previous is None
            and self.db.execute(
                "select 1 from judgements where slot=?", (s["id"],)
            ).fetchone()
        ):
            raise ValueError("已有判读，请用 correct " + s["id"])
        if revision_reason:
            j["revision_reason"] = revision_reason
        self.db.execute(
            "insert into judgements(attempt,slot,previous,body) values(?,?,?,?)",
            (r["number"], s["id"], previous, dump(j)),
        )

    def grade(self, t, x, close):
        fields(x, "", "responses judgements extra")
        if not close and not any(x.values()):
            raise ValueError("缺少作答或判读")
        r = self.attempt(t)
        choice(r, "state", "已发 批改中")
        parts = {s["part"] for s in self.slots(r["id"])}
        for a in x.get("responses", []):
            fields(a, "part state", "answer locator")
            choice(a, "state", "已作答 交白卷 未触达 已改阅读")
            if (
                a["part"] not in parts
                or a["state"] == "已作答"
                and not (a.get("answer") or a.get("locator"))
            ):
                raise ValueError("检查小问与作答")
            if a["state"] != "已作答" and ("answer" in a or "locator" in a):
                raise ValueError("未作答状态不能附加答案")
            if a.get("locator"):
                a["locator"] = self.image(a["locator"])
            self.db.execute(
                "insert into responses values(?,?,?)", (r["number"], a["part"], dump(a))
            )
        for s in x.get("extra", []):
            fields(s, "part action role form reason", "condition")
            choice(s, "role", "主 辅")
            choice(s, "form", FORMS)
            self.get(s["action"], "action")
            original = next(
                (z for z in self.slots(r["id"]) if z["part"] == s["part"]), None
            )
            if not original:
                raise ValueError("无对应小问")
            num = self.db.execute("select count(*) from slots").fetchone()[0] + 1
            self.db.execute(
                "insert into slots values(?,?,?,?,?)",
                (
                    f"s{num}",
                    r["id"],
                    s["part"],
                    s["action"],
                    dump(
                        dict(
                            s,
                            origin=original["origin"],
                            extra=True,
                        )
                    ),
                ),
            )
        for j in x.get("judgements", []):
            self.judge(r, j)
        sheet = self.sheet(r)
        if close and sheet["missing"]:
            raise ValueError("缺少判读 " + dump(sheet["missing"]))
        r["state"] = "已结案" if close else "批改中"
        self.update(r["id"], r)
        return dict(
            self.sheet(r),
            judged=[j["id"] for j in self.current() if j["round"] == r["id"]],
        )

    def answer_revision(self, x, required):
        points = x.get("points")
        if (
            not isinstance(points, list)
            or not points
            or any(not isinstance(p, str) or not p.strip() for p in points)
        ):
            raise ValueError("更正标答需同时提交全新的非空 points")
        check = x.get("check")
        if check is None:
            if required:
                raise ValueError("更正标答需同时提交含 method 和 result 的新 check")
            return None
        fields(check, "method result", "counterexample")
        return check

    def correct(self, x):
        fields(x, "id reason judgement", "answer points check")
        old = next((j for j in self.current() if j["id"] == x["id"]), None)
        if not old:
            raise ValueError("判读已失效或不存在")
        fields(
            x["judgement"],
            "disposition",
            "role form result causes note score condition",
        )
        if not x.get("answer") and ("points" in x or "check" in x):
            raise ValueError("points 和 check 须与顶层 answer 一并提交")
        j = dict(x["judgement"], slot=old["slot"])
        for key in ("role", "form", "condition"):
            if key in old:
                j.setdefault(key, old[key])
        if x.get("answer"):
            r = self.get(old["round"], "round")
            part = next(
                p for q in r["questions"] for p in q["parts"] if p["key"] == old["part"]
            )
            check = self.answer_revision(x, "check" in part["private"])
            answer = {
                "part": old["part"],
                "round": old["round"],
                "answer": x["answer"],
                "points": x["points"],
            }
            if check is not None:
                answer["check"] = check
            self.add("answer", "ans", answer)
            for s in self.slots(old["round"]):
                if s["part"] == old["part"] and s["id"] != old["slot"]:
                    other = next(
                        (z for z in self.current() if z["slot"] == s["id"]), None
                    )
                    if other and other["disposition"] == "有效":
                        self.judge(
                            self.get(old["round"], "round"),
                            {
                                "slot": s["id"],
                                **{
                                    k: other[k]
                                    for k in ("role", "form", "condition")
                                    if k in other
                                },
                                "disposition": "待复核",
                            },
                            int(other["id"][1:]),
                            revision_reason=x["reason"],
                        )
        self.judge(
            self.get(old["round"], "round"),
            j,
            int(old["id"][1:]),
            revision_reason=x["reason"],
        )
        return self.actions()
