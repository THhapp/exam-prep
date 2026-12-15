"""T14, T19-T23: offline inline HTML rendering contract."""
from __future__ import annotations

import re
import shutil

try:
    from .helpers import (
        PREP_SCRIPT, PrepTestCase, norm_id, point_spec, pt_ref, part, question, paper, simple_paper,
        res, gpart, write_bytes, unique_png_bytes, unique_jpg_bytes, parse_html,
        html_text, find_part_section, find_by_id, css_text, script_texts, all_scripts_text,
        decoded_images, find_meta_csp, iter_css_rules,
        contains_marker,
    )
except ImportError:
    from helpers import (
        PREP_SCRIPT, PrepTestCase, norm_id, point_spec, pt_ref, part, question, paper, simple_paper,
        res, gpart, write_bytes, unique_png_bytes, unique_jpg_bytes, parse_html,
        html_text, find_part_section, find_by_id, css_text, script_texts, all_scripts_text,
        decoded_images, find_meta_csp, iter_css_rules,
        contains_marker,
    )


def _math_nodes(node):
    return [n for n in node.descendants() if n.has_class("math")]


def _print_rules(css):
    return [(sel, decl) for media, sel, decl in iter_css_rules(css) if "print" in media.lower()]


def _has_display_none(decl):
    return bool(re.search(r"display\s*:\s*none", decl))


def _has_non_none_display(decl):
    return bool(re.search(r"display\s*:\s*(?!none\b)[a-zA-Z-]+", decl))


class HtmlTests(PrepTestCase):

    # ------------------------------------------------------------------
    # T14
    # ------------------------------------------------------------------
    def test_T14_regrade_history_while_new_round_pending(self):
        """T14: regrading r1 while r2 is 待批改 updates views/r1.html only; root stays r2 paper."""
        c = self.new_course("t14")
        [pid] = self.add_points([point_spec("历史回看考点", weight=2)], course=c)
        r1, _, _ = self.draft_and_publish(simple_paper("T14 第1轮 R1", [
            part("q1.1", [pt_ref(pid, main=True)], prompt="R1 小问", answer="R1_STD_ANSWER", rubric="R1_RUBRIC"),
        ]), course=c)
        self.grade(r1, [gpart("q1.1", [res(pid, "有错", ["方法"])],
                              answer_text="R1_USER_ANSWER", analysis_md="R1_INITIAL_ANALYSIS")], course=c)
        view1 = self.view_page(r1, c)
        self.assertTrue(view1.is_file())
        self.assertIn("R1_INITIAL_ANALYSIS", html_text(view1))

        r2_payload = simple_paper("T14 第2轮 R2", [
            part("q1.1", [pt_ref(pid, main=True)], prompt="R2_PENDING_PROMPT",
                 answer="R2_PENDING_SENTINEL_ANS", rubric="R2_PENDING_SENTINEL_RUB"),
        ], stem="R2_PENDING_STEM")
        r2, _, _ = self.draft_and_publish(r2_payload, course=c)
        root = self.root_page(c)
        root_before = root.read_bytes()
        root_text = root.read_text(encoding="utf-8")
        self.assertIn("T14 第2轮 R2", root_text)
        self.assertIn("R2_PENDING_PROMPT", root_text)
        self.assertNotIn("R2_PENDING_SENTINEL_ANS", root_text)

        view1_before = view1.read_bytes()
        resp = self.grade(r1, [gpart("q1.1", [res(pid, "粗心", ["计算"])],
                                     answer_text="R1_USER_ANSWER",
                                     analysis_md="R1_REGRADE_MARKER_ZETA")], course=c)
        self.assertFalse(resp.get("root_updated"), "root_updated must be false when regrading history")
        self.assertEqual(str(resp.get("view_page", "")).replace("\\", "/"),
                         f"_agent/prep/views/r{r1}.html")

        view1_after = view1.read_text(encoding="utf-8")
        self.assertNotEqual(view1.read_bytes(), view1_before, "views/r1.html must be regenerated")
        self.assertIn("R1_REGRADE_MARKER_ZETA", view1_after)
        self.assertIn("R1_USER_ANSWER", view1_after)
        self.assertIn("R1_STD_ANSWER", view1_after)
        self.assertIn("粗心", view1_after)
        self.assertIn("错因：计算", view1_after)

        self.assertEqual(root.read_bytes(), root_before,
                         "root 练习.html must remain byte-identical while r2 is 待批改")
        root_after = root.read_text(encoding="utf-8")
        self.assertIn("T14 第2轮 R2", root_after)
        self.assertIn("R2_PENDING_PROMPT", root_after)
        self.assertNotIn("R1_REGRADE_MARKER_ZETA", root_after)
        self.assertNotIn("R2_PENDING_SENTINEL_ANS", root_after)

    # ------------------------------------------------------------------
    # T19
    # ------------------------------------------------------------------
    def test_T19_precise_rich_text_math_dom_counts(self):
        """T19: exact .math / <code> / <strong> / plain-text counts and zero <script> injection."""
        c = self.new_course("t19")
        [pid] = self.add_points([point_spec("渲染定量考点", weight=2)], course=c)
        prompts = {
            "q1.1": "$100 和 $200",
            "q1.2": "$100$",
            "q1.3": "$2^8$ 与 \\$5",
            "q1.4": "`$HOME` 和 `$$a$$`",
            "q1.5": "**$x$** 与 $x**2$",
            "q1.6": "<script>alert(1)</script>",
        }
        parts_payload = [
            part(k, [pt_ref(pid, main=True)], prompt=v,
                 answer="ANS_" + k, rubric="RUB_" + k)
            for k, v in prompts.items()
        ]
        payload = simple_paper("T19 渲染轮", parts_payload, stem="共用题干无公式")
        rid, _, _ = self.draft_and_publish(payload, course=c)
        root = self.root_page(c)
        paper_raw = root.read_text(encoding="utf-8")
        paper_dom = parse_html(paper_raw)

        grade_parts = [
            gpart(k, [res(pid, "全对")], answer_text="USER_" + k, analysis_md="ANALYSIS_" + k)
            for k in prompts
        ]
        self.grade(rid, grade_parts, course=c)
        review_raw = self.view_page(rid, c).read_text(encoding="utf-8")
        review_dom = parse_html(review_raw)
        root_review_raw = root.read_text(encoding="utf-8")
        root_review_dom = parse_html(root_review_raw)

        def check_cases(dom, raw, label):
            # ① $100 和 $200 -> 0 formulas
            s1 = find_part_section(dom, "q1.1")
            self.assertEqual(len(_math_nodes(s1)), 0, f"{label}: case1 must have 0 math")
            self.assertIn("$100 和 $200", s1.visible_text(), f"{label}: case1 literal text")

            # ② $100$ -> 1 formula, text 100
            s2 = find_part_section(dom, "q1.2")
            m2 = _math_nodes(s2)
            self.assertEqual(len(m2), 1, f"{label}: case2 must have 1 math")
            self.assertEqual(m2[0].text().strip(), "100", f"{label}: case2 math text")

            # ③ $2^8$ 与 \$5 -> 1 formula + literal $5
            s3 = find_part_section(dom, "q1.3")
            m3 = _math_nodes(s3)
            self.assertEqual(len(m3), 1, f"{label}: case3 must have 1 math")
            self.assertEqual(m3[0].text().strip(), "2^8", f"{label}: case3 math text")
            t3 = s3.visible_text()
            self.assertIn("$5", t3, f"{label}: case3 escaped dollar must display as $5")
            self.assertNotIn("\\$5", t3, f"{label}: case3 backslash must be consumed")

            # ④ `$HOME` 和 `$$a$$` -> 0 formulas, 2 <code>
            s4 = find_part_section(dom, "q1.4")
            self.assertEqual(len(_math_nodes(s4)), 0, f"{label}: case4 must have 0 math")
            codes = s4.find_all(tag="code")
            self.assertEqual(len(codes), 2, f"{label}: case4 must have 2 code nodes")
            self.assertEqual([c.text().strip() for c in codes], ["$HOME", "$$a$$"],
                             f"{label}: case4 code text")
            self.assertIn("$HOME", s4.visible_text())
            self.assertIn("$$a$$", s4.visible_text())

            # ⑤ **$x$** 与 $x**2$ -> 2 formulas, first wrapped in <strong>, second intact
            s5 = find_part_section(dom, "q1.5")
            prompt_rich = s5.find(cls="rich")
            self.assertIsNotNone(prompt_rich, f"{label}: case5 prompt .rich container missing")
            m5 = _math_nodes(prompt_rich)
            self.assertEqual(len(m5), 2, f"{label}: case5 must have 2 math")
            self.assertEqual([m.text().strip() for m in m5], ["x", "x**2"],
                             f"{label}: case5 math texts")
            strongs = prompt_rich.find_all(tag="strong")
            self.assertEqual(len(strongs), 1, f"{label}: case5 must have exactly one <strong>")
            strong_maths = _math_nodes(strongs[0])
            self.assertEqual(len(strong_maths), 1, f"{label}: case5 strong must wrap math")
            self.assertEqual(strong_maths[0].text().strip(), "x")
            self.assertNotIn("**", prompt_rich.visible_text().replace("x**2", ""),
                             f"{label}: case5 bold markers should be consumed outside math text")

            # ⑥ <script>alert(1)</script> -> 0 injected <script>, plain text shown
            s6 = find_part_section(dom, "q1.6")
            self.assertEqual(s6.find_all(tag="script"), [],
                             f"{label}: case6 must not contain any <script> element")
            self.assertIn("<script>alert(1)</script>", s6.visible_text(),
                          f"{label}: case6 must display the raw text literally")
            self.assertNotIn("<script>alert(1)</script>", raw,
                             f"{label}: raw source must escape injected script")

            # exact total .math count for the page (4 across all prompts)
            self.assertEqual(len(_math_nodes(dom)), 4, f"{label}: total .math count")
            scripts = script_texts(dom)
            for s_text in scripts:
                self.assertNotIn("alert(1)", s_text, f"{label}: injected script text leaked")
            return len(scripts)

        paper_scripts = check_cases(paper_dom, paper_raw, "paper")
        review_scripts = check_cases(review_dom, review_raw, "view")
        review_root_scripts = check_cases(root_review_dom, root_review_raw, "root-review")

        # Baseline template script count (same template, no injection).
        ctrl = self.tmp / "t19_ctrl"
        ctrl.mkdir()
        self.init_course(course=ctrl)
        [cpid] = self.add_points([point_spec("对照考点")], course=ctrl)
        crid, _, _ = self.draft_and_publish(
            simple_paper("T19 对照", [part("q1.1", [pt_ref(cpid, main=True)],
                                           prompt="普通题干", answer="ANS", rubric="RUB")]),
            course=ctrl)
        ctrl_paper = parse_html(self.root_page(ctrl).read_text(encoding="utf-8"))
        ctrl_scripts = len(script_texts(ctrl_paper))
        self.assertEqual(paper_scripts, ctrl_scripts,
                         "script element count differs from clean baseline (injection?)")
        self.grade(crid, [gpart("q1.1", [res(cpid, "全对")], answer_text="U", analysis_md="A")], course=ctrl)
        ctrl_review = parse_html(self.root_page(ctrl).read_text(encoding="utf-8"))
        self.assertEqual(review_scripts, len(script_texts(ctrl_review)))
        self.assertEqual(review_root_scripts, len(script_texts(ctrl_review)))

    # ------------------------------------------------------------------
    # T20
    # ------------------------------------------------------------------
    def test_T20_long_answer_folding_print_css_and_constructs(self):
        """T20: block math/code never cut, long answer folds safely, and the print feature is fully removed."""
        c = self.new_course("t20")
        [pid] = self.add_points([point_spec("长标答考点", weight=2)], course=c)

        ans1 = "ANSWER_INTRO_1\n\n$$\na = 1\n\nb = 2\n$$\n\nANSWER_TAIL_1"
        long_answer = "长" * 800 + "LONG_TAIL_MARKER_800"
        long_code_line = "C" * 400
        ans3 = (
            "```python\n"
            "def f():\n"
            "    x = 1\n\n"
            f"    y = \"{long_code_line}CODE_LONG_MARKER\"\n"
            "    return x\n"
            "```"
        )
        wide_formula_body = " + ".join(f"a_{i}" for i in range(1, 25))
        table_lines = ["| 序号 | 名称 | 值 |", "| --- | --- | --- |"]
        for i in range(1, 36):
            table_lines.append(f"| {i} | ROW_{i} | V_{i} |")
        ans4 = f"$$\n{wide_formula_body}\n$$\n\n" + "\n".join(table_lines)
        ans5 = (
            "SUMMARY_LINE_Q15\n\n"
            "$$\np = 1\n\nq = 2\n$$\n\n"
            "```text\ncode line 1\n\ncode line 2 CODE_Q15\n```\n\n"
            "| A | B |\n| --- | --- |\n| r1 | TABLE_Q15 |"
        )
        answers = {
            "q1.1": ans1,
            "q1.2": long_answer,
            "q1.3": ans3,
            "q1.4": ans4,
            "q1.5": ans5,
        }
        parts_payload = [
            part(k, [pt_ref(pid, main=True)], prompt="题 " + k, answer=v, rubric="RUB_" + k)
            for k, v in answers.items()
        ]
        rid, _, _ = self.draft_and_publish(simple_paper("T20 长标答轮", parts_payload), course=c)
        self.grade(rid, [
            gpart(k, [res(pid, "全对")], answer_text="USER_" + k, analysis_md="ANALYSIS_" + k)
            for k in answers
        ], course=c)

        view_path = self.view_page(rid, c)
        raw = view_path.read_text(encoding="utf-8")
        dom = parse_html(raw)

        # q1.1: block math containing a blank line stays one intact block node.
        s1 = find_part_section(dom, "q1.1")
        block_maths1 = [m for m in _math_nodes(s1) if m.attrs.get("data-block") == "1"]
        self.assertEqual(len(block_maths1), 1, "block formula with blank line must stay one node")
        mt1 = block_maths1[0].text()
        self.assertIn("a = 1", mt1)
        self.assertIn("b = 2", mt1)
        for pnode in s1.find_all(tag="p"):
            self.assertNotIn("b = 2", pnode.text(),
                             "blank line inside $$...$$ must not split the formula")
        self.assertIn("ANSWER_INTRO_1", s1.visible_text())
        self.assertIn("ANSWER_TAIL_1", s1.visible_text())

        # q1.2: no-blank-line 800-char answer folds into details summary 查看完整标答.
        s2 = find_part_section(dom, "q1.2")
        details2 = s2.find_all(tag="details")
        self.assertTrue(details2, "long no-blank answer must be folded into <details>")
        folded = [d for d in details2 if d.find(tag="summary") is not None
                  and d.find(tag="summary").text().strip() == "查看完整标答"]
        self.assertEqual(len(folded), 1, "expected <details><summary>查看完整标答</summary>")
        self.assertIn(long_answer, folded[0].text())

        # q1.3: fenced code with blank line + very long line stays a single <pre><code>.
        s3 = find_part_section(dom, "q1.3")
        pres = s3.find_all(tag="pre")
        self.assertEqual(len(pres), 1, "code block must stay a single <pre>")
        code = pres[0].find(tag="code")
        self.assertIsNotNone(code, "fenced code must render <pre><code>")
        code_text = code.text()
        self.assertIn("x = 1\n\n    y = ", code_text)
        self.assertIn(long_code_line + "CODE_LONG_MARKER", code_text)
        self.assertIn("return x", code_text)
        # code block cannot be cut across two <details> boundaries
        chain = []
        par = pres[0].parent
        while par is not None:
            if par.tag == "details":
                chain.append(par)
            par = par.parent
        self.assertLessEqual(len(chain), 1, "code block must not be split across details")
        self.assertEqual(len(s3.find_all(tag="pre")), 1)

        # q1.4: wide formula + multi-page table (35 rows + header) intact.
        s4 = find_part_section(dom, "q1.4")
        block_maths4 = [m for m in _math_nodes(s4) if m.attrs.get("data-block") == "1"]
        self.assertEqual(len(block_maths4), 1, "wide block formula missing")
        self.assertIn("a_1", block_maths4[0].text())
        self.assertIn("a_24", block_maths4[0].text())
        tables4 = s4.find_all(tag="table")
        self.assertEqual(len(tables4), 1, "markdown table not rendered as <table>")
        table = tables4[0]
        rows = table.find_all(tag="tr")
        self.assertGreaterEqual(len(rows), 36, f"table rows truncated: {len(rows)}")
        cells = [td.text().strip() for td in table.find_all(tag="td")]
        for marker in ("ROW_1", "ROW_17", "ROW_35", "V_35"):
            self.assertIn(marker, cells, f"table cell missing {marker!r}")
        self.assertIn("ROW_1", cells)
        self.assertIn("V_1", cells)
        self.assertFalse(any("ROW_1V_1" in cell for cell in cells),
                         "adjacent table cells must not be glued into a single <td>")
        # Table must live in a .wide / .tbl / .tables wrapper.
        wrappers = []
        par = table.parent
        while par is not None and par.tag not in ("section", "#document"):
            wrappers.extend(par.classes())
            par = par.parent
        self.assertTrue(set(wrappers) & {"wide", "tbl", "tables"},
                        f"table missing .wide/.tbl/.tables wrapper: {wrappers!r}")

        # q1.5: mixed top-level constructs with internal blank lines are never cut.
        s5 = find_part_section(dom, "q1.5")
        block_maths5 = [m for m in _math_nodes(s5) if m.attrs.get("data-block") == "1"]
        self.assertEqual(len(block_maths5), 1, "q1.5 block formula split/missing")
        self.assertIn("p = 1", block_maths5[0].text())
        self.assertIn("q = 2", block_maths5[0].text())
        pres5 = s5.find_all(tag="pre")
        self.assertEqual(len(pres5), 1, "q1.5 code block split/missing")
        self.assertIn("code line 1\n\ncode line 2 CODE_Q15", pres5[0].text())
        tables5 = s5.find_all(tag="table")
        self.assertEqual(len(tables5), 1, "q1.5 table missing")
        self.assertIn("TABLE_Q15", tables5[0].text())
        self.assertIn("SUMMARY_LINE_Q15", s5.visible_text())
        for pnode in s5.find_all(tag="p"):
            ptxt = pnode.text()
            self.assertNotIn("q = 2", ptxt)
            self.assertNotIn("code line 2 CODE_Q15", ptxt)
            self.assertNotIn("TABLE_Q15", ptxt)

        # v0.3.1 product decision: the print feature is removed entirely.
        css = css_text(dom)
        self.assertEqual(_print_rules(css), [], "page must not contain any @media print rules")
        self.assertIsNone(find_by_id(dom, "print"), "removed #print control must not exist")
        tpl_path = PREP_SCRIPT.parent / "practice.html"
        self.assertTrue(tpl_path.is_file(), f"template missing: {tpl_path}")
        pages = {
            "template": tpl_path.read_text(encoding="utf-8"),
            "view": raw,
            "root": self.root_page(c).read_text(encoding="utf-8"),
        }
        for label, text in pages.items():
            for marker in ("@media print", "#print", "onbeforeprint", "onafterprint",
                           "beforeprint", "afterprint", "window.print"):
                self.assertNotIn(marker, text,
                                 f"{label}: removed print marker {marker!r} still present")

    # ------------------------------------------------------------------
    # T21
    # ------------------------------------------------------------------
    def test_T21_three_points_shared_answer_single_render_filter_dom(self):
        """T21: 3 points on one part render once-shared answer/analysis, 3 verdicts+cause pills, filter contract."""
        c = self.new_course("t21")
        pa, pb, pc, pd, pe = self.add_points([
            point_spec("考点A"), point_spec("考点B"), point_spec("考点C"),
            point_spec("考点D"), point_spec("考点E"),
        ], course=c)
        payload = paper("T21 评阅轮", [
            question("q1", "Q1 综合题", "Q1_STEM_MARKER", [
                part("q1.1", [pt_ref(pa, main=True), pt_ref(pb, main=False), pt_ref(pc, main=False)],
                     prompt="Q11_PROMPT", answer="STD_ANSWER_Q11", rubric="RUB_Q11"),
                part("q1.2", [pt_ref(pd, main=True)],
                     prompt="Q12_PROMPT", answer="STD_ANSWER_Q12", rubric="RUB_Q12"),
            ]),
            question("q2", "Q2 独立题", "Q2_STEM_MARKER", [
                part("q2.1", [pt_ref(pe, main=True)],
                     prompt="Q21_PROMPT", answer="STD_ANSWER_Q21", rubric="RUB_Q21"),
            ]),
        ])
        rid, _, _ = self.draft_and_publish(payload, course=c)
        self.grade(rid, [
            gpart("q1.1", [
                res(pa, "全对"),
                res(pb, "粗心", ["计算"]),
                res(pc, "有错", ["原理", "方法"]),
            ], answer_text="ANSWER_ONCE_Q11_MARKER", analysis_md="ANALYSIS_ONCE_Q11_MARKER"),
            gpart("q1.2", [res(pd, "全对")],
                  answer_text="ANSWER_Q12", analysis_md="ANALYSIS_Q12"),
            gpart("q2.1", [res(pe, "全对")],
                  answer_text="ANSWER_Q21", analysis_md="ANALYSIS_Q21"),
        ], course=c)

        view_path = self.view_page(rid, c)
        raw = view_path.read_text(encoding="utf-8")
        dom = parse_html(raw)
        s11 = find_part_section(dom, "q1.1")

        # Shared answer + analysis rendered exactly once for the part.
        self.assertEqual(len(s11.find_all(cls="pair")), 1,
                         "qa pair must be rendered once even with 3 points")
        self.assertEqual(len(s11.find_all(cls="analysis")), 1,
                         "analysis must be rendered once even with 3 points")
        vis = s11.visible_text()
        self.assertEqual(vis.count("ANSWER_ONCE_Q11_MARKER"), 1,
                         "learner answer must appear exactly once")
        self.assertEqual(vis.count("ANALYSIS_ONCE_Q11_MARKER"), 1,
                         "analysis must appear exactly once")
        self.assertEqual(vis.count("STD_ANSWER_Q11"), 1,
                         "standard answer must appear exactly once")
        self.assertEqual(vis.count("你的作答"), 1)
        self.assertEqual(vis.count("标准答案"), 1)
        self.assertEqual(vis.count("解析"), 1)

        # 3 independent verdict badges + cause pills with 错因： prefix.
        verdicts = s11.find_all(cls="verdict")
        self.assertEqual(len(verdicts), 3, "three point verdict badges required")
        by_point = {}
        for v in verdicts:
            vp = v.find(cls="v-point")
            badge = v.find(cls="badge")
            self.assertIsNotNone(vp, f"verdict missing .v-point: {v!r}")
            self.assertIsNotNone(badge, f"verdict missing .badge: {v!r}")
            vcls = [x for x in v.classes() if x.startswith("v-")]
            tags = [t.text().strip() for t in v.find_all(cls="cause-tag")]
            by_point[vp.text().strip()] = (badge.text().strip(), vcls, tags)
        self.assertEqual(by_point["考点A"][0], "全对")
        self.assertIn("v-ok", by_point["考点A"][1])
        self.assertEqual(by_point["考点A"][2], [])
        self.assertEqual(by_point["考点B"][0], "粗心")
        self.assertIn("v-slip", by_point["考点B"][1])
        self.assertEqual(by_point["考点B"][2], ["错因：计算"])
        self.assertEqual(by_point["考点C"][0], "有错")
        self.assertIn("v-err", by_point["考点C"][1])
        self.assertEqual(set(by_point["考点C"][2]), {"错因：原理", "错因：方法"})
        all_tags = s11.find_all(cls="cause-tag")
        self.assertEqual(len(all_tags), 3)
        for tag in all_tags:
            self.assertTrue(tag.text().strip().startswith("错因："),
                            f"cause pill must start with 错因：: {tag.text()!r}")

        # data-filters tokens on sections.
        tokens = set((s11.attrs.get("data-filters") or "").split())
        expected_tokens = {"r:全对", "r:粗心", "r:有错", "c:计算", "c:原理", "c:方法"}
        self.assertTrue(expected_tokens <= tokens,
                        f"missing data-filters tokens: {expected_tokens - tokens}; got {tokens}")
        s12 = find_part_section(dom, "q1.2")
        t12 = set((s12.attrs.get("data-filters") or "").split())
        self.assertIn("r:全对", t12)
        self.assertNotIn("r:有错", t12)
        s21 = find_part_section(dom, "q2.1")
        t21 = set((s21.attrs.get("data-filters") or "").split())
        self.assertIn("r:全对", t21)
        self.assertNotIn("r:有错", t21)
        # q1.1 has r:有错; q1.2/q2.1 don't -> filtering r:有错 hides whole q1.2 section and q2 article.
        self.assertIn("r:有错", tokens)

        # #filter-select option contract.
        fsel = find_by_id(dom, "filter-select")
        self.assertIsNotNone(fsel, "missing #filter-select")
        values = [o.attrs.get("value", "") for o in fsel.find_all(tag="option")]
        expected_values = {
            "", "r:有错", "r:粗心", "r:非独立", "r:全对", "r:未做", "r:废题",
            "c:记忆", "c:原理", "c:方法", "c:审题", "c:计算", "c:漏写",
        }
        self.assertEqual(set(values), expected_values,
                         f"filter option values mismatch: {values!r}")

        # CSS: filtered hides whole section; skip hides whole article.
        css = css_text(dom)
        rules = iter_css_rules(css)
        filtered_none = [
            (sel, decl) for media, sel, decl in rules
            if ("filtered" in sel and "display" in decl and _has_display_none(decl))
        ]
        skip_none = [
            (sel, decl) for media, sel, decl in rules
            if ("skip" in sel and "display" in decl and _has_display_none(decl))
        ]
        self.assertTrue(filtered_none, "CSS must hide section.part.filtered with display:none")
        self.assertTrue(skip_none, "CSS must hide article.skip with display:none")
        self.assertTrue(any("section.part.filtered" in sel.replace(" ", "") for sel, _ in filtered_none),
                        f"filtered rule must target section.part.filtered whole part: {filtered_none}")
        self.assertTrue(any("article.skip" in sel.replace(" ", "") for sel, _ in skip_none),
                        f"skip rule must target article.skip: {skip_none}")

        # JS filter logic markers.
        scripts = all_scripts_text(dom)
        for needle in ("filter-select", "filtered", "skip", "classList", "plain", "switcher"):
            self.assertIn(needle, scripts, f"filter/switcher JS missing {needle!r}")
        self.assertTrue("dataset.filters" in scripts or "data-filters" in scripts,
                        "filter JS must read data-filters")
        self.assertTrue("split" in scripts and ("includes" in scripts or "indexOf" in scripts),
                        "filter JS must split tokens and match membership")

        # All six verdict classes styled in CSS.
        for cls in ("v-ok", "v-slip", "v-err", "v-dep", "v-skip", "v-void"):
            self.assertIn("." + cls, css, f"CSS missing verdict style .{cls}")

    # ------------------------------------------------------------------
    # T22
    # ------------------------------------------------------------------
    def test_T22_paper_mode_sentinel_zero_leak(self):
        """T22: paper-state HTML must contain answer/rubric sentinel strings exactly 0 times."""
        c = self.new_course("t22")
        [pid] = self.add_points([point_spec("哨兵考点", weight=2)], course=c)
        ans_sentinel = "__SENTINEL_ANS_991__"
        rub_sentinel = "__SENTINEL_RUBRIC_992__"
        payload = simple_paper("T22 哨兵轮", [
            part("q1.1", [pt_ref(pid, main=True)], prompt="公开设问",
                 answer=f"结论 {ans_sentinel} 推导正文",
                 rubric=f"采分点 {rub_sentinel} 细则"),
        ], stem="公开共用题干")
        rid, _, _ = self.draft_and_publish(payload, course=c)

        root = self.root_page(c)
        paper_text = root.read_text(encoding="utf-8")
        self.assertEqual(paper_text.count(ans_sentinel), 0,
                         "answer sentinel leaked into paper-state root HTML")
        self.assertEqual(paper_text.count(rub_sentinel), 0,
                         "rubric sentinel leaked into paper-state root HTML")

        # Rebuilding pending --html also yields zero leaks.
        self.ok("round", "show", str(rid), "--html", course=c)
        paper_text2 = root.read_text(encoding="utf-8")
        self.assertEqual(paper_text2.count(ans_sentinel), 0)
        self.assertEqual(paper_text2.count(rub_sentinel), 0)

        # Sanity: stored paper/show JSON does contain the sentinels (they were not dropped).
        shown = self.show(rid, course=c)
        self.assertTrue(contains_marker(shown, ans_sentinel))
        self.assertTrue(contains_marker(shown, rub_sentinel))

        # After grading, review pages legitimately show effective answer/rubric sentinels.
        self.grade(rid, [gpart("q1.1", [res(pid, "全对")],
                               answer_text="学习者作答", analysis_md="解析说明")], course=c)
        view_text = self.view_page(rid, c).read_text(encoding="utf-8")
        self.assertGreaterEqual(view_text.count(ans_sentinel), 1)
        self.assertGreaterEqual(view_text.count(rub_sentinel), 1)
        root_review = root.read_text(encoding="utf-8")
        self.assertGreaterEqual(root_review.count(ans_sentinel), 1)
        self.assertGreaterEqual(root_review.count(rub_sentinel), 1)

        # With a new pending round active, root is paper-state again: no sentinel leak.
        d2 = self.draft(simple_paper("T22 第2轮", [
            part("q1.1", [pt_ref(pid, main=True)], prompt="第2轮设问",
                 answer="R2_SENTINEL_ANS_881", rubric="R2_SENTINEL_RUB_882"),
        ]), course=c)
        self.publish(norm_id(d2["round_id"]), course=c)
        root_pending = root.read_text(encoding="utf-8")
        self.assertIn("第2轮设问", root_pending)
        for s in (ans_sentinel, rub_sentinel, "R2_SENTINEL_ANS_881", "R2_SENTINEL_RUB_882"):
            self.assertEqual(root_pending.count(s), 0, f"{s} leaked into pending paper root")

    # ------------------------------------------------------------------
    # T23
    # ------------------------------------------------------------------
    def test_T23_relocated_pages_self_contained_offline(self):
        """T23: moved root/r1 stay inline offline; Scheme A skips text-part answer image but keeps pure-image answer inline."""
        c = self.new_course("t23 课程 中文 空格", course_name="网络 测试 课程", exam_date="2026-12-20")
        pid, pid_pure = self.add_points([
            point_spec("离线渲染考点", weight=2),
            point_spec("离线纯图考点", weight=2),
        ], course=c)
        q_bytes = unique_png_bytes(23)
        a_bytes = unique_jpg_bytes(24)
        pure_bytes = unique_jpg_bytes(25)
        q_img = write_bytes(self.tmp / "源 题图" / "q_fig.png", q_bytes)
        a_img = write_bytes(self.tmp / "源 作答" / "ans_page.jpg", a_bytes)
        pure_img = write_bytes(self.tmp / "源 作答" / "pure_page.jpg", pure_bytes)

        payload = simple_paper(
            "T23 离线轮",
            [
                part("q1.1", [pt_ref(pid, main=True)],
                     prompt="设问包含公式 $x^2 + y^2$ 与行内代码 `code_x`",
                     answer="标准答案公式 $z = 1$", rubric="采分点 $k$"),
                part("q1.2", [pt_ref(pid_pure, main=True)],
                     prompt="纯图作答小问（无文字作答）",
                     answer="纯图小问标准答案", rubric="纯图小问采分点"),
            ],
            stem="题干公式 $a + b$ 说明",
            images=[q_img.as_posix()],
        )
        rid, _, _ = self.draft_and_publish(payload, course=c)
        self.grade(rid, [
            gpart("q1.1", [res(pid, "全对")],
                  answer_text="我的作答 $y$",
                  answer_refs=[a_img.as_posix()],
                  analysis_md="解析公式 $w$"),
            gpart("q1.2", [res(pid_pure, "全对")],
                  answer_text="",
                  answer_refs=[pure_img.as_posix()],
                  analysis_md="纯图解析"),
        ], course=c)

        root_src = self.root_page(c)
        view_src = self.view_page(rid, c)
        self.assertTrue(root_src.is_file())
        self.assertTrue(view_src.is_file())

        moved_dir = self.tmp / "离线 副本 目录"
        moved_dir.mkdir()
        moved_root = moved_dir / "练习 副本.html"
        moved_view = moved_dir / "评阅 快照 r1.html"
        shutil.copy2(root_src, moved_root)
        shutil.copy2(view_src, moved_view)
        course_abs = str(c.resolve())
        course_posix = course_abs.replace("\\", "/")
        shutil.rmtree(c)  # original course dir gone: nothing external can be resolved

        csp_expected = (
            "default-src 'none'; img-src data:; style-src 'unsafe-inline'; script-src 'unsafe-inline'"
        )
        for label, path in (("root", moved_root), ("view", moved_view)):
            with self.subTest(page=label):
                raw = path.read_text(encoding="utf-8")
                dom = parse_html(raw)
                # CSP + charset
                self.assertEqual(find_meta_csp(dom), csp_expected, f"{label}: CSP mismatch")
                self.assertIn("charset", raw.lower())
                self.assertIn("utf-8", raw.lower())

                # No external resource attributes anywhere.
                for n in dom.descendants():
                    for attr in ("src", "href", "srcset", "poster", "data-src"):
                        if attr not in n.attrs:
                            continue
                        val = n.attrs[attr].strip()
                        if attr == "href":
                            self.assertTrue(val.startswith("#") or val.startswith("data:"),
                                            f"{label}: external href on <{n.tag}>: {val[:120]!r}")
                        else:
                            self.assertTrue(val.startswith("data:"),
                                            f"{label}: external {attr} on <{n.tag}>: {val[:120]!r}")
                for s in dom.find_all(tag="script"):
                    self.assertNotIn("src", s.attrs, f"{label}: script must be inline")
                for l in dom.find_all(tag="link"):
                    self.assertFalse(l.attrs.get("href", "").lower().startswith(("http", "//", "/", ".")),
                                     f"{label}: external <link> found: {l.attrs}")

                # Inline KaTeX present and sizeable.
                scripts_all = all_scripts_text(dom)
                self.assertRegex(scripts_all, re.compile(r"katex", re.I), f"{label}: inline KaTeX missing")
                self.assertGreater(len(scripts_all), 20000, f"{label}: inline KaTeX too small")
                self.assertRegex(scripts_all, re.compile(r"render|\.math"), f"{label}: math renderer JS missing")

                # Math nodes still present in the relocated page.
                maths = [n for n in dom.descendants() if n.has_class("math")]
                self.assertGreaterEqual(len(maths), 4, f"{label}: expected formula nodes after relocation")

                # Base64 images decode back to the original bytes.
                decoded = decoded_images(dom)
                self.assertIn(q_bytes, decoded, f"{label}: question image bytes missing/not inline")
                # Scheme A: a part with answer_text does not inline its answer_refs images.
                self.assertNotIn(a_bytes, decoded,
                                 f"{label}: text-bearing part must not inline its answer image")
                s11 = find_part_section(dom, "q1.1")
                self.assertNotIn(a_bytes, decoded_images(s11),
                                 f"{label}: q1.1 (has answer_text) inlined its answer image")
                # Pure-image part (answer_text="") still fully inlines its answer image offline.
                self.assertIn(pure_bytes, decoded,
                              f"{label}: pure-image answer bytes missing/not inline after relocation")
                s12 = find_part_section(dom, "q1.2")
                self.assertIn(pure_bytes, decoded_images(s12),
                              f"{label}: pure-image answer image not inside q1.2 section")

                # CSS has no external url()/@import.
                css = css_text(dom)
                self.assertNotIn("@import", css.lower())
                for m in re.finditer(r"url\(\s*['\"]?([^)'\"]*)", css):
                    val = m.group(1).strip()
                    self.assertTrue(val.startswith("data:") or val.startswith("#"),
                                    f"{label}: external CSS url(): {val[:120]!r}")

                # No lingering references to the deleted course dir or asset/views paths.
                self.assertNotIn(course_abs, raw)
                self.assertNotIn(course_posix, raw)
                self.assertNotIn("_agent/prep/assets", raw.replace("\\", "/"))
                self.assertNotIn("_agent/prep/views", raw.replace("\\", "/"))

                # Chinese content and review controls still present.
                self.assertIn("T23 离线轮", raw)
                self.assertIn("网络 测试 课程", raw)
                self.assertIn("设问包含公式", raw)
                self.assertIsNotNone(find_by_id(dom, "filter-select"))
                self.assertIsNotNone(find_by_id(dom, "switcher"))
                self.assertIn("filtered", css)

    # ------------------------------------------------------------------
    # R13
    # ------------------------------------------------------------------
    def test_R13_table_pipes_inside_math_code_and_escaped(self):
        """R13: table cells split only on pipes outside math/code/escapes; escaped pipe restored; normal tables unchanged."""
        c = self.new_course("r13")
        [pid] = self.add_points([point_spec("R13 表格考点")], course=c)
        special = "\n".join([
            "| 公式 | 代码 | 转义 |",
            "|---|---|---|",
            r"|$P(A|B)$|`x | y`|a\|b|",
        ])
        normal = "\n".join([
            "| 列1 | 列2 | 列3 |",
            "|---|---|---|",
            "| 甲 | 乙 | 丙 |",
        ])
        payload = simple_paper(
            "R13 表格轮",
            [part("q1.1", [pt_ref(pid, main=True)],
                  prompt="设问表格：\n\n" + special,
                  answer="标答表格：\n\n" + special,
                  rubric="采分表格：\n\n" + special)],
            stem="题干表格：\n\n" + special + "\n\n" + normal,
        )
        rid, _, _ = self.draft_and_publish(payload, course=c)

        def check_tables(dom, label, expected_specials):
            specials, normals = [], []
            for tbl in dom.find_all(cls="tbl"):
                if _math_nodes(tbl) or tbl.find_all(tag="code"):
                    specials.append(tbl)
                else:
                    normals.append(tbl)
            self.assertEqual(len(specials), expected_specials, f"{label}: special table count")
            for tbl in specials:
                tds = tbl.find_all(tag="td")
                self.assertEqual(len(tds), 3, f"{label}: special table must have exactly 3 td")
                maths = _math_nodes(tds[0])
                self.assertEqual(len(maths), 1, f"{label}: cell 1 must hold one complete .math")
                self.assertEqual(maths[0].text().strip(), "P(A|B)", f"{label}: math text")
                codes = tds[1].find_all(tag="code")
                self.assertEqual(len(codes), 1, f"{label}: cell 2 must hold one complete <code>")
                self.assertEqual(codes[0].text().strip(), "x | y", f"{label}: code text")
                self.assertEqual(tds[2].text().strip(), "a|b", f"{label}: escaped pipe cell text")
                self.assertEqual(len(tbl.find_all(tag="th")), 3, f"{label}: header columns")
            self.assertEqual(len(normals), 1, f"{label}: normal table count")
            for tbl in normals:
                tds = tbl.find_all(tag="td")
                self.assertEqual([td.text().strip() for td in tds], ["甲", "乙", "丙"],
                                 f"{label}: normal table cells unchanged")
                self.assertEqual(len(tbl.find_all(tag="th")), 3, f"{label}: normal header columns")

        paper_dom = parse_html(self.root_page(c).read_text(encoding="utf-8"))
        check_tables(paper_dom, "paper", 2)  # stem + prompt
        self.grade(rid, [gpart("q1.1", [res(pid, "全对")], answer_text="作答", analysis_md="解析")],
                   course=c)
        view_dom = parse_html(self.view_page(rid, c).read_text(encoding="utf-8"))
        check_tables(view_dom, "view", 4)  # stem + prompt + answer + rubric
        root_review = parse_html(self.root_page(c).read_text(encoding="utf-8"))
        check_tables(root_review, "root-review", 4)

        # Adjacent currency amounts / absolute-value bars must split per cell, not across columns.
        c2 = self.new_course("r13_amounts")
        [pid2] = self.add_points([point_spec("R13 金额表格考点")], course=c2)
        amount_table = "\n".join([
            "| 列A | 列B |",
            "|---|---|",
            "|$5|$10|",
            "|$5|$x+1$|",
            "| $5 | $x+1$ |",
            r"|\$5|\$10|",
            "|$|x|$|$|y|$|",
            "|$5|10$|",
            "|$5|$|x|$|",
        ])
        payload2 = simple_paper(
            "R13 金额轮",
            [part("q1.1", [pt_ref(pid2, main=True)], prompt="R13_AMOUNT_PROMPT", answer="A", rubric="R")],
            stem="金额表格：\n\n" + amount_table,
        )
        self.draft_and_publish(payload2, course=c2)
        dom2 = parse_html(self.root_page(c2).read_text(encoding="utf-8"))
        tables2 = dom2.find_all(cls="tbl")
        self.assertEqual(len(tables2), 1, "R13 amounts: expected exactly one table")
        tbl2 = tables2[0]
        self.assertEqual(len(tbl2.find_all(tag="th")), 2, "R13 amounts: header columns")
        tbody2 = tbl2.find(tag="tbody")
        self.assertIsNotNone(tbody2)
        rows2 = tbody2.find_all(tag="tr")
        self.assertEqual(len(rows2), 7, "R13 amounts: body row count")

        def row_cells(index):
            tds = rows2[index].find_all(tag="td")
            return tds, [_math_nodes(td) for td in tds]

        # |$5|$10| -> two plain-text amount cells, no math
        tds, maths = row_cells(0)
        self.assertEqual(len(tds), 2, "R13 amounts |$5|$10| must split into 2 cells")
        self.assertEqual([td.text().strip() for td in tds], ["$5", "$10"])
        self.assertEqual(sum(len(m) for m in maths), 0, "R13 amounts |$5|$10| must have 0 math nodes")

        # |$5|$x+1$| -> literal $5 then math x+1
        tds, maths = row_cells(1)
        self.assertEqual(len(tds), 2, "R13 amounts |$5|$x+1$| must split into 2 cells")
        self.assertEqual(tds[0].text().strip(), "$5")
        self.assertEqual(len(maths[0]), 0)
        self.assertEqual(len(maths[1]), 1, "R13 amounts |$5|$x+1$| cell 2 must hold one math node")
        self.assertEqual(maths[1][0].text().strip(), "x+1")

        # | $5 | $x+1$ | -> same split with spaces around delimiters
        tds, maths = row_cells(2)
        self.assertEqual(len(tds), 2, "R13 amounts | $5 | $x+1$ | must split into 2 cells")
        self.assertEqual(tds[0].text().strip(), "$5")
        self.assertEqual(len(maths[0]), 0)
        self.assertEqual(len(maths[1]), 1, "R13 amounts spaced cell 2 must hold one math node")
        self.assertEqual(maths[1][0].text().strip(), "x+1")

        # |\$5|\$10| -> escaped dollar signs restored as literal text, no math
        tds, maths = row_cells(3)
        self.assertEqual(len(tds), 2, "R13 amounts escaped dollars must split into 2 cells")
        self.assertEqual([td.text().strip() for td in tds], ["$5", "$10"])
        self.assertEqual(sum(len(m) for m in maths), 0, "R13 amounts escaped dollars must have 0 math nodes")

        # |$|x|$|$|y|$| -> absolute-value bars stay inside their own math cells
        tds, maths = row_cells(4)
        self.assertEqual(len(tds), 2, "R13 amounts |$|x|$|$|y|$| must split into 2 cells")
        self.assertEqual([len(m) for m in maths], [1, 1], "R13 amounts abs cells must each hold one math node")
        self.assertEqual([m[0].text().strip() for m in maths], ["|x|", "|y|"])

        # |$5|10$| -> a genuine formula may still contain a pipe
        tds, maths = row_cells(5)
        self.assertEqual(len(tds), 1, "R13 amounts |$5|10$| must remain a single formula cell")
        self.assertEqual(len(maths[0]), 1)
        self.assertEqual(maths[0][0].text().strip(), "5|10")

        # |$5|$|x|$| -> literal amount cell then one absolute-value formula cell
        tds, maths = row_cells(6)
        self.assertEqual(len(tds), 2, "R13 amounts |$5|$|x|$| must split into 2 cells")
        self.assertEqual(tds[0].text().strip(), "$5")
        self.assertEqual(len(maths[0]), 0, "R13 amounts |$5|$|x|$| cell 1 must have 0 math nodes")
        self.assertEqual(len(maths[1]), 1,
                         "R13 amounts |$5|$|x|$| cell 2 must hold exactly one math node")
        self.assertEqual(maths[1][0].text().strip(), "|x|")

    # ------------------------------------------------------------------
    # R14
    # ------------------------------------------------------------------
    def test_R14_mistakes_html_preserves_original_part_number(self):
        """R14: mistakes.html for only q1.2 keeps original part number (2) in body and sidebar nav."""
        c = self.new_course("r14")
        p1, p2 = self.add_points(
            [point_spec("R14 第一问考点"), point_spec("R14 第二问考点")], course=c)
        payload = simple_paper("R14 两问轮", [
            part("q1.1", [pt_ref(p1, main=True)], prompt="R14_PROMPT_11", answer="A11", rubric="R11"),
            part("q1.2", [pt_ref(p2, main=True)], prompt="R14_PROMPT_12", answer="A12", rubric="R12"),
        ], qkey="q1", qtitle="R14 两问题")
        rid, _, _ = self.draft_and_publish(payload, course=c)
        self.grade(rid, [
            gpart("q1.1", [res(p1, "全对")], answer_text="R14_ANS_11", analysis_md="R14_AN_11"),
            gpart("q1.2", [res(p2, "有错", ["方法"])], answer_text="R14_ANS_12", analysis_md="R14_AN_12"),
        ], course=c)
        out = self.ok_json("export", "mistakes", "--all", "--html", course=c)
        self.assertEqual(out.get("count"), 1)
        mhtml = self.course / "_agent" / "prep" / "views" / "mistakes.html"
        self.assertTrue(mhtml.is_file())
        dom = parse_html(mhtml.read_text(encoding="utf-8"))
        article = dom.find(tag="article")
        self.assertIsNotNone(article)
        h2 = article.find(tag="h2")
        self.assertIn("q1.2", h2.text(), "mistakes title must still name q1.2")
        section = find_by_id(dom, "p-m1-q1.2")
        self.assertIsNotNone(section, "mistakes section for q1.2 missing")
        num = section.find(tag="b")
        self.assertIsNotNone(num)
        self.assertEqual(num.text().strip(), "(2)", "body part number must preserve original (2)")
        nav = dom.find(tag="nav")
        self.assertIsNotNone(nav)
        subs = [a for a in nav.find_all(tag="a") if a.has_class("sub")]
        self.assertEqual([a.text().strip() for a in subs], ["(2)"],
                         "sidebar sub nav must show original (2)")
        self.assertEqual(subs[0].attrs.get("href"), "#p-m1-q1.2")

    # ------------------------------------------------------------------
    # R03
    # ------------------------------------------------------------------
    def test_R03_template_placeholder_injection_escaped(self):
        """R03: @@content@@/@@math@@ in course/title/stem/prompt/answer/analysis stay literal; no re-injection."""
        course_name = "R03课程@@content@@与@@math@@名"
        c = self.new_course("r03", course_name=course_name)
        [pid] = self.add_points([point_spec("R03 占位符考点")], course=c)
        title = "R03轮次@@content@@与@@math@@标题"
        stem = "R03题干@@content@@与@@math@@结尾"
        prompt = "R03设问@@content@@与@@math@@结尾"
        answer_text = "R03作答@@content@@与@@math@@结尾"
        analysis = "R03解析@@content@@与@@math@@结尾"
        payload = simple_paper(title, [
            part("q1.1", [pt_ref(pid, main=True)], prompt=prompt, answer="标答", rubric="采分"),
        ], stem=stem)
        rid, _, _ = self.draft_and_publish(payload, course=c)
        expected_title = f"{course_name} · 第 {rid} 轮"

        def check_page(path, label, must_contain):
            raw = path.read_text(encoding="utf-8")
            dom = parse_html(raw)
            title_node = dom.find(tag="title")
            self.assertIsNotNone(title_node, f"{label}: missing <title>")
            self.assertEqual(title_node.text(), expected_title,
                             f"{label}: <title> corrupted by placeholder injection")
            self.assertEqual(title_node.find_all(), [],
                             f"{label}: <title> contains injected HTML elements")
            for literal in ("@@content@@", "@@math@@"):
                self.assertIn(literal, title_node.text(),
                              f"{label}: title lost literal {literal}")
            body = dom.find(tag="body")
            self.assertIsNotNone(body, f"{label}: missing <body>")
            body_text = body.visible_text()
            for literal in ("@@content@@", "@@math@@"):
                self.assertIn(literal, body_text, f"{label}: body lost literal {literal}")
            for marker in must_contain:
                self.assertIn(marker, body_text, f"{label}: body missing {marker!r}")
            scripts = script_texts(dom)
            for s_text in scripts:
                self.assertNotIn("@@content@@", s_text, f"{label}: placeholder leaked into script")
            return len(scripts)

        paper_scripts = check_page(self.root_page(c), "paper", (title, stem, prompt))
        self.grade(rid, [gpart("q1.1", [res(pid, "全对")],
                               answer_text=answer_text, analysis_md=analysis)], course=c)
        view_scripts = check_page(self.view_page(rid, c), "view",
                                  (title, stem, prompt, answer_text, analysis))
        root_scripts = check_page(self.root_page(c), "root-review",
                                  (title, stem, prompt, answer_text, analysis))
        self.assertEqual(paper_scripts, view_scripts,
                         "script element count changed between paper and review rendering")
        self.assertEqual(view_scripts, root_scripts,
                         "script element count changed between view and root-review rendering")

    # ------------------------------------------------------------------
    # R19
    # ------------------------------------------------------------------
    def test_R19_overview_popover_all_pages_no_fold_no_leak(self):
        """R19: overview popover on every root state/history/mistakes page, no <details> folds, no print, zero paper-state leak."""
        crit_sentinel = "CRIT_SENTINEL_R19_901"
        ans_sentinel = "ANS_SENTINEL_R19_902"
        rub_sentinel = "RUB_SENTINEL_R19_903"
        c = self.new_course("r19")
        root = self.root_page(c)

        def check_overview(path, label, expect_texts=()):
            raw = path.read_text(encoding="utf-8")
            dom = parse_html(raw)
            self.assertIsNotNone(find_by_id(dom, "overview-btn"),
                                 f"{label}: #overview-btn missing")
            panel = find_by_id(dom, "overview-panel")
            self.assertIsNotNone(panel, f"{label}: #overview-panel missing")
            self.assertEqual(panel.find_all(tag="details"), [],
                             f"{label}: #overview-panel must contain zero <details> folds")
            ptext = panel.visible_text()
            for want in expect_texts:
                self.assertIn(want, ptext, f"{label}: overview panel missing {want!r}")
            self.assertNotIn(crit_sentinel, ptext,
                             f"{label}: overview panel leaked criteria sentinel")
            for marker in ("@media print", "#print", "onbeforeprint", "onafterprint"):
                self.assertNotIn(marker, raw, f"{label}: removed print marker {marker!r} present")
            self.assertIsNone(find_by_id(dom, "print"), f"{label}: #print control present")
            css = css_text(dom)
            print_rules = [(media, sel) for media, sel, _ in iter_css_rules(css)
                           if "print" in media.lower()]
            self.assertEqual(print_rules, [], f"{label}: @media print rules present: {print_rules!r}")
            return raw, dom, panel

        # 1) Root page in 待开练 state (before any point/round).
        check_overview(root, "root-待开练", ("总进度", "尚未导入考点"))

        # 2) Import points + plan + open clue; then publish a 待批改 paper-state round.
        p_bad, p_ok = self.add_points([
            point_spec("R19 待复测考点", chapter="第1章 总览", criteria=f"{crit_sentinel} 验收标准"),
            point_spec("R19 已过考点", chapter="第1章 总览"),
        ], course=c)
        self.course_set({"plan_md": "PLAN_R19 计划正文"}, course=c)
        clue_ids = self.clue_add([
            {"content": "CLUE_R19 待确认线索", "chapter": "第1章 总览", "source": "课堂"},
        ], course=c)
        self.assertEqual(len(clue_ids), 1)
        payload = simple_paper("R19 总览轮", [
            part("q1.1", [pt_ref(p_bad, main=True)], prompt="R19 试卷设问一",
                 answer=f"ANSWER {ans_sentinel}", rubric=f"RUBRIC {rub_sentinel}"),
            part("q1.2", [pt_ref(p_ok, main=True)], prompt="R19 试卷设问二",
                 answer=f"ANSWER {ans_sentinel} B", rubric=f"RUBRIC {rub_sentinel} B"),
        ])
        rid, _, _ = self.draft_and_publish(payload, course=c)

        # Root page in 待批改 paper state: no criteria/answer/rubric sentinel leak anywhere.
        raw_paper, dom_paper, panel_paper = check_overview(
            root, "root-待批改",
            ("总进度", "分章进度", "复习计划", "待处理线索", "PLAN_R19", "CLUE_R19"),
        )
        paper_text = panel_paper.visible_text()
        for sentinel in (crit_sentinel, ans_sentinel, rub_sentinel):
            self.assertNotIn(sentinel, paper_text,
                             f"待批改 overview panel leaked sentinel {sentinel!r}")
            self.assertNotIn(sentinel, raw_paper,
                             f"待批改 paper root leaked sentinel {sentinel!r}")

        # 3) Grade -> root 已批改评阅 state, history page views/r1.html, and mistakes page.
        self.grade(rid, [
            gpart("q1.1", [res(p_bad, "有错", ["方法"])],
                  answer_text="R19 作答一", analysis_md="R19 解析一"),
            gpart("q1.2", [res(p_ok, "全对")],
                  answer_text="R19 作答二", analysis_md="R19 解析二"),
        ], course=c)
        full_overview = ("总进度", "待优先回炉", "分章进度", "复习计划", "待处理线索",
                         "PLAN_R19", "CLUE_R19", "待复测", "R19 待复测考点")
        check_overview(root, "root-已批改评阅", full_overview)
        check_overview(self.view_page(rid, c), "views/r1", full_overview)

        mk = self.ok_json("export", "mistakes", "--html", course=c)
        self.assertEqual(mk.get("count"), 1, f"expected one mistake item: {mk!r}")
        mistakes_path = c / "_agent" / "prep" / "views" / "mistakes.html"
        self.assertTrue(mistakes_path.is_file())
        check_overview(mistakes_path, "views/mistakes", full_overview)

        # 4) Overview XSS / placeholder re-injection hardening.
        cx = self.new_course("r19_xss")
        xss_chapter = "第1章 </aside><script>alert('ch')</script>@@overview@@"
        xss_name = "考点<script>alert('name')</script>@@content@@"
        xss_plan = "PLAN_XSS 计划 </aside>@@overview@@@@content@@\n\n<script>alert('plan')</script>"
        xss_clue = "CLUE_XSS 线索</aside><script>alert('clue')</script>"
        [px] = self.add_points([
            point_spec(xss_name, chapter=xss_chapter, weight=3, criteria="XSS_CRIT 不进入总览"),
        ], course=cx)
        self.course_set({"plan_md": xss_plan}, course=cx)
        self.clue_add([
            {"content": xss_clue, "chapter": "第1章 </aside>@@overview@@",
             "source": "<script>alert('src')</script>"},
        ], course=cx)
        payload_x = simple_paper("R19 XSS 轮", [
            part("q1.1", [pt_ref(px, main=True)], prompt="R19 XSS 设问", answer="A", rubric="R"),
        ])
        rid_x, _, _ = self.draft_and_publish(payload_x, course=cx)
        self.grade(rid_x, [gpart("q1.1", [res(px, "全对")], answer_text="作", analysis_md="析")], course=cx)
        for label, path in (("xss-root", self.root_page(cx)), ("xss-view", self.view_page(rid_x, cx))):
            with self.subTest(page=label):
                raw = path.read_text(encoding="utf-8")
                dom = parse_html(raw)
                panel = find_by_id(dom, "overview-panel")
                self.assertIsNotNone(panel, f"{label}: #overview-panel missing")
                self.assertEqual(panel.find_all(tag="details"), [],
                                 f"{label}: overview must contain zero <details>")
                self.assertEqual(panel.find_all(tag="script"), [],
                                 f"{label}: injected <script> element inside overview")
                self.assertNotIn("<script>alert(", raw, f"{label}: unescaped injected script found")
                self.assertNotIn("</aside><script>", raw, f"{label}: unescaped </aside> breakout found")
                self.assertIn("&lt;/aside&gt;", raw, f"{label}: </aside> must be escaped")
                ptext = panel.visible_text()
                self.assertNotIn("XSS_CRIT", ptext, f"{label}: overview leaked criteria sentinel")
                for literal in ("@@overview@@", "@@content@@", "</aside>",
                                "<script>alert('ch')</script>", "<script>alert('name')</script>",
                                "<script>alert('plan')</script>", "<script>alert('clue')</script>",
                                "<script>alert('src')</script>"):
                    self.assertIn(literal, ptext, f"{label}: literal {literal!r} lost from overview text")

        # 5) All-excluded points: overview never says 尚未导入考点; shows non-scope hint + chapter.
        ce = self.new_course("r19_excluded")
        [e1, _e2] = self.add_points([
            point_spec("R19 不考考点", chapter="第2章 全排除", scope="不考", scope_note="超纲"),
            point_spec("R19 了解考点", chapter="第2章 全排除", scope="了解", scope_note="仅了解"),
        ], course=ce)
        panel_e = find_by_id(parse_html(self.root_page(ce).read_text(encoding="utf-8")), "overview-panel")
        self.assertIsNotNone(panel_e, "all-excluded: #overview-panel missing")
        self.assertEqual(panel_e.find_all(tag="details"), [])
        etext = panel_e.visible_text()
        self.assertNotIn("尚未导入考点", etext,
                         "all-excluded points must not be reported as 尚未导入考点")
        self.assertIn("当前无考内考点（另有 2 个考点已标为不考/了解）", etext)
        self.assertIn("第2章 全排除", etext)
        self.assertIn("0/0（2 非考内）", etext)
        # Mixed: an all-excluded chapter stays visible next to an active chapter.
        self.update_points([{"id": e1, "scope": "考内", "chapter": "第1章 考内"}], course=ce)
        panel_e2 = find_by_id(parse_html(self.root_page(ce).read_text(encoding="utf-8")), "overview-panel")
        etext2 = panel_e2.visible_text()
        self.assertNotIn("当前无考内考点", etext2)
        self.assertIn("第1章 考内", etext2)
        self.assertIn("0/1", etext2)
        self.assertIn("第2章 全排除", etext2)
        self.assertIn("0/0（1 非考内）", etext2)

    # ------------------------------------------------------------------
    # R20
    # ------------------------------------------------------------------
    def test_R20_verdict_card_severity_classes_and_dynamic_header(self):
        """R20: .assessment severity classes follow priority; neutral is-ok/analysis CSS; dynamic --header-h nav offset."""
        c = self.new_course("r20")
        pa, pb = self.add_points([
            point_spec("R20 考点甲", weight=2),
            point_spec("R20 考点乙", weight=2),
        ], course=c)
        payload = simple_paper("R20 判定轮", [
            part("q1.1", [pt_ref(pa, main=True)], prompt="单考点全对", answer="A1", rubric="R1"),
            part("q1.2", [pt_ref(pa, main=True)], prompt="单考点未做", answer="A2", rubric="R2"),
            part("q1.3", [pt_ref(pa, main=True)], prompt="单考点废题", answer="A3", rubric="R3"),
            part("q1.4", [pt_ref(pa, main=True)], prompt="单考点非独立", answer="A4", rubric="R4"),
            part("q1.5", [pt_ref(pa, main=True)], prompt="单考点粗心", answer="A5", rubric="R5"),
            part("q1.6", [pt_ref(pa, main=True)], prompt="单考点有错", answer="A6", rubric="R6"),
            part("q1.7", [pt_ref(pa, main=True), pt_ref(pb, main=False)], prompt="多考点全对+粗心",
                 answer="A7", rubric="R7"),
            part("q1.8", [pt_ref(pa, main=True), pt_ref(pb, main=False)], prompt="多考点粗心+有错",
                 answer="A8", rubric="R8"),
            part("q1.9", [pt_ref(pa, main=True), pt_ref(pb, main=False)], prompt="多考点未做+废题",
                 answer="A9", rubric="R9"),
            part("q1.10", [pt_ref(pa, main=True), pt_ref(pb, main=False)], prompt="多考点非独立+全对",
                 answer="A10", rubric="R10"),
            part("q1.11", [pt_ref(pa, main=True), pt_ref(pb, main=False)], prompt="多考点废题+非独立",
                 answer="A11", rubric="R11"),
            part("q1.12", [pt_ref(pa, main=True), pt_ref(pb, main=False)], prompt="多考点全对+未做",
                 answer="A12", rubric="R12"),
        ])
        rid, _, _ = self.draft_and_publish(payload, course=c)
        self.grade(rid, [
            gpart("q1.1", [res(pa, "全对")]),
            gpart("q1.2", [res(pa, "未做")]),
            gpart("q1.3", [res(pa, "废题")]),
            gpart("q1.4", [res(pa, "非独立")]),
            gpart("q1.5", [res(pa, "粗心", ["计算"])]),
            gpart("q1.6", [res(pa, "有错", ["方法"])]),
            gpart("q1.7", [res(pa, "全对"), res(pb, "粗心", ["审题"])]),
            gpart("q1.8", [res(pa, "粗心", ["计算"]), res(pb, "有错", ["原理"])]),
            gpart("q1.9", [res(pa, "未做"), res(pb, "废题")]),
            gpart("q1.10", [res(pa, "非独立"), res(pb, "全对")]),
            gpart("q1.11", [res(pa, "废题"), res(pb, "非独立")]),
            gpart("q1.12", [res(pa, "全对"), res(pb, "未做")]),
        ], course=c)
        expected = {
            "q1.1": "is-ok", "q1.2": "is-skip", "q1.3": "is-void",
            "q1.4": "is-dep", "q1.5": "is-slip", "q1.6": "is-err",
            "q1.7": "is-slip", "q1.8": "is-err", "q1.9": "is-void",
            "q1.10": "is-dep", "q1.11": "is-dep", "q1.12": "is-skip",
        }
        severity_classes = {"is-ok", "is-slip", "is-err", "is-dep", "is-void", "is-skip"}
        for label, path in (("view", self.view_page(rid, c)), ("root", self.root_page(c))):
            raw = path.read_text(encoding="utf-8")
            dom = parse_html(raw)
            for pkey, want in expected.items():
                with self.subTest(page=label, part=pkey):
                    sec = find_part_section(dom, pkey)
                    cards = sec.find_all(cls="assessment")
                    self.assertEqual(len(cards), 1,
                                     f"{label} {pkey}: expected exactly one .assessment card")
                    got = severity_classes & set(cards[0].classes())
                    self.assertEqual(got, {want},
                                     f"{label} {pkey}: severity class mismatch; classes={cards[0].classes()}")
            css = css_text(dom)
            rules = iter_css_rules(css)
            # .assessment.is-ok must be neutral gray-white, never the old pale-green #f5faf8.
            self.assertNotIn("#f5faf8", css.lower(),
                             f"{label}: old pale-green is-ok colour still present")
            ok_rules = [decl for _, sel, decl in rules if re.search(r"\.assessment\.is-ok\b", sel)]
            self.assertTrue(ok_rules, f"{label}: CSS .assessment.is-ok rule missing")
            bg_vals = []
            for decl in ok_rules:
                m = re.search(r"(?:^|[;{\s])background\s*:\s*([^;]+)", decl)
                if m:
                    bg_vals.append(m.group(1).strip().lower())
            self.assertTrue(bg_vals, f"{label}: .assessment.is-ok has no background: {ok_rules!r}")
            neutral = {"#fafbfc", "#f9fafb", "#f8fafc", "#fafafa", "#fbfbfb", "#fff", "#ffffff"}
            self.assertTrue(any(v in neutral for v in bg_vals),
                            f"{label}: .assessment.is-ok background must be neutral gray-white, got {bg_vals}")
            # .analysis left border is neutral, never hard-coded var(--accent).
            analysis_rules = [(sel, decl) for _, sel, decl in rules if re.search(r"\.analysis\b", sel)]
            self.assertTrue(analysis_rules, f"{label}: CSS .analysis rules missing")
            base_analysis = [decl for sel, decl in analysis_rules
                             if re.sub(r"\s+", "", sel) == ".analysis"]
            self.assertTrue(base_analysis, f"{label}: base .analysis rule missing")
            self.assertRegex(base_analysis[0], r"border-left\s*:",
                             f"{label}: base .analysis must define a neutral left border")
            for sel, decl in analysis_rules:
                compact = re.sub(r"\s+", "", decl).lower()
                if "border-left" in compact:
                    self.assertNotIn("var(--accent)", compact,
                                     f"{label}: .analysis border-left still uses var(--accent): {sel}")
            # Dynamic header height var + nav sticky offset calc.
            nav_rules = [decl for _, sel, decl in rules if re.search(r"(^|,)\s*nav\b", sel)]
            self.assertTrue(nav_rules, f"{label}: CSS nav rules missing")
            self.assertTrue(
                any(re.search(r"calc\(\s*var\(--header-h", decl) for decl in nav_rules),
                f"{label}: nav rule must use calc(var(--header-h...)): {nav_rules!r}")
            scripts = all_scripts_text(dom)
            self.assertIn("--header-h", scripts, f"{label}: --header-h JS missing")
            self.assertRegex(scripts, r"setProperty\(\s*['\"]--header-h['\"]",
                             f"{label}: JS must set --header-h dynamically")
            self.assertIn("offsetHeight", scripts, f"{label}: header.offsetHeight missing")
            self.assertIn("resize", scripts, f"{label}: resize listener for --header-h missing")
            main_js = script_texts(dom)[-1]
            self.assertRegex(
                main_js,
                r"function\s+headerH\s*\(\s*\)\s*\{\s*return\s+header\s*\?\s*header\.offsetHeight\s*:\s*64\s*;?\s*\}",
                f"{label}: headerH() helper missing or malformed")
            filter_m = re.search(r"function\s+filter\s*\(\s*\)\s*\{([\s\S]*?)\n\}", main_js)
            self.assertIsNotNone(filter_m, f"{label}: filter() function missing")
            self.assertRegex(filter_m.group(1), r"syncHeaderHeight\s*\(\s*\)",
                             f"{label}: filter() must call syncHeaderHeight()")
            toggle_m = re.search(r"toggle\.onclick\s*=\s*\(\)\s*=>\s*\{([\s\S]*?)\n\};", main_js)
            self.assertIsNotNone(toggle_m, f"{label}: toggle.onclick handler missing")
            tb = toggle_m.group(1)
            tb_compact = re.sub(r"\s+", "", tb)
            self.assertIn("syncHeaderHeight()", tb,
                          f"{label}: toggle.onclick must call syncHeaderHeight()")
            self.assertIn("headerH()+24", tb_compact,
                          f"{label}: toggle.onclick anchor threshold must use headerH()+24")
            self.assertNotIn("bottom>120", tb_compact,
                             f"{label}: toggle.onclick still hardcodes 120")
            self.assertLess(tb.index("classList.toggle('plain')"), tb.index("syncHeaderHeight()"),
                            f"{label}: syncHeaderHeight must run after classList.toggle")
            self.assertLess(tb.index("filter()"), tb.index("syncHeaderHeight()"),
                            f"{label}: syncHeaderHeight must run after filter()")
            self.assertLess(tb.index("syncHeaderHeight()"), tb.index("headerH()+24"),
                            f"{label}: syncHeaderHeight must run before anchor calculation")
            locate_m = re.search(r"function\s+locate\s*\(\s*\)\s*\{([\s\S]*?)\n\}", main_js)
            self.assertIsNotNone(locate_m, f"{label}: locate() function missing")
            lb_compact = re.sub(r"\s+", "", locate_m.group(1))
            self.assertIn("headerH()+48", lb_compact,
                          f"{label}: locate() threshold must use headerH()+48")
            self.assertNotIn(">145", lb_compact,
                             f"{label}: locate() still hardcodes 145")
            self.assertNotIn("bottom>120", main_js, f"{label}: hardcoded 120 scroll threshold remains")
            self.assertNotIn(">145", main_js, f"{label}: hardcoded 145 scroll threshold remains")
