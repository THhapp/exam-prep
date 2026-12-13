from test_cli import CliCase


class Pages(CliCase):
    def test_page_lifecycle(self):
        page = self.root / "练习.html"
        self.q["questions"][0]["parts"][0]["private"]["points"] = ["UNPUBLISHED"]
        self.send()
        original = page.read_bytes()
        self.assertNotIn(b"UNPUBLISHED", original)
        self.assertNotIn(self.solution, original.decode())
        self.call("round prepare --publish", self.q, True)
        self.call("round prepare", self.q)
        self.call("round grade --attempt t1", self.grade)
        self.assertEqual(original, page.read_bytes())
        self.call("round close --attempt t1")
        self.assertIn(self.solution, page.read_text(encoding="utf8"))
        self.call("round publish --round r2")
        second = page.read_bytes()
        self.assertNotIn(self.solution, second.decode())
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
