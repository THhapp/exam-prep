import json
import re
import sqlite3
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

from exam_prep.db import connect

DOC = Path(__file__).resolve().parents[1] / "docs/field-evaluation.md"


class Workflow(unittest.TestCase):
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
        self.catalog, self.q, self.confirm, self.grade = [
            json.loads(s)
            for s in re.findall(
                r"```json\n(.*?)\n```", DOC.read_text(encoding="utf8"), re.DOTALL
            )
        ]
        self.call("init")
        self.call("material import", {"items": [{"role": "课件", "reference": "课堂"}]})
        self.call("catalog import", self.catalog)

    def send(self):
        out = self.call("round prepare --publish", self.q)
        self.assertNotIn("40 字节", out["paper"])
        self.call("round confirm --round r1", self.confirm)

    def test_document(self):
        self.send()
        self.call("round confirm --round r1", self.confirm, True)
        self.assertEqual(len(self.call("resume")["active"]), 1)
        self.call("round grade --attempt t1 --close", self.grade)
        self.call("round grade --attempt t1 --close", self.grade, True)
        v = self.call("coverage")
        self.assertEqual((v["total"], v["passed"]), (2, 1))
        self.assertEqual(self.call("gaps")[0]["id"], "a2")
        self.assertIn(
            "40 字节", self.call("export --view feedback --attempt t1 --json")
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
                },
            },
        )
        self.assertEqual(len(self.call("stats")["open"]), 2)
        self.call(
            "correct",
            {"id": "j3", "reason": "笔误", "judgement": {"disposition": "排除"}},
        )
        self.assertEqual(self.call("coverage")["tested"], 0)
        self.assertEqual(len(self.call("history")), 4)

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
            "40 字节", self.call("export --view feedback --attempt t1 --json")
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
            "40 字节", self.call("export --view feedback --attempt t1 --json")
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
        self.q["questions"][0]["stem"] += r"设窗口为 \(W\)。"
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
                "answer": "四十字节",
                "judgement": {"disposition": "有效", "result": "独立全对"},
            },
        )
        self.assertIn(
            "四十字节", self.call("export --view feedback --attempt t1 --json")
        )
        self.assertNotIn("四十字节", self.call("round show --round r1 --json"))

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

    def test_page_lifecycle(self):
        page = self.root / "练习.html"
        self.q["questions"][0]["parts"][0]["private"]["points"] = ["UNPUBLISHED"]
        self.send()
        original = page.read_bytes()
        self.assertNotIn(b"UNPUBLISHED", original)
        self.assertNotIn("40 字节", original.decode())
        self.call("round prepare --publish", self.q, True)
        self.call("round prepare", self.q)
        self.call("round grade --attempt t1", self.grade)
        self.assertEqual(original, page.read_bytes())
        self.call("round close --attempt t1")
        self.assertIn("40 字节", page.read_text(encoding="utf8"))
        self.call("round publish --round r2")
        second = page.read_bytes()
        self.assertNotIn("40 字节", second.decode())
        self.call(
            "correct", dict(id="j1", reason="笔误", judgement=dict(disposition="排除"))
        )
        self.assertEqual(second, page.read_bytes())
        self.call("round cancel --round r2", dict(reason="撤销"))
        self.assertIn("本轮已撤销", page.read_text(encoding="utf8"))

    def test_page_recovery(self):
        import os
        from unittest.mock import patch

        self.send()
        page = self.root / "练习.html"
        old = page.read_bytes()
        with patch.dict(os.environ, PREP_PAGE_MAX_BYTES="12"):
            self.call("round grade --attempt t1 --close", self.grade, True)
        self.assertEqual(page.read_bytes(), old)
        self.assertEqual(self.call("resume")["page"], "过期")
        self.assertEqual(self.call("coverage")["passed"], 1)
        for _ in range(2):
            self.call("page rebuild")
        self.assertEqual(len(self.call("history")), 1)
        self.assertEqual(self.call("resume")["page"], "当前")
        page.write_text("manual")
        self.call("page rebuild", error=True)
        self.assertEqual(page.read_text(), "manual")

    def test_offline_content(self):
        from exam_prep.page import rich

        self.assertIn("&lt;script&gt;", rich("<script>alert(1)</script>"))
        self.assertIn("<table>", rich("|A|B|\n|---|---|\n|1|2|"))
        self.assertIn('class="math"', rich(r"\(x^2\)"))
        self.assertNotIn('class="math"', rich(r"`\(x^2\)`"))
