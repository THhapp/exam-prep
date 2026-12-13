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
        self.assertIn("<pre>x &lt; y</pre>", rich("```\nx < y\n```"))
        self.assertIn('class="math"', rich(r"\(x^2\)"))
        self.assertNotIn('class="math"', rich(r"`\(x^2\)`"))

    def test_dense_tables(self):
        from exam_prep.page import rich

        html = rich("R：\n\n|a|b|\n|---|---|\n|1|2|\n\nS：\n|a|b|\n|---|---|\n|3|4|")
        self.assertEqual(html.count('class="tables"'), 1)
        self.assertEqual(html.count("<table>"), 2)
        self.assertIn('<div class="cap">R：</div>', html)
        self.assertIn('<div class="cap">S：</div>', html)
        self.assertLess(html.index("R："), html.index("S："))
        self.assertNotIn('<div class="text"></div>', html)

        single = rich("|A|B|\n|---|---|\n|1|2|")
        self.assertIn('<div class="wide"><table>', single)
        self.assertNotIn('class="tables"', single)

        unlabeled = rich("|A|B|\n|---|---|\n|1|2|\n\n|C|D|\n|---|---|\n|3|4|")
        self.assertEqual(unlabeled.count("<table>"), 2)
        self.assertIn('class="tables"', unlabeled)

        spaced = rich("前文\n\n\n\n后文")
        self.assertIn("前文", spaced)
        self.assertIn("后文", spaced)
        self.assertNotIn("\n\n\n", spaced)

    def test_page_dense_layout(self):
        q = self.q["questions"][0]
        q["parts"].append(
            dict(
                key="p2",
                prompt="R：\n\n|集合|元素|\n|---|---|\n|R|2|\n\nS：\n\n|集合|元素|\n|---|---|\n|S|3|",
                slots=[dict(action="a2", role="主", form="回忆")],
                private=dict(answer="两端都包含", points=["规则"]),
            )
        )
        self.send()
        page = (self.root / "练习.html").read_text(encoding="utf8")
        self.assertIn('<a class="sub" href="#q1p1">1.1</a>', page)
        self.assertIn('<a class="sub" href="#q1p2">1.2</a>', page)
        self.assertIn('<section id="q1p2" class="part"><b>（2）</b>', page)
        self.assertIn('class="tables"', page)
        self.assertEqual(page.count("<table>"), 2)

    def test_action_parts_flow(self):
        q = self.q["questions"][0]
        q["parts"].append(
            dict(
                key="p2",
                prompt="闭区间 [2,5] 内有几个整数？",
                slots=[dict(action="a1", role="主", form="应用")],
                private=dict(
                    answer="4 个整数",
                    points=["含两端"],
                    check=dict(method="枚举", result="2,3,4,5"),
                ),
            )
        )
        draft = self.call("round prepare", self.q)
        self.assertFalse((self.root / "练习.html").exists())
        published = self.call("round publish --round r1")
        self.assertEqual(
            (published["state"], published["version"]), ("待交付", draft["version"])
        )
        self.call("round confirm --round r1", dict(version=published["version"]))
        self.call(
            "attempt receive --attempt t1",
            dict(responses=[self.grade["responses"][0]]),
        )
        self.assertEqual(
            self.call("round sheet --attempt t1")["awaiting_response"], ["p2"]
        )
        feedback = "export --view feedback --attempt t1 --json"
        self.assertNotIn(self.solution, self.call(feedback))
        self.call(
            "attempt receive --attempt t1",
            dict(responses=[dict(part="p2", state="已作答", answer="3")]),
        )
        self.call("round grade --attempt t1", dict(judgements=self.grade["judgements"]))
        self.call("page rebuild")
        page = (self.root / "练习.html").read_text(encoding="utf8")
        self.assertNotIn(self.solution, page)
        self.call(
            "round grade --attempt t1 --close",
            dict(
                judgements=[
                    dict(
                        slot="s2",
                        disposition="有效",
                        result="错或部分错",
                        causes=["计算与审题失误"],
                        note="漏掉端点",
                    )
                ]
            ),
        )
        page = (self.root / "练习.html").read_text(encoding="utf8")
        self.assertIn(self.solution, page)
        v = self.call("coverage")
        self.assertEqual((v["total"], v["tested"], v["passed"]), (2, 1, 0))
