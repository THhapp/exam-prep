import contextlib
import json
import sqlite3
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

from fixtures import example

from exam_prep.db import connect


class CliCase(unittest.TestCase):
    def call(self, args, x=None, error=False):
        cmd = [
            sys.executable,
            "-c",
            "from exam_prep.cli import main; main()",
            "--course-root",
            str(self.root),
        ]
        if x is not None:
            cmd += ["--input", "-"]
        argv = args.split(" --output ")
        p = subprocess.run(
            cmd + argv[0].split() + (["--output", argv[1]] if len(argv) > 1 else []),
            input=json.dumps(x).encode(),
            capture_output=True,
            check=False,
        )
        if error:
            self.assertNotEqual(p.returncode, 0)
            self.assertNotIn(b"Traceback", p.stderr)
            return
        self.assertEqual(p.returncode, 0, p.stderr)
        return json.loads(p.stdout) if p.stdout.strip() else None

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.path = self.root / "_agent/prep/prep.db"
        self.catalog, self.q, self.confirm, self.grade = example()
        self.solution = self.q["questions"][0]["parts"][0]["private"]["answer"]
        self.call("init")
        self.call("material import", {"items": [{"role": "课件", "reference": "课堂"}]})
        self.call("catalog import", self.catalog)

    def send(self):
        out = self.call("round prepare --publish", self.q)
        self.assertNotIn(self.solution, out["paper"])
        self.call("round confirm --round r1", self.confirm)


class Workflow(CliCase):
    def test_documented_flow(self):
        import re

        doc = Path(__file__).resolve().parents[1] / "docs/cli.md"
        section = (
            doc.read_text(encoding="utf8")
            .split("## 合成流程")[1]
            .split('<a id="page">')[0]
        )
        steps = re.findall(r"`prep ([^`]+)`\s+```json\n(.*?)\n```", section, re.S)
        self.assertEqual(len(steps), 5)
        self.root = self.root / "example"
        self.call("init")
        for cmd, payload in steps:
            self.call(cmd, json.loads(payload))
        self.assertEqual(self.call("coverage")["passed"], 1)

    def test_workflow(self):
        self.send()
        self.call("round confirm --round r1", self.confirm, True)
        self.assertEqual(len(self.call("resume")["active"]), 1)
        self.call("round grade --attempt t1 --close", self.grade)
        self.call("round grade --attempt t1 --close", self.grade, True)
        v = self.call("coverage")
        self.assertEqual((v["total"], v["passed"]), (2, 1))
        self.assertEqual(self.call("gaps")[0]["id"], "a2")
        self.assertIn(
            self.solution, self.call("export --view feedback --attempt t1 --json")
        )
        self.call("course finish", {"reason": "完成"})
        self.call("plan set", {"plan": "x"}, True)

    def test_partial(self):
        part = self.q["questions"][0]["parts"][0]
        part["slots"].append({"action": "a2", "role": "主", "form": "应用"})
        self.send()
        self.call("round grade --attempt t1 --close", self.grade, True)
        self.assertEqual(len(self.call("round sheet --attempt t1")["missing"]), 2)
        self.call("round grade --attempt t1", self.grade)
        self.assertEqual(len(self.call("resume")["active"][0]["missing"]), 1)
        self.call(
            "round grade --attempt t1 --close",
            {"judgements": [{"slot": "s2", "disposition": "漏出", "note": "未要求"}]},
        )
        self.assertEqual(self.call("coverage")["tested"], 1)

    def test_correct(self):
        self.send()
        self.call("round grade --attempt t1 --close", self.grade)
        self.call(
            "correct",
            {"id": "j1", "reason": "争议", "judgement": {"disposition": "待复核"}},
        )
        h = self.call("history")[-1]
        self.assertEqual(h["revision_reason"], "争议")
        self.assertFalse(h.get("note"))
        self.assertEqual(len(self.call("review list")), 1)
        self.call(
            "review resolve",
            {
                "id": "j2",
                "reason": "错算",
                "judgement": {
                    "disposition": "有效",
                    "result": "错或部分错",
                    "causes": ["概念遗忘", "原理误区"],
                    "note": "复核评语",
                },
            },
        )
        h = self.call("history")[-1]
        self.assertEqual(h["revision_reason"], "错算")
        self.assertEqual(h["note"], "复核评语")
        feedback = self.call("export --view feedback --attempt t1 --json")
        html = (self.root / "练习.html").read_text(encoding="utf8")
        for output in (feedback, html):
            self.assertNotIn("错算", output)
            self.assertIn("复核评语", output)
        self.assertEqual(len(self.call("stats")["open"]), 2)
        self.call(
            "correct",
            {"id": "j3", "reason": "笔误", "judgement": {"disposition": "排除"}},
        )
        self.assertEqual(self.call("coverage")["tested"], 0)
        self.assertEqual(len(self.call("history")), 4)

    def test_revision_reason_stays_internal(self):
        self.send()
        self.call("round grade --attempt t1 --close", self.grade)
        self.call(
            "correct",
            {
                "id": "j1",
                "reason": "INTERNAL_REASON",
                "judgement": {
                    "disposition": "有效",
                    "result": "错或部分错",
                    "causes": ["计算与审题失误"],
                    "note": "PUBLIC_NOTE",
                },
            },
        )
        h = self.call("history")[-1]
        self.assertEqual(h["revision_reason"], "INTERNAL_REASON")
        self.assertEqual(h["note"], "PUBLIC_NOTE")
        for output in (
            self.call("export --view feedback --attempt t1 --json"),
            (self.root / "练习.html").read_text(encoding="utf8"),
        ):
            self.assertNotIn("INTERNAL_REASON", output)
            self.assertIn("PUBLIC_NOTE", output)
        self.call(
            "correct",
            {
                "id": "j2",
                "reason": "INTERNAL_NO_NOTE",
                "judgement": {
                    "disposition": "有效",
                    "result": "错或部分错",
                    "causes": ["计算与审题失误"],
                },
            },
            True,
        )
        self.assertEqual(self.call("history")[-1]["revision_reason"], "INTERNAL_REASON")
        self.call(
            "correct",
            {
                "id": "j2",
                "reason": "INTERNAL_RECHECK",
                "judgement": {"disposition": "有效", "result": "独立全对"},
            },
        )
        h = self.call("history")[-1]
        self.assertEqual(h["revision_reason"], "INTERNAL_RECHECK")
        self.assertFalse(h.get("note"))
        feedback = self.call("export --view feedback --attempt t1 --json")
        self.assertNotIn("INTERNAL_RECHECK", feedback)
        self.assertIn("独立全对", feedback)

    def test_scope(self):
        d = {"mode": "移出", "target": "a1", "reason": "明确指令"}
        self.assertEqual(self.call("directive add --preview", d)["after"], 1)
        self.assertEqual(self.call("coverage")["total"], 2)
        self.call("directive add", d)
        self.assertEqual(self.call("coverage")["total"], 1)
        self.call("directive revoke", {"id": "d1", "reason": "恢复"})
        self.assertEqual(self.call("coverage")["total"], 2)
        self.call(
            "material import", {"items": [{"role": "课件", "path": "../x"}]}, True
        )

    def test_old(self):
        self.call("init", error=True)
        with self.assertRaises(sqlite3.OperationalError):
            connect(self.root / "missing.db")
        self.assertFalse((self.root / "missing.db").exists())
        old = self.root / "old.db"
        old.touch()
        with self.assertRaises(ValueError):
            connect(old)
        self.assertEqual(old.stat().st_size, 0)

    def test_assets(self):
        (self.root / "figure.png").write_bytes(
            bytes.fromhex(
                "89504e470d0a1a0a0000000d4948445200000001000000010804000000b51c0c020000000b4944415478da6364f80f00010501012718e3660000000049454e44ae426082"
            )
        )
        self.q["questions"][0]["images"] = ["figure.png"]
        self.send()
        self.call(
            "export --view paper --round r1 --output " + str(self.root / "out.md")
        )
        self.assertTrue(list((self.root / "out.assets").glob("*.png")))
        self.call(
            "export --view paper --round r1 --output " + str(self.root / "out.md"),
            error=True,
        )

    def test_split(self):
        self.send()
        self.call("round grade --attempt t1 --close", self.grade)
        sub = self.catalog["topics"][0]["actions"][0]
        self.call("catalog revise", {"action": "a1", "reason": "细分", "split": [sub]})
        self.assertEqual(self.call("coverage")["passed"], 0)
        self.call("catalog link", {"id": "j1", "action": "a3", "reason": "原答完整"})
        self.assertEqual(self.call("coverage")["passed"], 1)
        self.call(
            "correct",
            {"id": "j1", "reason": "误判", "judgement": {"disposition": "排除"}},
        )
        self.assertEqual(self.call("coverage")["passed"], 0)

    def test_blank(self):
        self.send()
        self.call(
            "attempt receive --attempt t1",
            {"responses": [{"part": "p1", "state": "交白卷"}]},
        )
        self.call(
            "round grade --attempt t1 --close",
            {"judgements": [{"slot": "s1", "disposition": "有效"}]},
        )
        self.assertTrue(self.call("inspect --action a1")["actions"][0]["gap"])

    def test_unreached(self):
        self.send()
        self.call(
            "round grade --attempt t1 --close",
            {
                "responses": [{"part": "p1", "state": "未触达"}],
                "judgements": [{"slot": "s1", "disposition": "未触达", "note": "停止"}],
            },
        )
        self.assertEqual(self.call("coverage")["tested"], 0)
        self.assertNotIn(
            self.solution, self.call("export --view feedback --attempt t1 --json")
        )

    def test_replay(self):
        self.send()
        self.call("round grade --attempt t1 --close", self.grade)
        self.q["redo"] = "r1"
        self.call("round prepare --publish", self.q)
        self.call("round confirm --round r2", {"version": "v2"})
        self.grade["judgements"] = [
            {
                "slot": "s2",
                "disposition": "有效",
                "result": "错或部分错",
                "causes": ["概念遗忘"],
                "note": "端点",
            }
        ]
        self.call("round grade --attempt t2 --close", self.grade)
        self.call(
            "correct",
            {"id": "j1", "reason": "旧题存疑", "judgement": {"disposition": "待复核"}},
        )
        self.assertTrue(self.call("inspect --action a1")["actions"][0]["gap"])

    def test_scope_change_before_publish(self):
        self.call("round prepare", self.q)
        self.call(
            "claim import",
            {
                "items": [
                    {
                        "target": "a1",
                        "source": "口述",
                        "basis": "当期明示",
                        "rule": "明确排除",
                    }
                ]
            },
        )
        self.call("round publish --round r1", error=True)
        self.call("round cancel --round r1", {"reason": "排除"})
        self.assertEqual(self.call("resume")["active"], [])

    def test_missing_check(self):
        del self.q["questions"][0]["parts"][0]["private"]["check"]
        self.call("round prepare --publish", self.q, True)
        self.assertEqual(self.call("round list"), [])

    def test_duplicate_prompt_number(self):
        q = self.q["questions"][0]
        q["parts"][0]["prompt"] = "(1) 计算区间内整数个数？"
        self.call("round prepare --publish", self.q, True)
        self.assertEqual(self.call("round list"), [])
        q["parts"][0]["prompt"] = "（2）计算区间内整数个数？"
        self.call("round prepare --publish", self.q, True)
        q["parts"][0]["prompt"] = "计算区间内整数个数？"
        self.send()

    def test_duplicate_prompt_number_multipart(self):
        import copy

        q = self.q["questions"][0]
        q["parts"].append(dict(copy.deepcopy(q["parts"][0]), key="p2"))
        q["parts"][1]["prompt"] = "（2）说明第二个小问的理由。"
        self.call("round prepare --publish", self.q, True)
        q["parts"][1]["prompt"] = "说明第二个小问的理由。"
        self.send()

    def test_prompt_number_lookalikes(self):
        q = self.q["questions"][0]
        prompts = [
            "(2, 3) 内的整数个数。",
            "(1) $x^2$ 的系数。",
            "(1) `total` 的值。",
            "```\n(1) total = 2\n```",
            "(1) 中的常数项。",
            "(1) 正确 (2) 错误",
            "原文：（1）区间内有几个整数？",
        ]
        for prompt in prompts:
            q["parts"][0]["prompt"] = prompt
            self.call("round prepare", self.q)
        self.assertEqual(len(self.call("round list")), len(prompts))

    def test_clues(self):
        self.call(
            "clue import",
            {"items": [{"action": "a1", "source": "自评", "text": "疑问"}]},
        )
        self.send()
        self.call("round grade --attempt t1 --close", self.grade)
        self.assertTrue(self.call("clue list")[0]["resolved"])
        self.call(
            "correct",
            {"id": "j1", "reason": "误判", "judgement": {"disposition": "排除"}},
        )
        self.assertFalse(self.call("clue list")[0]["resolved"])

    def test_candidate(self):
        del self.catalog["source"]
        self.call("catalog import", self.catalog)
        self.assertEqual(self.call("coverage")["total"], 2)
        self.assertEqual(len(self.call("check")["unmapped"]), 2)

    def test_multi_part(self):
        import copy

        q = self.q["questions"][0]
        q["parts"].append(dict(copy.deepcopy(q["parts"][0]), key="p2"))
        self.send()
        self.call("round grade --attempt t1", self.grade)
        self.assertNotIn(
            self.solution, self.call("export --view feedback --attempt t1 --json")
        )
        self.call(
            "round grade --attempt t1 --close",
            {
                "responses": [{"part": "p2", "state": "已作答", "answer": "40"}],
                "judgements": [{"slot": "s2", "disposition": "待复核", "note": "笔迹"}],
            },
        )
        self.assertEqual(len(self.call("review list")), 1)

    def test_pending_feedback_hides_notes(self):
        self.send()
        self.grade["judgements"] = [
            {"slot": "s1", "disposition": "待复核", "note": "PRIVATE_REVIEW"}
        ]
        self.call("round grade --attempt t1 --close", self.grade)
        markdown = self.call("export --view feedback --attempt t1 --json")
        html = (self.root / "练习.html").read_text(encoding="utf8")
        for output in (markdown, html):
            self.assertNotIn("PRIVATE_REVIEW", output)
            self.assertIn("待复核", output)
        self.assertEqual(self.call("review list")[0]["note"], "PRIVATE_REVIEW")

    def test_offline_formula_resources(self):
        self.q["questions"][0]["stem"] += r"设变量为 \(W\)。"
        self.send()
        html = (self.root / "练习.html").read_text(encoding="utf8")
        self.assertIn("katex.render", html)
        self.assertIn("Khan Academy", html)
        self.assertNotIn("<script src=", html)

    def test_offline(self):
        self.q["questions"][0]["stem"] = "查 [外部图片](https://example.org/x)"
        self.call("round prepare --publish", self.q, True)
        self.q["questions"][0]["stem"] = "示例地址 https://example.org/x 的路径是什么？"
        self.send()

    def test_changed_answer(self):
        self.send()
        self.call("round grade --attempt t1 --close", self.grade)
        self.call(
            "correct",
            {
                "id": "j1",
                "reason": "更正表述",
                "answer": "共五项",
                "points": ["写出五项"],
                "check": {"method": "逐项列出", "result": "1、2、3、4、5"},
                "judgement": {"disposition": "有效", "result": "独立全对"},
            },
        )
        self.assertIn("共五项", self.call("export --view feedback --attempt t1 --json"))
        part = self.call("round show --round r1 --internal")["questions"][0]["parts"][0]
        self.assertEqual(part["private"]["answer"], "共五项")
        self.assertEqual(part["private"]["points"], ["写出五项"])
        self.assertEqual(
            part["private"]["check"],
            {"method": "逐项列出", "result": "1、2、3、4、5"},
        )

    def test_answer_revision_requires_complete_replacement(self):
        self.send()
        self.call("round grade --attempt t1 --close", self.grade)
        base = {
            "id": "j1",
            "reason": "标答修订",
            "answer": "六个",
            "judgement": {"disposition": "有效", "result": "独立全对"},
        }
        for extra in (
            {},
            {"points": []},
            {"points": ["六"]},
            {"points": ["六"], "check": {"method": "枚举"}},
            {"points": ["六"], "check": {"method": "枚举", "result": ""}},
        ):
            self.call("correct", dict(base, **extra), True)
        self.call(
            "correct",
            {
                "id": "j1",
                "reason": "误改",
                "points": ["六"],
                "check": {"method": "枚举", "result": "1~6"},
                "judgement": {"disposition": "排除"},
            },
            True,
        )
        self.assertEqual(self.call("history")[-1]["disposition"], "有效")
        self.assertEqual(self.call("coverage")["passed"], 1)

    def test_answer_revision_without_check(self):
        part = self.q["questions"][0]["parts"][0]
        part["slots"][0]["form"] = "回忆"
        del part["private"]["check"]
        self.send()
        self.call("round grade --attempt t1 --close", self.grade)
        base = {
            "id": "j1",
            "reason": "标答修订",
            "answer": "六个",
            "judgement": {"disposition": "有效", "result": "独立全对"},
        }
        self.call("correct", dict(base, points=["六"], check={}), True)
        self.call("correct", dict(base, points=["六"]))
        part = self.call("round show --round r1 --internal")["questions"][0]["parts"][0]
        self.assertEqual(part["private"]["points"], ["六"])
        self.assertNotIn("check", part["private"])

    def test_old_answer_revision_drops_points_and_check(self):
        self.send()
        self.call("round grade --attempt t1 --close", self.grade)
        body = {
            "part": "p1",
            "round": "r1",
            "answer": "旧版答案",
            "reason": "旧记录",
        }
        with contextlib.closing(sqlite3.connect(self.path)) as db:
            db.execute(
                "insert into records(id,kind,body) values(?,?,?)",
                ("ans1", "answer", json.dumps(body, ensure_ascii=False)),
            )
            db.commit()
        part = self.call("round show --round r1 --internal")["questions"][0]["parts"][0]
        self.assertEqual(part["private"]["answer"], "旧版答案")
        self.assertNotIn("points", part["private"])
        self.assertNotIn("check", part["private"])

    def test_historical_extra(self):
        self.send()
        self.call(
            "round grade --attempt t1",
            {
                "extra": [
                    {
                        "action": "a2",
                        "role": "辅",
                        "form": "回忆",
                        "part": "p1",
                        "reason": "学生额外说明",
                    }
                ]
            },
        )
        self.assertEqual(len(self.call("round sheet --attempt t1")["missing"]), 2)

    def test_reject_wrong_reference(self):
        self.send()
        self.grade["judgements"][0]["slot"] = "s99"
        self.call("round grade --attempt t1 --close", self.grade, True)
        self.assertFalse(self.call("round sheet --attempt t1")["responses"])

    def test_raw_protected(self):
        (self.root / "raw").mkdir()
        self.call("export --output " + str(self.root / "raw/new.md"), error=True)
        self.assertFalse((self.root / "raw/new.md").exists())

    def test_ambiguous_target(self):
        self.catalog["chapter"] = "乙"
        self.call("catalog import", self.catalog)
        for chapter in ["甲", "乙"]:
            self.assertEqual(
                self.call("coverage --chapter " + chapter + " --topic 基础")["total"], 2
            )
        self.assertEqual(self.call("coverage --topic 不存在")["total"], 0)
        order = dict(target="基础", mode="暂停", reason="指定章节")
        self.call("directive add", order, True)
        claim = dict(target="基础", rule="了解", basis="当期明示", source="大纲")
        self.call("claim import", dict(items=[claim]), True)
        order["target"] = dict(chapter="甲", topic="基础")
        self.call("directive add", order)
        self.assertEqual(
            [a["paused"] for a in self.call("gaps")], [True, True, False, False]
        )
        claim["target"] = dict(chapter="乙", topic="基础")
        self.call("claim import", dict(items=[claim]))
        self.assertEqual(self.call("coverage --chapter 甲")["total"], 2)
        self.assertEqual(self.call("coverage --chapter 乙")["total"], 0)

    def test_partial_visibility(self):
        self.q["questions"][0]["parts"][0]["slots"].append(
            dict(action="a2", form="回忆", role="主")
        )
        self.send()
        self.grade["judgements"][0]["note"] = "PRIVATE_NOTE"
        self.call("round grade --attempt t1", self.grade)
        cmd = "export --view feedback --attempt t1 --json"
        for key in [self.solution, "PRIVATE_NOTE"]:
            self.assertNotIn(key, self.call(cmd))
        self.call(
            "round grade --attempt t1 --close",
            dict(judgements=[dict(slot="s2", disposition="待复核", note="不清楚")]),
        )
        self.call(cmd + " --action a1", error=True)
        for out in [
            self.call(cmd),
            (self.root / "练习.html").read_text(encoding="utf8"),
        ]:
            self.assertNotIn(self.solution, out)
            self.assertNotIn("PRIVATE_NOTE", out)

    def test_correction_preserves_observed_attributes(self):
        self.send()
        self.grade["judgements"][0].update(role="辅", form="辨认", condition="只有左端")
        self.call("round grade --attempt t1 --close", self.grade)
        self.call(
            "correct",
            dict(
                id="j1",
                reason="只改备注",
                judgement=dict(disposition="有效", result="独立全对"),
            ),
        )
        self.assertEqual(self.call("coverage")["passed"], 0)
        j = self.call("history")[-1]
        self.assertEqual(
            (j["role"], j["form"], j["condition"]), ("辅", "辨认", "只有左端")
        )

    def test_answer_revision_review(self):
        self.q["questions"][0]["parts"][0]["slots"].append(
            dict(action="a2", form="回忆", role="主")
        )
        self.send()
        self.grade["judgements"].append(
            dict(
                slot="s2",
                disposition="有效",
                result="独立全对",
                role="辅",
                form="辨认",
                condition="例外",
            )
        )
        self.call("round grade --attempt t1 --close", self.grade)
        self.call(
            "correct",
            dict(
                id="j1",
                reason="标答修订",
                answer="五个",
                points=["写出五项"],
                check={"method": "枚举", "result": "1,2,3,4,5"},
                judgement=dict(disposition="有效", result="独立全对"),
            ),
        )
        j = self.call("review list")[0]
        self.assertEqual((j["role"], j["form"], j["condition"]), ("辅", "辨认", "例外"))
        self.call(
            "review resolve",
            dict(
                id=j["id"],
                reason="已核对",
                judgement=dict(disposition="有效", result="独立全对"),
            ),
        )
        self.assertEqual(self.call("coverage")["passed"], 1)

    def test_review_resolve_revises_answer(self):
        self.send()
        self.call("round grade --attempt t1 --close", self.grade)
        self.call(
            "correct",
            {"id": "j1", "reason": "争议", "judgement": {"disposition": "待复核"}},
        )
        self.call(
            "review resolve",
            {
                "id": "j2",
                "reason": "核对标答",
                "answer": "共五项",
                "points": ["含两端"],
                "check": {"method": "重算", "result": "2、3、4、5、6"},
                "judgement": {"disposition": "有效", "result": "独立全对"},
            },
        )
        self.assertEqual(self.call("review list"), [])
        self.assertEqual(self.call("coverage")["passed"], 1)
        part = self.call("round show --round r1 --internal")["questions"][0]["parts"][0]
        self.assertEqual(part["private"]["answer"], "共五项")
        self.assertEqual(part["private"]["points"], ["含两端"])
        self.assertEqual(
            part["private"]["check"], {"method": "重算", "result": "2、3、4、5、6"}
        )

    def test_recognition_identity(self):
        self.call("catalog revise", dict(action="a1", reason="考查辨认", target="辨认"))
        q = self.q["questions"][0]
        p = q["parts"][0]
        p.update(
            prompt="选出属于该区间的全部数：1、2、6、7",
            private=dict(answer="2、6", points=["两端"]),
        )
        self.grade["responses"][0]["answer"] = "2、6"
        for n in range(1, 4):
            if n == 3:
                q["stem"] = "闭区间 [2,7]。"
                p["private"]["answer"] = "2、6、7"
                self.grade["responses"][0]["answer"] = "2、6、7"
            p["slots"][0].update(form="辨认", condition=str(n))
            q["origin"] = "题" + str(n)
            self.call("round prepare --publish", self.q)
            self.call(f"round confirm --round r{n}", dict(version=f"v{n}"))
            self.grade["judgements"][0]["slot"] = f"s{n}"
            self.call(f"round grade --attempt t{n} --close", self.grade)
            self.assertEqual(self.call("coverage")["passed"], int(n == 3))

    def test_resume_separates_drafts_and_replies(self):
        self.send()
        self.call("round prepare", self.q)
        r = self.call("resume")
        self.assertEqual((r["occupied"], r["latest"]), ("r1", "r2"))
        self.assertEqual(r["active"][0]["awaiting_response"], ["p1"])
        self.call(
            "attempt receive --attempt t1", dict(responses=self.grade["responses"])
        )
        self.assertEqual(
            self.call("round sheet --attempt t1")["awaiting_grade"], ["s1"]
        )

    def test_open_answer_multiple_valid_solutions(self):
        q = self.q["questions"][0]
        q["stem"] = "构造两个和为 8 的正整数。"
        q["parts"][0].update(
            prompt="给出任一组，并说明理由。",
            private=dict(
                answer="例如 3 和 5，满足条件即可。",
                points=["正整数", "和为8"],
                check=dict(method="约束核对", result="3+5=8"),
            ),
        )
        self.grade["responses"][0]["answer"] = "2 和 6，2+6=8"
        self.send()
        self.call("round grade --attempt t1 --close", self.grade)
        self.assertEqual(self.call("coverage")["passed"], 1)
        self.assertIn("2 和 6", self.call("export --view feedback --attempt t1 --json"))
