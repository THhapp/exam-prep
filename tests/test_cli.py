"""T10-T13, T15-T17 and A01-A04, A09-A13: CLI contracts, validation and artifacts."""
from __future__ import annotations

import ast
import base64
import contextlib
import copy
import io
import json
import os
import re
import shutil
import sqlite3
import subprocess
import sys
import tempfile
import threading
import time
import types
from pathlib import Path
from unittest import mock

try:
    from .helpers import (
        PREP_SCRIPT, PrepTestCase, norm_id, norm_ids, db_path, fmt_cli, point_spec, pt_ref, part,
        simple_paper, single_point_paper, res, gpart, contains_marker,
        find_part_dicts, grade_row_value, write_bytes,
        find_part_section,
        unique_png_bytes, unique_jpg_bytes, parse_html, html_text, decoded_images,
        find_meta_csp, find_by_id, all_scripts_text, tree_hashes, sha256_file,
        sha256_bytes, ids_of_queue, json_text,
    )
except ImportError:
    from helpers import (
        PREP_SCRIPT, PrepTestCase, norm_id, norm_ids, db_path, fmt_cli, point_spec, pt_ref, part,
        simple_paper, single_point_paper, res, gpart, contains_marker,
        find_part_dicts, grade_row_value, write_bytes,
        find_part_section,
        unique_png_bytes, unique_jpg_bytes, parse_html, html_text, decoded_images,
        find_meta_csp, find_by_id, all_scripts_text, tree_hashes, sha256_file,
        sha256_bytes, ids_of_queue, json_text,
    )


def db_rows_by_key(rows):
    return {(r["part_key"], norm_id(r["point_id"])): r for r in rows}


def parse_json_col(value):
    if isinstance(value, str):
        try:
            return json.loads(value)
        except Exception:
            return value
    return value


def load_engine():
    """Import the engine package in-process for deterministic hook-based tests."""
    scripts = str(PREP_SCRIPT.parent)
    if scripts not in sys.path:
        sys.path.insert(0, scripts)
    import importlib
    return importlib.import_module("_prep.store"), importlib.import_module("_prep.rounds")


class _OneRowCursor:
    def __init__(self, row):
        self._row = row
        self.rowcount = -1

    def fetchone(self):
        return self._row


class _NoopCursor:
    rowcount = -1

    def fetchone(self):
        return None


class _StaleReadConn:
    """Deterministic interleaving hook: skips the write lock, hands back the stale
    row snapshot read before the hook, and lets another connection commit in between."""

    _ROUNDS_SELECT = re.compile(r"^select\s+\*\s+from\s+rounds\s+where\s+id\s*=\s*\?\s*$", re.I)

    def __init__(self, real, on_stale_read):
        self._real = real
        self._on_stale_read = on_stale_read
        self._armed = True

    def execute(self, sql, parameters=()):
        stripped = sql.strip()
        if stripped.upper() == "BEGIN IMMEDIATE":
            return _NoopCursor()
        if self._armed and self._ROUNDS_SELECT.match(stripped):
            self._armed = False
            stale = self._real.execute(sql, parameters).fetchone()
            self._on_stale_read()
            return _OneRowCursor(stale)
        return self._real.execute(sql, parameters)

    @property
    def in_transaction(self):
        return self._real.in_transaction

    def commit(self):
        return self._real.commit()

    def rollback(self):
        return self._real.rollback()

    def close(self):
        return self._real.close()

    def __getattr__(self, name):
        return getattr(self._real, name)


class CliTests(PrepTestCase):

    # ------------------------------------------------------------------
    # T10
    # ------------------------------------------------------------------
    def test_T10_first_grade_missing_duplicate_extra_rolls_back(self):
        """T10: first grade missing point / duplicate key / extra part all roll back atomically."""
        c = self.new_course("t10")
        a, b, cc = self.add_points([
            point_spec("甲"), point_spec("乙"), point_spec("丙"),
        ], course=c)
        payload = simple_paper("T10 轮", [
            part("q1.1", [pt_ref(a, main=True), pt_ref(b, main=False)],
                 prompt="多考点小问", answer="A11", rubric="R11"),
            part("q1.2", [pt_ref(cc, main=True)], prompt="单考点小问", answer="A12", rubric="R12"),
        ])
        rid, _, _ = self.draft_and_publish(payload, course=c)

        def valid():
            return [
                gpart("q1.1", [res(a, "全对"), res(b, "全对")], answer_text="作1", analysis_md="析1"),
                gpart("q1.2", [res(cc, "全对")], answer_text="作2", analysis_md="析2"),
            ]

        # 1) missing one associated point B
        parts = valid()
        parts[0]["results"] = [res(a, "全对")]
        r = self.grade_fail(rid, parts, course=c)
        self.assert_mentions(r.combined, "q1.1")
        self.assert_mentions(r.combined, str(b), f"p{b}")
        self.assertEqual(self.db_grades(rid, course=c), [])
        self.assertEqual(self.db_round(rid, course=c)["state"], "待批改")
        self.assertFalse(self.view_page(rid, c).exists())

        # 2) duplicate key inside a part
        parts = valid()
        parts[0]["results"] = [res(a, "全对"), res(a, "全对")]
        r = self.grade_fail(rid, parts, course=c)
        self.assert_mentions(r.combined, "q1.1", str(a), "重复", "duplicate")
        self.assertEqual(self.db_grades(rid, course=c), [])
        self.assertEqual(self.db_round(rid, course=c)["state"], "待批改")

        # 3) extra nonexistent part
        parts = valid() + [gpart("q9.9", [res(a, "全对")], answer_text="多余", analysis_md="多")]
        r = self.grade_fail(rid, parts, course=c)
        self.assert_mentions(r.combined, "q9.9")
        self.assertEqual(self.db_grades(rid, course=c), [])
        self.assertEqual(self.db_round(rid, course=c)["state"], "待批改")

        # 4) extra nonexistent point inside an existing part
        parts = valid()
        parts[0]["results"] = [res(a, "全对"), res(b, "全对"), res(9999, "全对")]
        r = self.grade_fail(rid, parts, course=c)
        self.assert_mentions(r.combined, "9999", "q1.1")
        self.assertEqual(self.db_grades(rid, course=c), [])
        self.assertEqual(self.db_round(rid, course=c)["state"], "待批改")
        self.assertFalse(self.view_page(rid, c).exists())

        # Valid full submission now succeeds with exactly 3 rows (proof of no partial writes).
        out = self.grade(rid, valid(), course=c)
        self.assertEqual(out.get("state"), "已批改")
        rows = self.db_grades(rid, course=c)
        self.assertEqual(len(rows), 3)
        self.assertEqual({(r["part_key"], norm_id(r["point_id"])) for r in rows},
                         {("q1.1", a), ("q1.1", b), ("q1.2", cc)})
        self.assertTrue(self.view_page(rid, c).is_file())

    # ------------------------------------------------------------------
    # T11
    # ------------------------------------------------------------------
    def test_T11_partial_regrade_omitted_answer_preserves_others(self):
        """T11: partial regrade omitting answer_text leaves other fields/parts untouched; revalidates."""
        c = self.new_course("t11")
        a, b, cc = self.add_points([point_spec("甲"), point_spec("乙"), point_spec("丙")], course=c)
        ref = write_bytes(self.tmp / "t11_src" / "page1.png", unique_png_bytes(111))
        payload = simple_paper("T11 轮", [
            part("q1.1", [pt_ref(a, main=True), pt_ref(b, main=False)],
                 prompt="多考点", answer="STD11", rubric="RUB11"),
            part("q1.2", [pt_ref(cc, main=True)], prompt="单考点", answer="STD12", rubric="RUB12"),
        ])
        rid, _, _ = self.draft_and_publish(payload, course=c)
        self.grade(rid, [
            gpart("q1.1", [res(a, "全对"), res(b, "有错", ["原理"])],
                  answer_text="Q11_ORIGINAL_ANSWER", answer_refs=[ref.as_posix()],
                  analysis_md="Q11_ORIGINAL_ANALYSIS"),
            gpart("q1.2", [res(cc, "全对")],
                  answer_text="Q12_ORIGINAL_ANSWER", analysis_md="Q12_ORIGINAL_ANALYSIS"),
        ], course=c)

        before_rows = db_rows_by_key(self.db_grades(rid, course=c))
        before_round = self.db_round(rid, course=c)

        # Local regrade: only one result changes; answer_text/answer_refs omitted.
        self.grade(rid, [{
            "part": "q1.1",
            "analysis_md": "Q11_NEW_ANALYSIS",
            "results": [{"point_id": a, "result": "粗心", "causes": ["计算"]}],
        }], course=c)

        after_rows = db_rows_by_key(self.db_grades(rid, course=c))
        self.assertEqual(set(after_rows), set(before_rows))
        # q1.1 shared fields updated on all rows while omitted answer/refs are preserved.
        for key in (("q1.1", a), ("q1.1", b)):
            row = after_rows[key]
            self.assertEqual(row["answer_text"], "Q11_ORIGINAL_ANSWER")
            self.assertEqual(row["answer_refs_json"], before_rows[key]["answer_refs_json"])
            self.assertEqual(row["analysis_md"], "Q11_NEW_ANALYSIS")
            self.assertEqual(int(row["is_main"]), int(before_rows[key]["is_main"]))
            self.assertEqual(int(row["is_objective"]), int(before_rows[key]["is_objective"]))
        self.assertEqual(after_rows[("q1.1", a)]["result"], "粗心")
        self.assertEqual(parse_json_col(after_rows[("q1.1", a)]["causes_json"]), ["计算"])
        # untouched row B keeps result/causes, row C / q1.2 untouched field-for-field.
        self.assertEqual(after_rows[("q1.1", b)]["result"], "有错")
        self.assertEqual(after_rows[("q1.1", b)]["causes_json"], before_rows[("q1.1", b)]["causes_json"])
        for key in (("q1.2", cc),):
            self.assertEqual(after_rows[key], before_rows[key], f"untouched row {key} drifted")

        # Merged whole-round validation still rejects invalid 粗心 with ability cause.
        snap = self.snapshot(c)
        r = self.grade_fail(rid, [gpart("q1.2", [res(cc, "粗心", ["原理"])],
                                        answer_text="ignored", analysis_md="ignored")], course=c)
        self.assert_mentions(r.combined, "causes", "错因", "粗心")
        self.assertEqual(self.snapshot(c), snap)

        after_round = self.db_round(rid, course=c)
        for col in ("publish_seq", "published_at", "graded_at", "created_at", "state"):
            self.assertEqual(after_round[col], before_round[col])

    # ------------------------------------------------------------------
    # T12
    # ------------------------------------------------------------------
    def test_T12_correction_effective_answer_rubric_erratum(self):
        """T12: correction on first grade and regrade keeps frozen originals; effective/erratum in show/HTML/export."""
        c = self.new_course("t12")
        a, b = self.add_points([point_spec("甲"), point_spec("乙")], course=c)
        payload = simple_paper("T12 勘误轮", [
            part("q1.1", [pt_ref(a, main=True)], prompt="STEM_GAMMA_PROMPT",
                 answer="ORIG_ANS_ALPHA", rubric="ORIG_RUBRIC_BETA"),
            part("q1.2", [pt_ref(b, main=True)], prompt="STEM_Q12_PROMPT",
                 answer="ORIG_ANS_Q12", rubric="ORIG_RUBRIC_Q12"),
        ], stem="T12_STEM_ROOT_MARKER")
        rid, _, _ = self.draft_and_publish(payload, course=c)
        paper_json_before = self.db_round(rid, course=c)["paper_json"]

        # First-grade correction: modify rubric only.
        self.grade(rid, [
            gpart("q1.1", [res(a, "有错", ["方法"])], answer_text="作答11", analysis_md="解析11",
                  correction={"rubric": "NEW_RUBRIC_DELTA", "erratum": "ERRATUM_ONE_EPS"}),
            gpart("q1.2", [res(b, "有错", ["方法"])], answer_text="作答12", analysis_md="解析12"),
        ], course=c)
        paper_after_first = self.db_round(rid, course=c)["paper_json"]

        # Regrade q1.2: result change + correction modifying answer only.
        self.grade(rid, [gpart(
            "q1.2", [res(b, "粗心", ["计算"])],
            answer_text="作答12",
            analysis_md="改判为粗心",
            correction={"answer": "NEW_ANSWER_ZETA", "erratum": "ERRATUM_TWO_ETA"},
        )], course=c)

        # DB frozen paper_json still has original answer/rubric/stem; corrections stored separately.
        paper_obj = json.loads(self.db_round(rid, course=c)["paper_json"])
        p11 = find_part_dicts(paper_obj, "q1.1")[0]
        p12 = find_part_dicts(paper_obj, "q1.2")[0]
        self.assertEqual(p11.get("answer"), "ORIG_ANS_ALPHA")
        self.assertEqual(p11.get("rubric"), "ORIG_RUBRIC_BETA")
        self.assertEqual(p12.get("answer"), "ORIG_ANS_Q12")
        self.assertEqual(p12.get("rubric"), "ORIG_RUBRIC_Q12")
        self.assertEqual(p11.get("prompt"), "STEM_GAMMA_PROMPT")
        self.assertEqual(p12.get("prompt"), "STEM_Q12_PROMPT")
        self.assertIn("T12_STEM_ROOT_MARKER", paper_json_before)
        self.assertIn("ORIG_ANS_Q12", paper_after_first)

        # show JSON: original frozen strings AND effective values + errata are all queryable.
        shown = self.show(rid, course=c)
        shown_dump = json_text(shown)
        for marker in (
            "ORIG_ANS_ALPHA", "ORIG_RUBRIC_BETA", "ORIG_ANS_Q12", "ORIG_RUBRIC_Q12",
            "NEW_RUBRIC_DELTA", "ERRATUM_ONE_EPS", "NEW_ANSWER_ZETA", "ERRATUM_TWO_ETA",
            "STEM_GAMMA_PROMPT", "T12_STEM_ROOT_MARKER",
        ):
            self.assertIn(marker, shown_dump, f"round show missing {marker}")

        # HTML (view + root): effective rubric/answer + erratum in .erratum nodes; stem unchanged.
        for path in (self.view_page(rid, c), self.root_page(c)):
            dom = parse_html(path.read_text(encoding="utf-8"))
            errata = [n for n in dom.descendants() if n.has_class("erratum")]
            self.assertEqual(len(errata), 2, f"expected 2 erratum blocks in {path.name}")
            errata_text = " ".join(n.text() for n in errata)
            self.assertIn("ERRATUM_ONE_EPS", errata_text)
            self.assertIn("ERRATUM_TWO_ETA", errata_text)
            self.assertIn("勘误", errata_text)
            s11 = self._section(dom, "q1.1")
            s12 = self._section(dom, "q1.2")
            self.assertIn("NEW_RUBRIC_DELTA", s11.visible_text())
            self.assertIn("NEW_ANSWER_ZETA", s12.visible_text())
            self.assertIn("STEM_GAMMA_PROMPT", dom.visible_text())
            self.assertIn("T12_STEM_ROOT_MARKER", dom.visible_text())

        # export feedback: vertical markdown with effective answer/rubric/erratum and unchanged stem.
        fb = self.export_text("feedback", "--round", str(rid), course=c)
        for marker in ("NEW_RUBRIC_DELTA", "ERRATUM_ONE_EPS", "NEW_ANSWER_ZETA",
                       "ERRATUM_TWO_ETA", "STEM_GAMMA_PROMPT", "ORIG_RUBRIC_Q12"):
            self.assertIn(marker, fb, f"export feedback missing {marker}")

        # export mistakes: effective answer/erratum consistent.
        mk = self.export_text("mistakes", course=c)
        for marker in ("ORIG_ANS_ALPHA", "ERRATUM_ONE_EPS", "NEW_ANSWER_ZETA",
                       "ERRATUM_TWO_ETA", "STEM_GAMMA_PROMPT"):
            self.assertIn(marker, mk, f"export mistakes missing {marker}")

    def _section(self, dom, part_key):
        return find_part_section(dom, part_key)

    # ------------------------------------------------------------------
    # T13
    # ------------------------------------------------------------------
    def test_T13_split_or_publish_inactive_criteria_rejected(self):
        """T13: split point referenced by 待批改 or publish paper referencing split/empty-criteria main point rejected."""
        c = self.new_course("t13")
        a, cc, d = self.add_points([
            point_spec("待批引用点"),
            point_spec("将被拆分点"),
            point_spec("待清空标准点", criteria="初始非空验收标准"),
        ], course=c)
        r1, _, _ = self.draft_and_publish(
            single_point_paper("T13 待批轮", a, main=True, part_key="q1.1"), course=c)
        snap_before = self.snapshot(c)
        r = self.expect_fail("point", "split", str(a), obj=[
            {"name": "子点1", "criteria": "子验收1"},
            {"name": "子点2", "criteria": "子验收2"},
        ], course=c)
        self.assert_mentions(r.combined, str(a), f"p{a}")
        self.assertEqual(self.snapshot(c), snap_before, "rejected split must not modify DB")
        self.assertEqual(self.point(a, course=c)["status"], "有效")

        # Withdraw pending round; drafts do not block split.
        self.delete_round(r1, course=c)
        draft_r2 = self.draft(simple_paper("T13 已拆引用草稿", [
            part("q1.1", [pt_ref(cc, main=True)], prompt="引用将被拆分点", answer="A", rubric="R"),
        ]), course=c)
        r2 = norm_id(draft_r2["round_id"])
        split_resp = self.split_point(cc, [
            {"name": "子C1", "criteria": "子C验收1"},
            {"name": "子C2", "criteria": "子C验收2"},
        ], course=c)
        self.assertEqual(norm_id(split_resp["parent_id"]), cc)
        self.assertEqual(len(split_resp["children"]), 2)
        self.assertEqual(self.point(cc, course=c)["status"], "已拆分")

        r = self.expect_fail("round", "publish", str(r2), course=c)
        self.assert_mentions(r.combined, "q1.1")
        self.assert_mentions(r.combined, str(cc), f"p{cc}")
        row = self.db_round(r2, course=c)
        self.assertEqual(row["state"], "草稿")
        self.assertIsNone(row["publish_seq"])

        # Empty-criteria main point cannot be published: draft succeeds while criteria is
        # non-empty, then clearing criteria on the draft-only point is legal but publish must
        # revalidate and reject atomically.
        draft_r3 = self.draft(simple_paper("T13 空标准草稿", [
            part("q1.1", [pt_ref(d, main=True)], prompt="引用空标准点", answer="A", rubric="R"),
        ]), course=c)
        r3 = norm_id(draft_r3["round_id"])
        self.assertEqual(draft_r3.get("state"), "草稿")
        row3 = self.db_round(r3, course=c)
        self.assertEqual(row3["state"], "草稿")
        self.assertIsNone(row3["publish_seq"])
        self.update_points([{"id": d, "criteria": ""}], course=c)
        self.assertEqual(self.point(d, course=c)["criteria"], "")
        r = self.expect_fail("round", "publish", str(r3), course=c)
        self.assert_mentions(r.combined, "q1.1")
        self.assert_mentions(r.combined, str(d), f"p{d}")
        row3 = self.db_round(r3, course=c)
        self.assertEqual(row3["state"], "草稿")
        self.assertIsNone(row3["publish_seq"])
        self.assertEqual([x for x in self.db_rounds(course=c) if x["state"] == "待批改"], [])

    # ------------------------------------------------------------------
    # T15
    # ------------------------------------------------------------------
    def test_T15_page_write_failure_then_show_html_recovery(self):
        """T15: simulated os.replace failure after grade commits DB; round show <id> --html rebuilds losslessly."""
        c = self.new_course("t15")
        [pid] = self.add_points([point_spec("恢复考点")], course=c)
        rid, _, _ = self.draft_and_publish(simple_paper("T15 恢复轮", [
            part("q1.1", [pt_ref(pid, main=True)], prompt="T15_PROMPT",
                 answer="T15_STD_ANSWER", rubric="T15_RUBRIC"),
        ]), course=c)

        block = self.view_page(rid, c)
        self.assertFalse(block.exists())
        block.mkdir()  # target is a directory -> os.replace must fail

        r = self.run_cli("round", "grade", str(rid), obj={"parts": [
            gpart("q1.1", [res(pid, "全对")], answer_text="T15_USER_ANSWER",
                  analysis_md="T15_ANALYSIS_MARKER"),
        ]}, course=c)
        self.assertNotEqual(r.returncode, 0, "grade must report page-write failure\n" + fmt_cli(r))
        self.assertIn("--html", r.stderr)
        self.assertRegex(r.stderr, r"round\s+show")

        # DB action was committed before HTML write.
        row = self.db_round(rid, course=c)
        self.assertEqual(row["state"], "已批改")
        self.assertIsNotNone(row["graded_at"])
        rows = self.db_grades(rid, course=c)
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]["answer_text"], "T15_USER_ANSWER")

        block.rmdir()
        snap = self.snapshot(c)
        self.ok("round", "show", str(rid), "--html", course=c)
        self.assertEqual(self.snapshot(c), snap, "recovery must not mutate DB")

        view = self.view_page(rid, c)
        self.assertTrue(view.is_file())
        view_txt = view.read_text(encoding="utf-8")
        for marker in ("T15_USER_ANSWER", "T15_ANALYSIS_MARKER", "T15_STD_ANSWER", "T15_RUBRIC"):
            self.assertIn(marker, view_txt)
        root_txt = self.root_page(c).read_text(encoding="utf-8")
        for marker in ("T15_USER_ANSWER", "T15_ANALYSIS_MARKER", "T15_STD_ANSWER"):
            self.assertIn(marker, root_txt)

    # ------------------------------------------------------------------
    # T16
    # ------------------------------------------------------------------
    def test_T16_images_copied_to_assets_and_survive_source_delete(self):
        """T16: question image + multi-page answer_refs are SHA-copied to assets, survive delete, and Scheme A gates HTML inline."""
        c = self.new_course("t16")
        [pid] = self.add_points([point_spec("图片考点", weight=2)], course=c)
        src_dir = self.tmp / "t16_src"
        q_bytes = unique_png_bytes(161)
        p1_bytes = unique_png_bytes(162)
        p2_bytes = unique_jpg_bytes(163)
        p3_bytes = unique_png_bytes(164)
        p4_bytes = unique_jpg_bytes(165)
        q_src = write_bytes(src_dir / "question.png", q_bytes)
        p1_src = write_bytes(src_dir / "page1.png", p1_bytes)
        p2_src = write_bytes(src_dir / "page2.jpg", p2_bytes)
        p3_src = write_bytes(src_dir / "pure_page1.png", p3_bytes)
        p4_src = write_bytes(src_dir / "pure_page2.jpg", p4_bytes)

        q_name = sha256_bytes(q_bytes)[:16] + ".png"
        p1_name = sha256_bytes(p1_bytes)[:16] + ".png"
        p2_name = sha256_bytes(p2_bytes)[:16] + ".jpg"
        p3_name = sha256_bytes(p3_bytes)[:16] + ".png"
        p4_name = sha256_bytes(p4_bytes)[:16] + ".jpg"

        payload = simple_paper("T16 图片轮", [
            part("q1.1", [pt_ref(pid, main=True)], prompt="看图作答（有文字作答）", answer="A1", rubric="R1"),
            part("q1.2", [pt_ref(pid, main=True)], prompt="看图作答（纯图无文字）", answer="A2", rubric="R2"),
        ], images=[q_src.as_posix()])
        rid, d, _ = self.draft_and_publish(payload, course=c)
        self.assertIn("warnings", d)
        self.grade(rid, [
            gpart("q1.1", [res(pid, "全对")], answer_text="作答", analysis_md="解析",
                  answer_refs=[p1_src.as_posix(), p2_src.as_posix()]),
            gpart("q1.2", [res(pid, "全对")], answer_text="", analysis_md="纯图解析",
                  answer_refs=[p3_src.as_posix(), p4_src.as_posix()]),
        ], course=c)

        assets = self.assets_dir(c)
        for name, data in ((q_name, q_bytes), (p1_name, p1_bytes), (p2_name, p2_bytes),
                           (p3_name, p3_bytes), (p4_name, p4_bytes)):
            f = assets / name
            self.assertTrue(f.is_file(), f"asset {name} missing; assets={list(assets.iterdir())}")
            self.assertEqual(f.read_bytes(), data)

        # Delete all source images; show/pages must still resolve them from assets.
        shutil.rmtree(src_dir)
        expected_refs = {"q1.1": [p1_name, p2_name], "q1.2": [p3_name, p4_name]}
        for label, shown in (("show", self.show(rid, course=c)),
                             ("show --for-grade", self.show(rid, "--for-grade", course=c))):
            dump = json_text(shown)
            for name in (q_name, p1_name, p2_name, p3_name, p4_name):
                self.assertIn(name, dump, f"{label}: asset name {name} missing from show JSON")
            rows = shown.get("existing_grades") or []
            for pkey, want_refs in expected_refs.items():
                part_rows = [r for r in rows if (r.get("part_key") or r.get("part")) == pkey]
                self.assertTrue(part_rows, f"{label}: existing_grades missing {pkey}: {rows!r}")
                for row in part_rows:
                    refs = grade_row_value(row, "answer_refs")
                    if isinstance(refs, str):
                        refs = parse_json_col(refs)
                    self.assertEqual(list(refs or []), want_refs,
                                     f"{label}: {pkey} answer_refs mismatch")

        # DB answer_refs_json keeps both pages for each part.
        db_refs = {}
        for row in self.db_grades(rid, course=c):
            db_refs[row["part_key"]] = parse_json_col(row["answer_refs_json"])
        self.assertEqual(db_refs.get("q1.1"), [p1_name, p2_name])
        self.assertEqual(db_refs.get("q1.2"), [p3_name, p4_name])

        for path in (self.view_page(rid, c), self.root_page(c)):
            dom = parse_html(path.read_text(encoding="utf-8"))
            decoded = decoded_images(dom)
            self.assertIn(q_bytes, decoded, f"question image bytes not inlined in {path.name}")
            # Scheme A: q1.1 has answer_text -> its two answer pages are NOT inlined.
            s11 = find_part_section(dom, "q1.1")
            self.assertNotIn(p1_bytes, decoded,
                             f"text-bearing q1.1 must not inline page1 in {path.name}")
            self.assertNotIn(p2_bytes, decoded,
                             f"text-bearing q1.1 must not inline page2 in {path.name}")
            self.assertNotIn(p1_bytes, decoded_images(s11))
            self.assertNotIn(p2_bytes, decoded_images(s11))
            # Pure-image q1.2 (answer_text="") still inlines both answer pages.
            s12 = find_part_section(dom, "q1.2")
            s12_decoded = decoded_images(s12)
            self.assertIn(p3_bytes, decoded, f"pure-image page1 not inlined in {path.name}")
            self.assertIn(p4_bytes, decoded, f"pure-image page2 not inlined in {path.name}")
            self.assertIn(p3_bytes, s12_decoded,
                          f"pure-image page1 not inside q1.2 section in {path.name}")
            self.assertIn(p4_bytes, s12_decoded,
                          f"pure-image page2 not inside q1.2 section in {path.name}")
            for img in dom.find_all(tag="img"):
                src = img.attrs.get("src")
                if src is None:
                    continue
                self.assertTrue(src.startswith("data:image/"),
                                f"non-inline image src in {path.name}: {src[:80]!r}")

    # ------------------------------------------------------------------
    # T17
    # ------------------------------------------------------------------
    def test_T17_validation_redlines_and_json_stdout(self):
        """T17: control chars rejected; math tab/CR warn; \\n kept; 粗心 ability cause rejected; prefs cap; uninitialized status."""
        # Uninitialized status: explicit JSON, exit 0, never creates DB.
        empty = self.tmp / "t17_empty"
        empty.mkdir()
        r = self.run_cli("status", "--json", course=empty)
        self.assertEqual(r.returncode, 0, fmt_cli(r))
        data = r.json()
        self.assertIs(data.get("initialized"), False)
        self.assertTrue(str(data.get("next", "")).startswith("prep init --name"))
        self.assertFalse((empty / "_agent").exists())
        self.assertEqual(list(empty.iterdir()), [])
        rt = self.run_cli("status", course=empty)
        self.assertEqual(rt.returncode, 0)
        self.assertIn(
            "尚未建库（未找到 _agent/prep/prep.db）。默认先核对材料与考试范围，获确认或明确授权后再初始化。",
            rt.stdout,
        )
        self.assertFalse((empty / "_agent").exists(), "text status on uninitialized course must not create DB")
        self.assertEqual(list(empty.iterdir()), [])

        c = self.new_course("t17")
        [pid] = self.add_points([point_spec("红线考点")], course=c)

        # Illegal control characters rejected with field location.
        r = self.expect_fail("course", "set", obj={"exam_notes": "bad\x0cform"}, course=c)
        self.assert_mentions(r.combined, "exam_notes", "考情")
        r = self.expect_fail("course", "set", obj={"exam_notes": "bad\x08back"}, course=c)
        self.assert_mentions(r.combined, "exam_notes", "考情")
        r = self.expect_fail("round", "draft", obj=simple_paper("T17 控制符", [
            part("q1.1", [pt_ref(pid, main=True)], prompt="正常设问",
                 answer="bad\x08answer", rubric="R"),
        ]), course=c)
        self.assert_mentions(r.combined, "answer", "标答", "答案")

        # Legal \n \r \t preserved verbatim in free text; course show returns complete data.
        notes = "第一行\n第二行\t列\r第三行"
        self.course_set({"exam_notes": notes}, course=c)
        shown = self.course_show(course=c)["course"]
        self.assertEqual(shown["exam_notes"], notes)
        self.assertEqual(shown["preferences"], [])

        # Math-region tab / CR produce non-fatal warnings with field locations.
        math_tab = "$" + chr(9) + "heta$"   # single unescaped backslash -> TAB inside $...$
        math_cr = "$a" + chr(13) + "b$"
        payload = simple_paper("T17 数学告警", [
            part("q1.1", [pt_ref(pid, main=True)], prompt="设问含 " + math_tab,
                 answer="标答一", rubric="R1"),
            part("q1.2", [pt_ref(pid, main=True)], prompt="设问二",
                 answer="标答含 " + math_cr, rubric="R2"),
        ])
        d = self.draft(payload, course=c)
        warnings = d.get("warnings")
        self.assertIsInstance(warnings, list)
        self.assertTrue(warnings, "expected warnings for TAB/CR inside math delimiters")
        joined = "\n".join(str(w) for w in warnings)
        self.assert_mentions(joined, "prompt", "设问", "q1.1")
        self.assert_mentions(joined, "answer", "标答", "q1.2")
        rid = norm_id(d["round_id"])
        self.publish(rid, course=c)

        # 粗心 with ability cause rejected (full coverage payload otherwise valid).
        r = self.grade_fail(rid, [
            gpart("q1.1", [res(pid, "粗心", ["计算", "原理"])], answer_text="a1", analysis_md="x"),
            gpart("q1.2", [res(pid, "全对")], answer_text="a2", analysis_md="y"),
        ], course=c)
        self.assert_mentions(r.combined, "causes", "错因", "粗心")
        self.assertEqual(self.db_grades(rid, course=c), [])
        self.grade(rid, [
            gpart("q1.1", [res(pid, "粗心", ["计算"])], answer_text="a1", analysis_md="x"),
            gpart("q1.2", [res(pid, "全对")], answer_text="a2", analysis_md="y"),
        ], course=c)

        # preferences hard cap: 9th rejected and current full list returned; DB unchanged.
        prefs = [f"偏好短句{i}" for i in range(1, 9)]
        self.course_set({"preferences": prefs}, course=c)
        r = self.expect_fail("course", "set", obj={"preferences": prefs + ["第九条偏好"]}, course=c)
        for pref in prefs:
            self.assertIn(pref, r.combined, "rejection must return current full preferences")
        self.assertEqual(self.course_show(course=c)["course"]["preferences"], prefs)

        # Single item > 60 chars rejected too.
        over_long = ["长" * 61]
        r = self.expect_fail("course", "set", obj={"preferences": over_long}, course=c)
        self.assert_mentions(r.combined, "60", "偏好", "preferences")
        self.assertEqual(self.course_show(course=c)["course"]["preferences"], prefs)

    # ------------------------------------------------------------------
    # A01
    # ------------------------------------------------------------------
    def test_A01_paper_list_gate_rejects_before_publish(self):
        """A01: paper original-list gate rejects every malformed paper before publish; cross-part same point passes."""
        def fresh(tag, specs):
            course = self.tmp / f"a01_{tag}"
            course.mkdir()
            self.init_course(course=course)
            ids = self.add_points(specs, course=course)
            self.ok("round", "show", "--html", course=course)
            return course, ids

        def rejected(course, payload, needles, rid_hint=None):
            root_before = sha256_file(self.root_page(course))
            r = self.run_cli("round", "draft", obj=payload, use_file=True, course=course)
            rid = None
            if r.returncode == 0:
                rid = norm_id(r.json()["round_id"])
                r2 = self.run_cli("round", "publish", str(rid), course=course)
                r = r2
            self.assertNotEqual(r.returncode, 0, "malformed paper must be rejected\n" + fmt_cli(r))
            self.assert_mentions(r.combined, *needles)
            self.assertEqual(sha256_file(self.root_page(course)), root_before,
                             "root page must stay unchanged on rejected publish")
            rounds = self.db_rounds(course=course)
            self.assertTrue(all(x["state"] != "待批改" for x in rounds),
                            f"no pending round may exist after rejection: {rounds!r}")
            if rid is not None:
                row = self.db_round(rid, course=course)
                self.assertEqual(row["state"], "草稿")
                self.assertIsNone(row["publish_seq"])
            return r

        # 1) duplicate part key, same point
        c1, (a1,) = fresh("dup_same", [point_spec("甲")])
        rejected(c1, simple_paper("同键同点", [
            part("q1.1", [pt_ref(a1, main=True)], prompt="一", answer="A", rubric="R"),
            part("q1.1", [pt_ref(a1, main=True)], prompt="二", answer="B", rubric="R"),
        ]), ("q1.1",))

        # 2) duplicate part key, different points
        c2, (a2, b2) = fresh("dup_diff", [point_spec("甲"), point_spec("乙")])
        rejected(c2, simple_paper("同键异点", [
            part("q1.1", [pt_ref(a2, main=True)], prompt="一", answer="A", rubric="R"),
            part("q1.1", [pt_ref(b2, main=True)], prompt="二", answer="B", rubric="R"),
        ]), ("q1.1",))

        # 3) duplicate point inside same part, int vs p-prefixed id
        c3, (a3,) = fresh("dup_point", [point_spec("甲")])
        rejected(c3, simple_paper("同问重复点", [
            part("q1.1", [pt_ref(a3, main=True), pt_ref(f"p{a3}", main=False)],
                 prompt="一", answer="A", rubric="R"),
        ]), ("q1.1", str(a3)))

        # 4) empty association
        c4, (a4,) = fresh("empty", [point_spec("甲")])
        rejected(c4, simple_paper("空关联", [
            part("q1.1", [], prompt="一", answer="A", rubric="R"),
        ]), ("q1.1",))

        # 5) dangling auxiliary point
        c5, (a5,) = fresh("dangling", [point_spec("甲")])
        rejected(c5, simple_paper("悬空辅点", [
            part("q1.1", [pt_ref(a5, main=True), pt_ref(9999, main=False)],
                 prompt="一", answer="A", rubric="R"),
        ]), ("9999", "q1.1"))

        # 6) pure auxiliary paper (no main point)
        c6, (a6,) = fresh("pure_aux", [point_spec("甲")])
        rejected(c6, simple_paper("纯辅测卷", [
            part("q1.1", [pt_ref(a6, main=False)], prompt="一", answer="A", rubric="R"),
        ]), ("主测", "is_main"))

        # 7) auxiliary point split after draft
        c7, (a7, b7) = fresh("split_after_draft", [point_spec("甲"), point_spec("乙")])
        payload7 = simple_paper("建稿后辅点被拆", [
            part("q1.1", [pt_ref(a7, main=True)], prompt="主测", answer="A", rubric="R"),
            part("q1.2", [pt_ref(b7, main=False)], prompt="辅测", answer="B", rubric="R"),
        ])
        d7 = self.draft(payload7, course=c7)
        rid7 = norm_id(d7["round_id"])
        self.split_point(b7, [
            {"name": "乙子1", "criteria": "验收1"},
            {"name": "乙子2", "criteria": "验收2"},
        ], course=c7)
        root7_before = sha256_file(self.root_page(c7))
        r7 = self.expect_fail("round", "publish", str(rid7), course=c7)
        self.assert_mentions(r7.combined, "q1.2")
        self.assert_mentions(r7.combined, str(b7), f"p{b7}")
        self.assertEqual(self.db_round(rid7, course=c7)["state"], "草稿")
        self.assertIsNone(self.db_round(rid7, course=c7)["publish_seq"])
        self.assertEqual(sha256_file(self.root_page(c7)), root7_before)

        # 8) same point across different parts is legal and publishes.
        c8, (a8,) = fresh("legal_cross", [point_spec("甲")])
        d8 = self.draft(simple_paper("同点跨问合法", [
            part("q1.1", [pt_ref(a8, main=True)], prompt="主测", answer="A", rubric="R"),
            part("q1.2", [pt_ref(a8, main=False)], prompt="辅测", answer="B", rubric="R"),
        ]), course=c8)
        p8 = self.publish(norm_id(d8["round_id"]), course=c8)
        self.assertEqual(p8["state"], "待批改")
        self.assertEqual(p8["publish_seq"], 1)

        # 9) existing pending round and root page stay unchanged on rejected draft/publish.
        cp = self.new_course("a01_pending_preserved")
        pa, pb = self.add_points([point_spec("甲"), point_spec("乙")], course=cp)
        ok_rid, _, _ = self.draft_and_publish(
            single_point_paper("原待批轮", pa, main=True), course=cp)
        root_hash = sha256_file(self.root_page(cp))
        pending_row = self.db_round(ok_rid, course=cp)

        # (a) duplicate part keys are rejected at draft time, leaving state untouched.
        r_dup = self.expect_fail("round", "draft", obj=simple_paper("非法草稿", [
            part("q1.1", [pt_ref(pa, main=True)], prompt="一", answer="A", rubric="R"),
            part("q1.1", [pt_ref(pb, main=True)], prompt="二", answer="B", rubric="R"),
        ]), use_file=True, course=cp)
        self.assert_mentions(r_dup.combined, "q1.1")
        self.assertEqual(sha256_file(self.root_page(cp)), root_hash)
        self.assertEqual(self.db_round(ok_rid, course=cp), pending_row)
        self.assertEqual([r["id"] for r in self.db_rounds(course=cp)], [ok_rid])

        # (b) a valid draft succeeds, but publishing it while ok_rid is 待批改 is rejected.
        good_draft = self.draft(simple_paper("合法草稿", [
            part("q1.1", [pt_ref(pa, main=True)], prompt="一", answer="A", rubric="R"),
            part("q1.2", [pt_ref(pb, main=True)], prompt="二", answer="B", rubric="R"),
        ]), course=cp)
        second_rid = norm_id(good_draft["round_id"])
        self.assertEqual(self.db_round(second_rid, course=cp)["state"], "草稿")
        self.expect_fail("round", "publish", str(second_rid), course=cp)
        self.assertEqual(sha256_file(self.root_page(cp)), root_hash)
        self.assertEqual(self.db_round(ok_rid, course=cp), pending_row)
        pending = [r for r in self.db_rounds(course=cp) if r["state"] == "待批改"]
        self.assertEqual([r["id"] for r in pending], [ok_rid])
        second_row = self.db_round(second_rid, course=cp)
        self.assertEqual(second_row["state"], "草稿")
        self.assertIsNone(second_row["publish_seq"])

    # ------------------------------------------------------------------
    # A02
    # ------------------------------------------------------------------
    def test_A02_local_regrade_closed_key_domain_and_shared_fields(self):
        """A02: local regrade closed key domain; shared fields synced; other points/attachments/correction/is_main/times drift-free."""
        c = self.new_course("a02")
        a, b, cc, d = self.add_points([
            point_spec("甲"), point_spec("乙"), point_spec("丙"), point_spec("卷外点"),
        ], course=c)
        ref1 = write_bytes(self.tmp / "a02_src" / "r1.png", unique_png_bytes(201))
        ref2 = write_bytes(self.tmp / "a02_src" / "r2.jpg", unique_jpg_bytes(202))
        payload = simple_paper("A02 轮", [
            part("q1.1", [pt_ref(a, main=True), pt_ref(b, main=False)],
                 prompt="多考点", answer="STD_Q11", rubric="RUB_Q11"),
            part("q1.2", [pt_ref(cc, main=True)], prompt="单考点", answer="STD_Q12", rubric="RUB_Q12"),
        ])
        rid, _, _ = self.draft_and_publish(payload, course=c)
        self.grade(rid, [
            gpart("q1.1", [res(a, "全对"), res(b, "有错", ["原理"])],
                  answer_text="ANS_Q11", answer_refs=[ref1.as_posix(), ref2.as_posix()],
                  analysis_md="AN_Q11",
                  correction={"rubric": "RUB_Q11_V2", "erratum": "ERR_Q11_V1"}),
            gpart("q1.2", [res(cc, "有错", ["方法"])],
                  answer_text="ANS_Q12", answer_refs=[ref1.as_posix()],
                  analysis_md="AN_Q12"),
        ], course=c)

        snap0 = self.snapshot(c)
        rows0 = db_rows_by_key(self.db_grades(rid, course=c))
        round0 = self.db_round(rid, course=c)

        def reject(parts, needles):
            r = self.grade_fail(rid, parts, course=c)
            self.assert_mentions(r.combined, *needles)
            self.assertEqual(self.snapshot(c), snap0, "rejected local regrade must not change DB")

        # non-paper existing point D (with p-prefix id normalization)
        reject([{"part": "q1.1", "results": [
            {"point_id": f"p{d}", "result": "全对", "causes": []},
        ]}], (str(d), f"p{d}"))
        # duplicate keys
        reject([{"part": "q1.1", "results": [
            {"point_id": a, "result": "全对", "causes": []},
            {"point_id": a, "result": "全对", "causes": []},
        ]}], ("q1.1", str(a), "重复", "duplicate"))
        # auxiliary elevated to main
        reject([{"part": "q1.1", "results": [
            {"point_id": b, "result": "全对", "causes": [], "is_main": True},
        ]}], (str(b), "is_main", "主", "辅"))
        # result change without explicit causes
        reject([{"part": "q1.1", "results": [
            {"point_id": a, "result": "粗心"},
        ]}], ("causes", "错因"))

        # Valid: update shared answer_text + change one point B in multi-point part.
        self.grade(rid, [{
            "part": "q1.1",
            "answer_text": "ANS_Q11_EDITED",
            "results": [{"point_id": b, "result": "粗心", "causes": ["计算"]}],
        }], course=c)
        rows1 = db_rows_by_key(self.db_grades(rid, course=c))
        self.assertEqual(set(rows1), set(rows0))
        q11_rows = [rows1[("q1.1", a)], rows1[("q1.1", b)]]
        for row in q11_rows:
            self.assertEqual(row["answer_text"], "ANS_Q11_EDITED")
            self.assertEqual(row["analysis_md"], "AN_Q11")  # omitted -> preserved
        self.assertEqual(q11_rows[0]["answer_refs_json"], q11_rows[1]["answer_refs_json"])
        self.assertEqual(q11_rows[0]["answer_refs_json"], rows0[("q1.1", a)]["answer_refs_json"])
        self.assertEqual(rows1[("q1.1", a)]["result"], "全对")
        self.assertEqual(rows1[("q1.1", b)]["result"], "粗心")
        self.assertEqual(parse_json_col(rows1[("q1.1", b)]["causes_json"]), ["计算"])
        self.assertEqual(int(rows1[("q1.1", a)]["is_main"]), 1)
        self.assertEqual(int(rows1[("q1.1", b)]["is_main"]), 0)
        self.assertEqual(int(rows1[("q1.1", a)]["is_objective"]), int(rows0[("q1.1", a)]["is_objective"]))
        self.assertEqual(int(rows1[("q1.1", b)]["is_objective"]), int(rows0[("q1.1", b)]["is_objective"]))
        # q1.2 untouched field-for-field
        self.assertEqual(rows1[("q1.2", cc)], rows0[("q1.2", cc)])
        # previous correction untouched
        paper1 = json.loads(self.db_round(rid, course=c)["paper_json"])
        p11 = find_part_dicts(paper1, "q1.1")[0]
        self.assertEqual(json_text(p11), json_text(find_part_dicts(json.loads(round0["paper_json"]), "q1.1")[0]))
        self.assertIn("ERR_Q11_V1", json_text(p11))
        self.assertIn("RUB_Q11_V2", json_text(p11))
        # round timestamps untouched
        for col in ("publish_seq", "published_at", "graded_at", "created_at"):
            self.assertEqual(self.db_round(rid, course=c)[col], round0[col])

        # Single analysis_md change syncs all rows, leaves results untouched.
        self.grade(rid, [{"part": "q1.1", "analysis_md": "AN_Q11_EDITED"}], course=c)
        rows2 = db_rows_by_key(self.db_grades(rid, course=c))
        for key in (("q1.1", a), ("q1.1", b)):
            self.assertEqual(rows2[key]["analysis_md"], "AN_Q11_EDITED")
            self.assertEqual(rows2[key]["result"], rows1[key]["result"])
            self.assertEqual(rows2[key]["answer_text"], "ANS_Q11_EDITED")
            self.assertEqual(rows2[key]["answer_refs_json"], rows1[key]["answer_refs_json"])
        self.assertEqual(rows2[("q1.2", cc)], rows1[("q1.2", cc)])

        # Single rubric correction on q1.2; earlier correction untouched.
        self.grade(rid, [{"part": "q1.2", "correction": {
            "rubric": "RUB_Q12_NEW", "erratum": "ERR_Q12_V1",
        }}], course=c)
        rows3 = db_rows_by_key(self.db_grades(rid, course=c))
        self.assertEqual(rows3[("q1.2", cc)], rows1[("q1.2", cc)])
        paper3 = json.loads(self.db_round(rid, course=c)["paper_json"])
        p11_3 = find_part_dicts(paper3, "q1.1")[0]
        p12_3 = find_part_dicts(paper3, "q1.2")[0]
        self.assertEqual(json_text(p11_3), json_text(p11))
        self.assertIn("RUB_Q12_NEW", json_text(p12_3))
        self.assertIn("ERR_Q12_V1", json_text(p12_3))
        self.assertIn("ERR_Q11_V1", json_text(p11_3))

        # Shared-field consistency across rows of every part.
        for part_key, row_list in (
            ("q1.1", [rows3[("q1.1", a)], rows3[("q1.1", b)]]),
            ("q1.2", [rows3[("q1.2", cc)]]),
        ):
            self.assertEqual(len({r["answer_text"] for r in row_list}), 1, part_key)
            self.assertEqual(len({r["answer_refs_json"] for r in row_list}), 1, part_key)
            self.assertEqual(len({r["analysis_md"] for r in row_list}), 1, part_key)
        final_round = self.db_round(rid, course=c)
        for col in ("publish_seq", "published_at", "graded_at", "created_at"):
            self.assertEqual(final_round[col], round0[col])

    # ------------------------------------------------------------------
    # A04
    # ------------------------------------------------------------------
    def test_A04_point_and_round_state_machine_closed(self):
        """A04: point/round state machine rejects illegal transitions atomically; legal withdraw then split inherits."""
        # Course 1: point status closed states + split inheritance + delete referenced parent.
        c1 = self.new_course("a04_points")
        s_id, t_id = self.add_points([
            point_spec("待拆父点", chapter="第4章 网络层", scope="考内", weight=3),
            point_spec("普通点", chapter="第2章 数据链路", scope="考内", weight=1),
        ], course=c1)
        # Legal 有效 <-> 已停用
        self.update_points([{"id": t_id, "status": "已停用"}], course=c1)
        self.assertEqual(self.point(t_id, course=c1)["status"], "已停用")
        self.update_points([{"id": t_id, "status": "有效"}], course=c1)
        self.assertEqual(self.point(t_id, course=c1)["status"], "有效")
        # Illegal write of 已拆分 via update
        snap = self.snapshot(c1)
        r = self.expect_fail("point", "update", obj=[{"id": t_id, "status": "已拆分"}], course=c1)
        self.assert_mentions(r.combined, "已拆分", "status", str(t_id))
        self.assertEqual(self.snapshot(c1), snap)
        self.assertEqual(self.point(t_id, course=c1)["status"], "有效")

        # Legal split, children default-inherit chapter/scope/weight.
        split_resp = self.split_point(s_id, [
            {"name": "子点A", "criteria": "子点A验收"},
            {"name": "子点B", "criteria": "子点B验收"},
        ], course=c1)
        self.assertEqual(norm_id(split_resp["parent_id"]), s_id)
        self.assertIn("affected_clues", split_resp)
        self.assertIn("parent_active_causes", split_resp)
        children = norm_ids(split_resp["children"])
        self.assertEqual(len(children), 2)
        pts = self.points(course=c1)
        self.assertEqual(pts[s_id]["status"], "已拆分")
        for child in children:
            cp = pts[child]
            self.assertEqual(cp["chapter"], "第4章 网络层")
            self.assertEqual(cp["scope"], "考内")
            self.assertEqual(cp["weight"], 3)
            self.assertEqual(norm_id(cp["split_from"]), s_id)
            self.assertEqual(cp["status"], "有效")

        # Cannot restore a split parent
        snap = self.snapshot(c1)
        r = self.expect_fail("point", "update", obj=[{"id": s_id, "status": "有效"}], course=c1)
        self.assert_mentions(r.combined, "已拆分", str(s_id), "status")
        self.assertEqual(self.snapshot(c1), snap)
        self.assertEqual(self.point(s_id, course=c1)["status"], "已拆分")

        # Cannot delete parent referenced by split_from
        r = self.expect_fail("point", "delete", str(s_id), course=c1)
        self.assert_mentions(r.combined, str(s_id), f"p{s_id}", "split_from", "引用")
        self.assertIn(s_id, self.points(course=c1))

        # Course 2: pending reference protects point; mixed batch atomic rollback; withdraw then split.
        c2 = self.new_course("a04_pending")
        a, b = self.add_points([point_spec("待批点A", chapter="第3章 传输层", weight=2),
                                point_spec("待批点B")], course=c2)
        rid, _, _ = self.draft_and_publish(single_point_paper("A04 待批轮", a, main=True), course=c2)
        snap_pending = self.snapshot(c2)
        r = self.expect_fail("point", "update", obj=[{"id": a, "status": "已停用"}], course=c2)
        self.assert_mentions(r.combined, str(a), "待批", "停用", "status")
        self.assertEqual(self.snapshot(c2), snap_pending)
        # move main point out of 考内 forbidden while pending
        r = self.expect_fail("point", "update", obj=[{"id": a, "scope": "了解"}], course=c2)
        self.assert_mentions(r.combined, str(a), "考内", "scope", "待批")
        self.assertEqual(self.snapshot(c2), snap_pending)
        # mixed batch with 1 illegal item rolls back whole batch (B rename must not persist)
        r = self.expect_fail("point", "update", obj=[
            {"id": b, "name": "B改名不应生效"},
            {"id": a, "status": "已停用"},
        ], course=c2)
        self.assert_mentions(r.combined, str(a), "待批", "停用", "status")
        self.assertEqual(self.snapshot(c2), snap_pending)
        self.assertEqual(self.point(b, course=c2)["name"], "待批点B")

        # Legal withdraw (delete 待批改) then split succeeds with inherited attributes.
        self.delete_round(rid, course=c2)
        split2 = self.split_point(a, [
            {"name": "A子1", "criteria": "验收A1"},
            {"name": "A子2", "criteria": "验收A2"},
        ], course=c2)
        children2 = norm_ids(split2["children"])
        pts2 = self.points(course=c2)
        self.assertEqual(pts2[a]["status"], "已拆分")
        for child in children2:
            self.assertEqual(pts2[child]["chapter"], "第3章 传输层")
            self.assertEqual(pts2[child]["scope"], "考内")
            self.assertEqual(pts2[child]["weight"], 2)

        # Course 3: repeated publish on an already-graded round rejected.
        c3 = self.new_course("a04_publish")
        [x] = self.add_points([point_spec("已批点")], course=c3)
        rid3, _, _ = self.draft_and_publish(single_point_paper("A04 已批轮", x, main=True), course=c3)
        self.grade(rid3, [gpart("q1.1", [res(x, "全对")], answer_text="a", analysis_md="ok")], course=c3)
        before3 = self.db_round(rid3, course=c3)
        r = self.expect_fail("round", "publish", str(rid3), course=c3)
        self.assert_mentions(r.combined, "已批改", "草稿", "state")
        self.assertEqual(self.db_round(rid3, course=c3), before3)

    # ------------------------------------------------------------------
    # A09
    # ------------------------------------------------------------------
    def test_A09_cross_session_regrade_and_mistakes_export(self):
        """A09: after deleting source images, show --for-grade restores two answer pages; regrade; exports consistent."""
        c = self.new_course("a09")
        a, d = self.add_points([
            point_spec("跨会话考点A", criteria="CRITERIA_MARKER_A09 能独立完成验收"),
            point_spec("错题导出考点D"),
        ], course=c)
        src_dir = self.tmp / "a09_src"
        p1_bytes = unique_png_bytes(901)
        p2_bytes = unique_jpg_bytes(902)
        p1 = write_bytes(src_dir / "ans_page1.png", p1_bytes)
        p2 = write_bytes(src_dir / "ans_page2.jpg", p2_bytes)

        r1_payload = simple_paper("A09 第1轮", [
            part("q1.1", [pt_ref(a, main=True)], prompt="A09_PROMPT_Q11",
                 answer="EFFECTIVE_STD_ANSWER_A09", rubric="RUB_A09"),
            part("q1.2", [pt_ref(d, main=True)], prompt="A09_PROMPT_Q12",
                 answer="STD_ANSWER_D09", rubric="RUB_D09"),
        ])
        r1, _, _ = self.draft_and_publish(r1_payload, course=c)
        self.grade(r1, [
            gpart("q1.1", [res(a, "有错", ["方法"])],
                  answer_text="ORIGINAL_ANSWER_X_A09",
                  answer_refs=[p1.as_posix(), p2.as_posix()],
                  analysis_md="ANALYSIS_ORIGINAL_A09"),
            gpart("q1.2", [res(d, "全对")],
                  answer_text="ANSWER_Q12_A09", analysis_md="AN_Q12_A09"),
        ], course=c)
        shutil.rmtree(src_dir)

        # New session: restore evidence solely from round show <id> --for-grade.
        shown = self.show(r1, "--for-grade", course=c)
        dump = json_text(shown)
        self.assertIn("ORIGINAL_ANSWER_X_A09", dump)
        self.assertIn("EFFECTIVE_STD_ANSWER_A09", dump)
        self.assertIn("CRITERIA_MARKER_A09", dump)
        eg = shown.get("existing_grades") or []
        q11 = [r for r in eg if (r.get("part_key") or r.get("part")) == "q1.1"]
        self.assertTrue(q11, f"show --for-grade missing q1.1 grades: {eg!r}")
        refs = grade_row_value(q11[0], "answer_refs")
        if isinstance(refs, str):
            refs = parse_json_col(refs)
        self.assertEqual(len(refs or []), 2, f"two answer pages expected: {refs!r}")
        for name in refs:
            self.assertTrue((self.assets_dir(c) / name).is_file(), f"asset {name} unreadable")

        # Local regrade without resending answer_text/refs (restored via show).
        before_round = self.db_round(r1, course=c)
        before_row = db_rows_by_key(self.db_grades(r1, course=c))[("q1.1", a)]
        self.grade(r1, [{
            "part": "q1.1",
            "analysis_md": "REGRADE_ANALYSIS_Y_A09",
            "results": [{"point_id": a, "result": "粗心", "causes": ["计算"]}],
        }], course=c)
        after_row = db_rows_by_key(self.db_grades(r1, course=c))[("q1.1", a)]
        self.assertEqual(after_row["analysis_md"], "REGRADE_ANALYSIS_Y_A09")
        self.assertEqual(after_row["answer_text"], "ORIGINAL_ANSWER_X_A09")
        self.assertEqual(after_row["answer_refs_json"], before_row["answer_refs_json"])
        self.assertEqual(after_row["result"], "粗心")
        self.assertEqual(parse_json_col(after_row["causes_json"]), ["计算"])
        after_round = self.db_round(r1, course=c)
        for col in ("publish_seq", "published_at", "graded_at"):
            self.assertEqual(after_round[col], before_round[col])

        # views/r1.html still exposes regraded evidence; Scheme A: q1.1 has answer_text,
        # so its answer_refs pages are no longer inlined as base64 in the HTML.
        view_txt = self.view_page(r1, c).read_text(encoding="utf-8")
        for marker in ("ORIGINAL_ANSWER_X_A09", "REGRADE_ANALYSIS_Y_A09",
                       "EFFECTIVE_STD_ANSWER_A09", "错因：计算"):
            self.assertIn(marker, view_txt)
        decoded = decoded_images(parse_html(view_txt))
        self.assertNotIn(p1_bytes, decoded,
                         "Scheme A: text-bearing part must not inline answer page 1")
        self.assertNotIn(p2_bytes, decoded,
                         "Scheme A: text-bearing part must not inline answer page 2")
        for name in refs:
            self.assertTrue((self.assets_dir(c) / name).is_file(),
                            f"answer attachment asset {name} lost after regrade")

        # r2 resolves point A; r3 adds an unresolved mistake on D.
        r2, _, _ = self.draft_and_publish(
            single_point_paper("A09 第2轮", a, main=True, objective=False), course=c)
        self.grade(r2, [gpart("q1.1", [res(a, "全对")], answer_text="r2答", analysis_md="ok")], course=c)
        self.assert_point(a, course=c, state="已过", active_causes=[])
        r3_payload = simple_paper("A09 第3轮", [
            part("q1.1", [pt_ref(d, main=True)], prompt="A09_R3_PROMPT",
                 answer="STD_D09_R3", rubric="RUB_D09_R3"),
        ])
        r3, _, _ = self.draft_and_publish(r3_payload, course=c)
        self.grade(r3, [gpart("q1.1", [res(d, "有错", ["原理"])],
                              answer_text="MISTAKE_ANSWER_D09_MARKER",
                              analysis_md="MISTAKE_ANALYSIS_D09_MARKER")], course=c)

        # export feedback: vertical markdown (no 3-column table), consistent evidence.
        fb = self.export_text("feedback", "--round", str(r1), course=c)
        for marker in ("A09_PROMPT_Q11", "ORIGINAL_ANSWER_X_A09",
                       "REGRADE_ANALYSIS_Y_A09", "EFFECTIVE_STD_ANSWER_A09"):
            self.assertIn(marker, fb, f"feedback missing {marker}")
        self.assertIsNone(re.search(r"^\s*\|.*\|.*\|.*\|\s*$", fb, flags=re.M),
                          "feedback must use vertical blocks, never a 3-column table")

        # export mistakes default: only currently unresolved mistakes (r3), not resolved r1.
        mk_default = self.export_text("mistakes", course=c)
        self.assertIn("MISTAKE_ANSWER_D09_MARKER", mk_default)
        self.assertIn("MISTAKE_ANALYSIS_D09_MARKER", mk_default)
        self.assertNotIn("ORIGINAL_ANSWER_X_A09", mk_default,
                         "resolved r1 mistake must not appear in default mistakes export")
        self.assertNotIn("REGRADE_ANALYSIS_Y_A09", mk_default)

        mk_all = self.export_text("mistakes", "--all", course=c)
        for marker in ("MISTAKE_ANSWER_D09_MARKER", "MISTAKE_ANALYSIS_D09_MARKER",
                       "ORIGINAL_ANSWER_X_A09", "REGRADE_ANALYSIS_Y_A09",
                       "EFFECTIVE_STD_ANSWER_A09"):
            self.assertIn(marker, mk_all, f"mistakes --all missing {marker}")

        # mistakes --html writes views/mistakes.html as full inline page.
        self.ok("export", "mistakes", "--html", course=c)
        mhtml = self.course / "_agent" / "prep" / "views" / "mistakes.html"
        self.assertTrue(mhtml.is_file())
        mraw = mhtml.read_text(encoding="utf-8")
        self.assertIn("MISTAKE_ANSWER_D09_MARKER", mraw)
        mdom = parse_html(mraw)
        self.assertIsNotNone(find_meta_csp(mdom))
        self.assertGreater(len(all_scripts_text(mdom)), 20000)

    # ------------------------------------------------------------------
    # A10
    # ------------------------------------------------------------------
    def test_A10_guide_examples_end_to_end_from_empty_db(self):
        """A10: feed guide --json examples verbatim from an empty DB through the entire flow."""
        c = self.new_course("a10")

        guide_objs = {}
        for args in (("guide", "--json"), ("guide", "init", "--json"),
                     ("guide", "practice", "--json"), ("guide", "grade", "--json")):
            guide_objs[" ".join(args)] = self.ok_json(*args, course=c)

        roots = []

        def collect_examples(o):
            if isinstance(o, dict):
                for k, v in o.items():
                    if k == "examples":
                        roots.append(v)
                    else:
                        collect_examples(v)
            elif isinstance(o, list):
                for x in o:
                    collect_examples(x)

        for obj in guide_objs.values():
            collect_examples(obj)
        if not roots:
            roots = list(guide_objs.values())

        point_cands, draft_cands, grade_cands = [], [], []

        def scan(o):
            if isinstance(o, dict):
                if isinstance(o.get("questions"), list) and "title" in o:
                    draft_cands.append(o)
                parts_o = o.get("parts")
                if (isinstance(parts_o, list) and parts_o
                        and all(isinstance(p, dict) and "part" in p for p in parts_o)
                        and any("result" in p or "results" in p for p in parts_o)):
                    grade_cands.append(o)
                for v in o.values():
                    scan(v)
            elif isinstance(o, list):
                if (o and all(isinstance(x, dict) and "name" in x and "chapter" in x
                              and any(k in x for k in ("criteria", "scope", "weight"))
                              and "questions" not in x and "part" not in x and "content" not in x
                              for x in o)):
                    point_cands.append(o)
                for x in o:
                    scan(x)

        for root in roots:
            scan(root)

        def unique(items):
            seen, out = set(), []
            for item in items:
                key = json.dumps(item, ensure_ascii=False, sort_keys=True)
                if key not in seen:
                    seen.add(key)
                    out.append(item)
            return out

        point_cands = unique(point_cands)
        draft_cands = unique(draft_cands)
        grade_cands = unique(grade_cands)
        self.assertTrue(point_cands, f"guide JSON has no point import example: {json_text(guide_objs)[:2000]}")
        self.assertTrue(draft_cands, f"guide JSON has no round draft example: {json_text(guide_objs)[:2000]}")
        self.assertTrue(grade_cands, f"guide JSON has no round grade example: {json_text(guide_objs)[:2000]}")

        points_example = point_cands[0]
        draft_cands = sorted(
            draft_cands,
            key=lambda d: sum(len(q.get("parts", [])) for q in d.get("questions", [])),
            reverse=True,
        )
        draft_example = draft_cands[0]

        expected_keys = set()
        paper_part_points = {}
        for q in draft_example.get("questions", []):
            for p in q.get("parts", []):
                pkey = p.get("key")
                pids = [norm_id(x["point_id"]) for x in p.get("points", [])
                        if isinstance(x, dict) and "point_id" in x]
                paper_part_points[pkey] = pids
                for pid in pids:
                    expected_keys.add((pkey, pid))

        draft_point_ids = {pid for pids in paper_part_points.values() for pid in pids}
        if draft_point_ids:
            need = max(draft_point_ids)
            viable = [lst for lst in point_cands if len(lst) >= need]
            if viable:
                points_example = viable[0]

        def submitted_keys(g):
            keys = set()
            for p in g.get("parts", []):
                pk = p.get("part")
                if isinstance(p.get("results"), list):
                    for rr in p["results"]:
                        if isinstance(rr, dict) and "point_id" in rr:
                            keys.add((pk, norm_id(rr["point_id"])))
                elif "result" in p:
                    pids = paper_part_points.get(pk, [])
                    if len(pids) == 1:
                        keys.add((pk, pids[0]))
            return keys

        def has_correction(g):
            return any(isinstance(p, dict) and "correction" in p for p in g.get("parts", []))

        full = [g for g in grade_cands if submitted_keys(g) == expected_keys]
        first_cands = [g for g in full if not has_correction(g)] or full
        self.assertTrue(first_cands, f"guide has no full-coverage first grade example; expected={expected_keys}")
        first_grade = first_cands[0]
        regrade_cands = [
            g for g in grade_cands
            if g is not first_grade
            and (has_correction(g) or submitted_keys(g) != expected_keys)
        ]
        if not regrade_cands:
            regrade_cands = [g for g in grade_cands if g != first_grade]
        self.assertTrue(regrade_cands, "guide has no local regrade example")
        regrade = next((g for g in regrade_cands if has_correction(g)), regrade_cands[0])

        # Create any missing *relative* media files referenced by samples inside the temp course.
        def prepare_relative_media(obj):
            if isinstance(obj, dict):
                for k, v in obj.items():
                    if k in ("images", "answer_refs"):
                        vals = v if isinstance(v, list) else [v]
                        for val in vals:
                            if (isinstance(val, str) and val
                                    and not val.startswith(("http://", "https://", "data:"))):
                                p = Path(val)
                                if not p.is_absolute() and not p.exists():
                                    write_bytes(c / p, unique_png_bytes(1))
                    else:
                        prepare_relative_media(v)
            elif isinstance(obj, list):
                for x in obj:
                    prepare_relative_media(x)

        prepare_relative_media(draft_example)
        prepare_relative_media(first_grade)
        prepare_relative_media(regrade)

        # 1) point import (stdin)
        imp = self.ok_json("point", "import", obj=points_example, use_file=False, course=c)
        imported = norm_ids(imp["imported"])
        self.assertEqual(len(imported), len(points_example))
        self.assertEqual(len(set(imported)), len(imported))
        self.assertTrue(all(x > 0 for x in imported))
        self.assertIn("warnings", imp)
        self.assertTrue(draft_point_ids <= set(imported),
                        f"guide draft references ids {draft_point_ids} not in imported {imported}")

        # 2) round draft (--file) verbatim
        d = self.draft(draft_example, use_file=True, course=c)
        rid = norm_id(d["round_id"])
        part_keys = [str(k) for k in paper_part_points if k is not None]
        self.assertTrue(set(part_keys) <= set(str(x) for x in d["parts"]),
                        f"draft returned parts {d['parts']} missing keys {part_keys}")
        reminder = d.get("reminder", "")
        for pk in part_keys:
            self.assertIn(pk, reminder, f"reminder must list part key {pk}")
        self.assertIn("验算", reminder)

        # 3) publish
        pub = self.publish(rid, course=c)
        self.assertEqual(pub["publish_seq"], 1)
        self.assertRegex(pub["published_at"], r"^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}Z$")
        self.assertEqual(pub["root_page"], "练习.html")
        self.assertTrue(self.root_page(c).is_file())

        # 4) first grade verbatim
        g1 = self.ok_json("round", "grade", str(rid), obj=first_grade, use_file=False, course=c)
        self.assertEqual(g1.get("state"), "已批改")
        self.assertEqual(str(g1.get("view_page", "")).replace("\\", "/"),
                         f"_agent/prep/views/r{rid}.html")
        self.assertTrue(g1.get("root_updated"))
        self.assertTrue(self.view_page(rid, c).is_file())
        rows_after_first = self.db_grades(rid, course=c)
        self.assertEqual(len(rows_after_first), len(expected_keys))
        round_after_first = self.db_round(rid, course=c)

        # 5) local regrade verbatim
        gr = self.ok_json("round", "grade", str(rid), obj=regrade, use_file=True, course=c)
        self.assertEqual(gr.get("state"), "已批改")
        round_after_regrade = self.db_round(rid, course=c)
        for col in ("publish_seq", "published_at", "graded_at", "created_at"):
            self.assertEqual(round_after_regrade[col], round_after_first[col])

        # 6) draft update re-verification reminder
        d2 = self.draft(draft_example, use_file=False, course=c)
        rid2 = norm_id(d2["round_id"])
        modified = copy.deepcopy(draft_example)
        first_part = modified["questions"][0]["parts"][0]
        first_part["prompt"] = str(first_part.get("prompt", "")) + "（改稿修订）"
        upd = self.ok_json("round", "update", str(rid2), obj=modified, use_file=True, course=c)
        self.assertEqual(upd.get("state"), "草稿")
        upd_reminder = upd.get("reminder", "")
        for pk in part_keys:
            self.assertIn(pk, upd_reminder, f"update reminder must list part key {pk}")
        self.assertRegex(upd_reminder, r"重验|重新.{0,6}验",
                         f"update reminder must prompt re-verification: {upd_reminder!r}")
        self.assertIn("（改稿修订）", self.db_round(rid2, course=c)["paper_json"])

    # ------------------------------------------------------------------
    # A11
    # ------------------------------------------------------------------
    def test_A11_withdraw_round_and_page_recovery(self):
        """A11: withdraw/fallback, pending --html paper-only, failed write + no-arg show --html empty page, draft rejected."""
        # Part 1: new pending round root; delete falls back to old graded review.
        c1 = self.new_course("a11_a")
        [pid] = self.add_points([point_spec("撤卷考点", weight=2)], course=c1)
        r1, _, _ = self.draft_and_publish(simple_paper("A11 R1 标题", [
            part("q1.1", [pt_ref(pid, main=True)], prompt="R1 设问",
                 answer="R1_ANSWER_MARKER", rubric="R1_RUBRIC"),
        ]), course=c1)
        self.grade(r1, [gpart("q1.1", [res(pid, "全对")],
                              answer_text="R1_USER_ANSWER_MARKER",
                              analysis_md="R1_ANALYSIS_MARKER")], course=c1)
        self.assertTrue(self.view_page(r1, c1).is_file())
        self.assertIn("R1_USER_ANSWER_MARKER", html_text(self.view_page(r1, c1)))

        d2 = self.draft(simple_paper("A11 R2 标题", [
            part("q1.1", [pt_ref(pid, main=True)], prompt="R2_PENDING_PROMPT",
                 answer="R2_ANS_SENTINEL", rubric="R2_RUB_SENTINEL"),
        ]), course=c1)
        r2 = norm_id(d2["round_id"])
        self.publish(r2, course=c1)
        root1 = self.root_page(c1)
        txt = root1.read_text(encoding="utf-8")
        self.assertIn("R2_PENDING_PROMPT", txt)
        self.assertNotIn("R2_ANS_SENTINEL", txt)

        # Pending --html rebuilds paper only, no answer leak, no r2 view page.
        self.ok("round", "show", str(r2), "--html", course=c1)
        txt = root1.read_text(encoding="utf-8")
        self.assertIn("R2_PENDING_PROMPT", txt)
        self.assertNotIn("R2_ANS_SENTINEL", txt)
        self.assertNotIn("R2_RUB_SENTINEL", txt)
        self.assertFalse(self.view_page(r2, c1).exists())

        delr = self.delete_round(r2, course=c1)
        self.assertEqual(norm_id(delr["deleted"]), r2)
        self.assertEqual(norm_id(delr["root_round_id"]), r1)
        txt = root1.read_text(encoding="utf-8")
        self.assertIn("A11 R1 标题", txt)
        self.assertIn("R1_USER_ANSWER_MARKER", txt)
        self.assertNotIn("A11 R2 标题", txt)
        self.assertNotIn("R2_ANS_SENTINEL", txt)
        self.assertTrue(self.view_page(r1, c1).is_file())
        self.assertEqual(html_text(self.view_page(r1, c1)).count("R1_ANSWER_MARKER") >= 1, True)
        dom_fb = parse_html(txt)
        self.assertIsNotNone(find_by_id(dom_fb, "filter-bar"))
        self.assertIsNone(find_by_id(dom_fb, "filter-select"))
        self.assertIsNotNone(find_by_id(dom_fb, "switcher"))

        # Part 2: failed root render after withdrawing the only active round -> no-arg show --html.
        c2 = self.new_course("a11_b")
        [pid2] = self.add_points([point_spec("唯一活跃考点")], course=c2)
        rb, _, _ = self.draft_and_publish(simple_paper("A11 唯一活跃轮", [
            part("q1.1", [pt_ref(pid2, main=True)], prompt="唯一轮设问",
                 answer="UNIQUE_ANS_SENTINEL", rubric="UNIQUE_RUB_SENTINEL"),
        ]), course=c2)
        root2 = self.root_page(c2)
        self.assertTrue(root2.is_file())
        root2.unlink()
        root2.mkdir()  # force os.replace onto a directory to fail after DB commit

        r = self.run_cli("round", "delete", str(rb), course=c2)
        self.assertNotEqual(r.returncode, 0, "delete must report page write failure\n" + fmt_cli(r))
        self.assertIn("--html", r.stderr)
        self.assertRegex(r.stderr, r"round\s+show")
        self.assertEqual(self.db_rounds(course=c2), [], "round deletion must already be committed")

        root2.rmdir()
        rec = self.ok_json("round", "show", "--html", course=c2)
        self.assertEqual(rec.get("root_page"), "练习.html")
        self.assertIsNone(rec.get("round_id"))
        self.assertTrue(root2.is_file())
        raw = root2.read_text(encoding="utf-8")
        dom_empty = parse_html(raw)
        self.assertIsNotNone(dom_empty.find(cls="empty-state"), "empty-state page expected")
        self.assertIn("待开练", raw)
        self.assertNotIn("UNIQUE_ANS_SENTINEL", raw)
        self.assertNotIn("UNIQUE_RUB_SENTINEL", raw)

        # Draft --html is rejected and root page untouched.
        d3 = self.draft(simple_paper("A11 草稿轮", [
            part("q1.1", [pt_ref(pid2, main=True)], prompt="草稿设问",
                 answer="DRAFT_ANS", rubric="DRAFT_RUB"),
        ]), course=c2)
        r3 = norm_id(d3["round_id"])
        root2_bytes = root2.read_bytes()
        r = self.expect_fail("round", "show", str(r3), "--html", course=c2)
        self.assert_mentions(r.combined, "草稿")
        self.assertEqual(root2.read_bytes(), root2_bytes)

    # ------------------------------------------------------------------
    # A12
    # ------------------------------------------------------------------
    def test_A12_export_out_path_protection(self):
        """A12: --out refuses raw/, 练习.html, prep.db, views/ (+ equivalents); --html/--out exclusive; legal path works."""
        c = self.new_course("a12")
        [pid] = self.add_points([point_spec("导出保护考点")], course=c)
        self.course_set({"exam_notes": "PLAN_MD_A12 计划正文"}, course=c)
        outline_path = c / "备考纲要.md"
        self.assertTrue(outline_path.is_file(), "exam_notes must auto-create 备考纲要.md")
        rid, _, _ = self.draft_and_publish(simple_paper("A12 轮", [
            part("q1.1", [pt_ref(pid, main=True)], prompt="导出设问",
                 answer="STD_A12", rubric="RUB_A12"),
        ]), course=c)
        self.grade(rid, [gpart("q1.1", [res(pid, "有错", ["方法"])],
                               answer_text="USER_A12", analysis_md="AN_A12")], course=c)

        raw_dir = c / "raw"
        raw_dir.mkdir()
        raw_file = raw_dir / "x.md"
        raw_file.write_bytes(b"RAW_ORIGINAL_SENTINEL\r\n")

        root = self.root_page(c)
        db = db_path(c)
        view1 = self.view_page(rid, c)
        self.assertTrue(raw_file.is_file() and root.is_file() and db.is_file() and view1.is_file())

        protected_files = [raw_file, root, db, view1, outline_path]
        hashes_before = {p: sha256_file(p) for p in protected_files}
        raw_tree_before = tree_hashes(raw_dir)
        views_tree_before = tree_hashes(c / "_agent" / "prep" / "views")
        assets_tree_before = tree_hashes(self.assets_dir(c))
        root_files_before = {
            p.name: sha256_file(p) for p in c.iterdir() if p.is_file()
        }

        targets = [
            ("raw/x.md", "points"),
            ("./raw/../raw/x.md", "outline"),
            (raw_file.as_posix(), "feedback"),
            ("raw/new_file.md", "points"),
            ("练习.html", "points"),
            ("./练习.html", "outline"),
            (root.as_posix(), "feedback"),
            ("考点.md", "points"),
            ("./考点.md", "outline"),
            ("备考纲要.md", "points"),
            ("./备考纲要.md", "outline"),
            (outline_path.as_posix(), "feedback"),
            ("_agent/prep/prep.db", "points"),
            (db.as_posix(), "outline"),
            ("_agent/prep/views/r1.html", "feedback"),
            ("_agent/prep/views/../views/r1.html", "points"),
            (view1.as_posix(), "outline"),
            ("_agent/prep/views/new_page.html", "points"),
            ("_agent/prep/assets/new_asset.bin", "outline"),
        ]
        for target, kind in targets:
            with self.subTest(export=kind, target=target):
                if kind == "points":
                    args = ["export", "points", "--out", target]
                elif kind == "outline":
                    args = ["export", "outline", "--out", target]
                else:
                    args = ["export", "feedback", "--round", str(rid), "--out", target]
                r = self.run_cli(*args, course=c, cwd=c)
                self.assertNotEqual(r.returncode, 0,
                                    f"protected --out {target!r} must be rejected\n" + fmt_cli(r))
                self.assertTrue(r.stderr.strip(), "rejection must explain on stderr\n" + fmt_cli(r))

        for p, h in hashes_before.items():
            self.assertEqual(sha256_file(p), h, f"protected file mutated: {p}")
        self.assertEqual(tree_hashes(raw_dir), raw_tree_before)
        self.assertEqual(tree_hashes(c / "_agent" / "prep" / "views"), views_tree_before)
        self.assertEqual(tree_hashes(self.assets_dir(c)), assets_tree_before)
        root_files_after = {p.name: sha256_file(p) for p in c.iterdir() if p.is_file()}
        self.assertEqual(root_files_after, root_files_before)

        # --html and --out are mutually exclusive; target file untouched.
        mutual = self.tmp / "mutual_out.md"
        mutual.write_bytes(b"MUTUAL_SENTINEL\n")
        mutual_hash = sha256_file(mutual)
        r = self.expect_fail("export", "mistakes", "--html", "--out", str(mutual), course=c, cwd=c,
                             expect_code=2)
        self.assertIn("--html", r.stderr, fmt_cli(r))
        self.assertIn("--out", r.stderr, fmt_cli(r))
        self.assertEqual(sha256_file(mutual), mutual_hash)

        # Legal custom paths succeed (absolute outside course + explicit subdir path).
        legal_dir = self.tmp / "legal_exports"
        legal_dir.mkdir()
        legal_cases = [
            (["export", "points", "--out", str(legal_dir / "points.md")], legal_dir / "points.md"),
            (["export", "outline", "--out", str(legal_dir / "outline.md")], legal_dir / "outline.md"),
            (["export", "feedback", "--round", str(rid), "--out", str(legal_dir / "feedback.md")],
             legal_dir / "feedback.md"),
            (["export", "mistakes", "--out", str(legal_dir / "mistakes.md")], legal_dir / "mistakes.md"),
        ]
        for args, out_path in legal_cases:
            self.ok(*args, course=c, cwd=c)
            self.assertTrue(out_path.is_file(), f"legal export not written: {out_path}")
            self.assertGreater(out_path.stat().st_size, 0, f"legal export empty: {out_path}")
        self.assertIn("导出保护考点", (legal_dir / "points.md").read_text(encoding="utf-8"))
        self.assertIn("PLAN_MD_A12", (legal_dir / "outline.md").read_text(encoding="utf-8"))

        # Protected files still intact after legal exports.
        for p, h in hashes_before.items():
            self.assertEqual(sha256_file(p), h, f"protected file mutated after legal exports: {p}")

    # ------------------------------------------------------------------
    # A13
    # ------------------------------------------------------------------
    def test_A13_large_corpus_status_json_and_course_show_full(self):
        """A13: >50 point corpus; status --json/course show untruncated; resolving clue syncs open_clues."""
        c = self.new_course("a13", course_name="规模课程 408")
        notes = "头部考情说明。" + ("客观考情条目。" * 160) + " EXAM_NOTES_TAIL_MARKER_ZZZ"
        prefs = [f"偏好短句第{i}条" for i in range(1, 9)]
        focus = "第1周 基础\n" + ("周计划安排。" * 120) + " PLAN_TAIL_MARKER_YYY"

        chapters = [f"第{i}章 章节{i}" for i in range(1, 7)]
        weights = [3, 2, 1]
        specs = []
        for i in range(1, 61):
            if i <= 54:
                scope = "考内"
            elif i <= 57:
                scope = "了解"
            else:
                scope = "不考"
            name = "POINT_TAIL_MARKER_LAST" if i == 54 else f"规模知识点_{i:02d}"
            specs.append(point_spec(
                name, chapter=chapters[(i - 1) % 6], scope=scope,
                weight=weights[(i - 1) % 3], criteria=f"验收标准 {i:02d}",
            ))
        ids = self.add_points(specs, use_file=True, course=c)
        self.assertEqual(len(ids), 60)
        self.assertEqual(len(set(ids)), 60)
        tail_pid = ids[53]  # 54th point: last 考内 point
        roadmap = [{
            "chapter": "第6章 章节6",
            "title": "第1周 基础",
            "point_ids": [ids[0], ids[1], tail_pid],
            "focus": focus,
        }]
        self.course_set({"exam_notes": notes, "preferences": prefs, "roadmap": roadmap}, course=c)

        # Verify derived expectations from the 60 specs.
        expected_weight = {w: {"passed": 0, "total": 0} for w in ("3", "2", "1")}
        expected_chapter = {}
        kaonei = 0
        for spec in specs:
            if spec["scope"] == "考内":
                kaonei += 1
                expected_weight[str(spec["weight"])]["total"] += 1
                expected_chapter[spec["chapter"]] = expected_chapter.get(spec["chapter"], 0) + 1
        self.assertEqual(kaonei, 54)

        clue_items = [
            {"content": f"未关线索第{i:02d}条", "chapter": chapters[(i - 1) % 6],
             "source": "材料核对"}
            for i in range(1, 13)
        ]
        clue_items.append({"content": "CLUE_TAIL_MARKER_UNRESOLVED", "chapter": "第6章 章节6"})
        clue_ids = self.clue_add(clue_items, use_file=True, course=c)
        self.assertEqual(len(clue_ids), 13)
        resolve_ids = self.clue_add(
            [{"content": "CLUE_TO_RESOLVE_MARKER", "chapter": "第6章 未学章"}],
            use_file=True, course=c)
        self.assertEqual(len(resolve_ids), 1)
        resolve_cid = resolve_ids[0]

        st_before = self.status(course=c)
        open_before = st_before.get("open_clues") or []
        self.assertEqual(len(open_before), 14)
        self.assertTrue(contains_marker(open_before, "CLUE_TO_RESOLVE_MARKER"))

        resolved = self.clue_resolve([{"id": resolve_cid, "resolution": "已学完该章并核销"}],
                                     use_file=True, course=c)
        self.assertEqual(resolved, [resolve_cid])

        st = self.status(course=c)
        self.assertIs(st.get("initialized"), True)
        self.assertIsInstance(st.get("reminder"), str)
        self.assertIn("闭卷", st["reminder"])
        course_info = st["course"]
        self.assertEqual(course_info["name"], "规模课程 408")
        self.assertEqual(course_info["exam_date"], "2026-12-20")
        self.assertEqual(course_info["exam_notes"], notes)
        self.assertEqual(course_info["preferences"], prefs)
        self.assertIs(course_info["has_roadmap"], True)
        self.assertNotIn("has_plan", course_info)
        st_roadmap = st["roadmap"]
        self.assertEqual(len(st_roadmap), 1)
        self.assertEqual(st_roadmap[0]["label"], "R1")
        self.assertEqual(st_roadmap[0]["chapter"], "第6章 章节6")
        self.assertEqual(st_roadmap[0]["title"], "第1周 基础")
        self.assertEqual(st_roadmap[0]["focus"], focus)
        self.assertEqual(st_roadmap[0]["point_ids"], [ids[0], ids[1], tail_pid])
        self.assertEqual(st_roadmap[0]["progress"],
                         {"passed": 0, "preliminary": 0, "retest": 0, "untested": 3, "total": 3})
        self.assertIs(st["has_study_plan_file"], False)

        cov = st["coverage"]
        self.assertEqual(cov["passed"], 0)
        self.assertEqual(cov["total"], 54)
        self.assertEqual(cov["ratio"], 0)
        self.assertEqual(cov["by_weight"], expected_weight)
        got_chapters = {entry["chapter"]: entry for entry in cov["by_chapter"]}
        self.assertEqual(set(got_chapters), set(expected_chapter))
        for ch, total in expected_chapter.items():
            self.assertEqual(got_chapters[ch]["total"], total, ch)
            self.assertEqual(got_chapters[ch]["passed"], 0, ch)

        queues = st["queues"]
        self.assertEqual(len(queues["untested"]), 54)
        self.assertIn(tail_pid, ids_of_queue(queues["untested"]))
        tail_item = next(x for x in queues["untested"] if norm_id(x) == tail_pid)
        self.assertEqual(tail_item.get("name"), "POINT_TAIL_MARKER_LAST")
        self.assertEqual(queues["retest"], [])
        self.assertEqual(queues["preliminary"], [])
        self.assertEqual(queues["passed_with_slip"], [])
        self.assertEqual(st["passed_points"], [])
        self.assertIsNone(st["active_round"])
        self.assertEqual(st["draft_rounds"], [])

        open_clues = st["open_clues"]
        self.assertEqual(len(open_clues), 13)
        self.assertTrue(contains_marker(open_clues, "CLUE_TAIL_MARKER_UNRESOLVED"))
        self.assertNotIn(resolve_cid, ids_of_queue(open_clues))
        self.assertFalse(contains_marker(open_clues, "CLUE_TO_RESOLVE_MARKER"))

        # clue list default excludes resolved; --all contains it.
        clist = self.clue_list(course=c)["clues"]
        self.assertEqual(len(clist), 13)
        self.assertNotIn(resolve_cid, ids_of_queue(clist))
        call = self.clue_list("--all", course=c)["clues"]
        self.assertEqual(len(call), 14)
        resolved_entry = next(x for x in call if norm_id(x) == resolve_cid)
        self.assertTrue(resolved_entry.get("resolved"))
        self.assertIn("已学完该章并核销", json_text(resolved_entry))

        # course show --json and text return complete untruncated course.
        cs = self.course_show(course=c)["course"]
        self.assertEqual(cs["name"], "规模课程 408")
        self.assertEqual(cs["exam_notes"], notes)
        self.assertEqual(cs["preferences"], prefs)
        self.assertEqual(cs["roadmap"], roadmap)
        self.assertNotIn("plan_md", cs)
        self.assertIn("updated_at", cs)
        ctext = self.ok("course", "show", course=c).stdout
        self.assertIn("EXAM_NOTES_TAIL_MARKER_ZZZ", ctext)
        self.assertIn("PLAN_TAIL_MARKER_YYY", ctext)
        self.assertIn("第1周 基础", ctext)
        for pref in prefs:
            self.assertIn(pref, ctext)

        # status text still exits 0 with pure-readable output.
        st_text = self.ok("status", course=c).stdout
        self.assertIn("规模课程 408", st_text)

    # ------------------------------------------------------------------
    # R01
    # ------------------------------------------------------------------
    def test_R01_unsupported_image_ext_rejected_no_orphan(self):
        """R01: .bmp question/answer images rejected with exit 1, DB unchanged, no orphan asset file."""
        c = self.new_course("r01")
        [pid] = self.add_points([point_spec("R01 图片格式考点")], course=c)
        bmp = write_bytes(self.tmp / "r01_src" / "bad.bmp", b"BM" + b"r01-bitmap-fixture")
        bmp_name = sha256_bytes(bmp.read_bytes())[:16] + ".bmp"
        assets_dir = self.assets_dir(c)
        assets_before = tree_hashes(assets_dir)

        # .bmp question image in round draft is rejected before writing any asset.
        draft_payload = simple_paper("R01 BMP题图草稿", [
            part("q1.1", [pt_ref(pid, main=True)], prompt="题图", answer="A", rubric="R"),
        ], images=[bmp.as_posix()])
        r = self.expect_fail("round", "draft", obj=draft_payload, course=c)
        self.assert_mentions(r.combined, "bmp", "不支持", "格式")
        self.assertEqual(self.db_rounds(course=c), [], "rejected draft must not create a round")
        self.assertEqual(tree_hashes(assets_dir), assets_before,
                         "rejected draft left an orphan asset file")
        self.assertFalse((assets_dir / bmp_name).exists())

        # .bmp answer attachment in round grade is rejected; round stays 待批改, no grades.
        rid, _, _ = self.draft_and_publish(
            single_point_paper("R01 合法轮", pid, main=True), course=c)
        assets_before = tree_hashes(assets_dir)
        snap_before = self.snapshot(c)
        r = self.grade_fail(rid, [
            gpart("q1.1", [res(pid, "全对")], answer_text="作答文本",
                  analysis_md="解析文本", answer_refs=[bmp.as_posix()]),
        ], course=c)
        self.assert_mentions(r.combined, "bmp", "不支持", "格式")
        self.assertEqual(self.db_round(rid, course=c)["state"], "待批改")
        self.assertEqual(self.db_grades(rid, course=c), [])
        self.assertEqual(self.snapshot(c), snap_before, "rejected grade must not modify DB")
        self.assertEqual(tree_hashes(assets_dir), assets_before,
                         "rejected grade left an orphan asset file")
        self.assertFalse((assets_dir / bmp_name).exists())

    # ------------------------------------------------------------------
    # R02
    # ------------------------------------------------------------------
    def test_R02_windows_gbk_stdout_utf8_json(self):
        """R02: PYTHONUTF8 cleared + PYTHONIOENCODING=gbk still yields UTF-8 JSON stdout for non-GBK symbols."""
        c = self.new_course("r02")
        env = {
            k: v for k, v in os.environ.items()
            if k.upper() not in ("PYTHONUTF8", "PYTHONIOENCODING")
        }
        env["PYTHONIOENCODING"] = "gbk"
        env["PYTHONDONTWRITEBYTECODE"] = "1"
        notes = "非 GBK 字符必须保持 UTF-8 JSON：✓ → ∑"

        def run_raw(*args, obj=None):
            cmd = [sys.executable, str(PREP_SCRIPT), "--dir", str(c), *args]
            data = None if obj is None else json.dumps(obj, ensure_ascii=False).encode("utf-8")
            proc = subprocess.run(cmd, input=data, cwd=str(c), env=env,
                                  capture_output=True, timeout=120)
            self.assertEqual(
                proc.returncode, 0,
                f"cmd={cmd}\nexit={proc.returncode}\n"
                f"stdout={proc.stdout[:1000]!r}\nstderr={proc.stderr[:1000]!r}",
            )
            text = proc.stdout.decode("utf-8")
            return json.loads(text)

        set_data = run_raw("course", "set", "--stdin", obj={"exam_notes": notes})
        self.assertEqual(set_data["course"]["exam_notes"], notes)
        status_data = run_raw("status", "--json")
        self.assertIs(status_data.get("initialized"), True)
        self.assertEqual(status_data["course"]["exam_notes"], notes)

    # ------------------------------------------------------------------
    # R04
    # ------------------------------------------------------------------
    def test_R04_history_point_deactivate_clear_reactivate_blocked(self):
        """R04: published-history point cannot clear criteria via deactivate then reactivate."""
        c = self.new_course("r04")
        [pid] = self.add_points([point_spec("R04 历史绕过考点")], course=c)
        rid, _, _ = self.draft_and_publish(
            single_point_paper("R04 历史轮", pid, main=True), course=c)
        self.grade(rid, [gpart("q1.1", [res(pid, "全对")],
                               answer_text="作答", analysis_md="解析")], course=c)

        # Legal: deactivate while clearing criteria (point is inactive, no pending reference).
        self.update_points([{"id": pid, "status": "已停用", "criteria": ""}], course=c)
        p = self.point(pid, course=c)
        self.assertEqual(p["status"], "已停用")
        self.assertEqual(p["criteria"], "")

        # Illegal: reactivate with empty criteria even though criteria was already cleared.
        snap = self.snapshot(c)
        r = self.expect_fail("point", "update", obj=[{"id": pid, "status": "有效"}], course=c)
        self.assertIn(f"p{pid}", r.combined)
        self.assert_mentions(r.combined, "criteria", "验收")
        self.assertEqual(self.snapshot(c), snap, "rejected reactivation must not modify DB")
        p = self.point(pid, course=c)
        self.assertEqual(p["status"], "已停用")
        self.assertEqual(p["criteria"], "")

        # Legal: reactivate only with non-empty criteria.
        self.update_points(
            [{"id": pid, "status": "有效", "criteria": "恢复后的非空验收标准"}], course=c)
        p = self.point(pid, course=c)
        self.assertEqual(p["status"], "有效")
        self.assertEqual(p["criteria"], "恢复后的非空验收标准")

    # ------------------------------------------------------------------
    # R05
    # ------------------------------------------------------------------
    def test_R05_huge_int_id_clean_error(self):
        """R05: integer IDs above SQLite 64-bit range exit 1 with 错误 line and no traceback."""
        c = self.new_course("r05")
        huge = "999999999999999999999999"
        for args in (("point", "delete", huge), ("round", "show", huge)):
            with self.subTest(args=args):
                r = self.expect_fail(*args, course=c)
                self.assertIn("错误", r.stderr, fmt_cli(r))
                self.assertNotIn("Traceback", r.stderr, fmt_cli(r))

    # ------------------------------------------------------------------
    # R06
    # ------------------------------------------------------------------
    def test_R06_guide_fields_and_all_examples(self):
        """R06: guide phase JSON has non-empty fields (whitelist/defaults) plus all 10 example kinds; text has no placeholder ellipsis."""
        c = self.new_course("r06")
        expected_examples = {
            "course_set", "point_import", "point_update", "point_split",
            "clue_add", "clue_resolve", "round_draft", "round_update",
            "round_grade", "round_grade_regrade",
        }
        collected = set()
        fields_blobs = []
        for phase in ("init", "practice", "grade"):
            with self.subTest(phase=phase):
                data = self.ok_json("guide", phase, "--json", course=c)
                self.assertIsInstance(data, dict)
                self.assertIn("fields", data, f"guide {phase} --json missing 'fields'")
                self.assertTrue(data["fields"], f"guide {phase} --json has empty fields")
                self.assertIn("examples", data, f"guide {phase} --json missing 'examples'")
                self.assertTrue(data["examples"], f"guide {phase} --json has empty examples")
                fields_blobs.append(json_text(data["fields"]))
                examples = data["examples"]
                self.assertIsInstance(examples, dict,
                                      f"guide {phase} --json examples must be a named mapping")
                collected.update(str(k) for k in examples)
                text = self.ok("guide", phase, course=c).stdout
                self.assertTrue(text.strip(), f"guide {phase} text output empty")
                self.assertNotIn("clue add|list|resolve", text)

        self.assertTrue(
            expected_examples <= collected,
            f"guide examples missing kinds: {sorted(expected_examples - collected)}; got {sorted(collected)}",
        )
        fields_text = "\n".join(fields_blobs)
        fields_low = fields_text.lower()
        for token in ("is_main", "is_objective", "scope", "weight", "erratum", "preferences"):
            self.assertIn(token, fields_low, f"guide fields whitelist missing {token!r}")
        self.assertTrue(
            any(word in fields_low for word in ("默认", "缺省", "default")),
            f"guide fields must state default rules: {fields_text[:1000]!r}",
        )
        self.assertIn("60", fields_text)

    # ------------------------------------------------------------------
    # R07
    # ------------------------------------------------------------------
    def test_R07_first_grade_oneway_is_main_downgrade(self):
        """R07: first grade allows main->aux downgrade (stored 0, no main win) and rejects aux->main."""
        c1 = self.new_course("r07_downgrade")
        [pid] = self.add_points([point_spec("R07 主降辅考点", weight=2)], course=c1)
        rid, _, _ = self.draft_and_publish(
            single_point_paper("R07 主降辅轮", pid, main=True), course=c1)
        out = self.grade(rid, [
            gpart("q1.1", [res(pid, "全对", is_main=False)],
                  answer_text="作答", analysis_md="解析"),
        ], course=c1)
        self.assertEqual(out.get("state"), "已批改")
        rows = self.db_grades(rid, course=c1)
        self.assertEqual(len(rows), 1)
        self.assertEqual(int(rows[0]["is_main"]), 0)
        p = self.assert_point(pid, course=c1, state="未测", slip_count=0, active_causes=[])
        self.assertEqual(int(p.get("win_count", 0)), 0, "downgraded aux row must not count as main win")

        c2 = self.new_course("r07_upgrade")
        main_pt, aux_pt = self.add_points([
            point_spec("R07 主测点"), point_spec("R07 辅测点"),
        ], course=c2)
        payload = simple_paper("R07 辅升主轮", [
            part("q1.1", [pt_ref(main_pt, main=True)], prompt="主测问", answer="A", rubric="R"),
            part("q1.2", [pt_ref(aux_pt, main=False)], prompt="辅测问", answer="B", rubric="R"),
        ])
        rid2, _, _ = self.draft_and_publish(payload, course=c2)
        snap = self.snapshot(c2)
        r = self.grade_fail(rid2, [
            gpart("q1.1", [res(main_pt, "全对")], answer_text="a1", analysis_md="ok1"),
            gpart("q1.2", [res(aux_pt, "全对", is_main=True)],
                  answer_text="a2", analysis_md="ok2"),
        ], course=c2)
        self.assertIn("is_main", r.combined)
        self.assert_mentions(r.combined, f"p{aux_pt}", str(aux_pt))
        self.assertEqual(self.snapshot(c2), snap, "rejected aux->main grade must not modify DB")
        self.assertEqual(self.db_round(rid2, course=c2)["state"], "待批改")
        self.assertEqual(self.db_grades(rid2, course=c2), [])

    # ------------------------------------------------------------------
    # R08
    # ------------------------------------------------------------------
    def test_R08_point_list_detail_text_and_math_warnings(self):
        """R08: point list --detail text includes source/recent_questions; point split/clue add warn on math TAB/CR."""
        c = self.new_course("r08")
        source_marker = "R08_SOURCE_MARKER"
        recent_marker = "R08_RECENT_QUESTION_MARKER"
        pid, split_pid = self.add_points([
            point_spec("R08 详情考点", source=source_marker),
            point_spec("R08 拆分源点"),
        ], course=c)
        self.draft_and_publish(simple_paper(
            "R08 详情轮",
            [part("q1.1", [pt_ref(pid, main=True)],
                  prompt=recent_marker + "_PROMPT", answer="A", rubric="R")],
            stem="题干 " + recent_marker + "_STEM",
            qtitle="题 " + recent_marker + "_TITLE",
        ), course=c)
        text = self.ok("point", "list", "--detail", course=c).stdout
        self.assertIn(source_marker, text, "point list --detail text missing source")
        self.assertIn(recent_marker, text, "point list --detail text missing recent_questions summary")

        math_tab = "$" + chr(9) + "heta$"   # single unescaped backslash \theta -> TAB in $...$
        math_cr = "$a" + chr(13) + "b$"
        split_resp = self.split_point(split_pid, [
            {"name": "R08子点甲", "criteria": "子甲验收", "scope_note": "说明 " + math_tab},
            {"name": "R08子点乙", "criteria": "子乙验收", "source": "来源 " + math_cr},
        ], course=c)
        warnings = split_resp.get("warnings")
        self.assertIsInstance(warnings, list,
                              f"point split must return warnings for math TAB/CR: {split_resp!r}")
        self.assertTrue(warnings, f"point split warnings empty for math TAB/CR: {split_resp!r}")

        clue_resp = self.ok_json("clue", "add", obj=[
            {"content": "线索含 " + math_tab, "source": "来源 " + math_cr},
        ], course=c)
        self.assertEqual(len(clue_resp.get("added") or []), 1)
        cwarn = clue_resp.get("warnings")
        self.assertIsInstance(cwarn, list,
                              f"clue add must return warnings for math TAB/CR: {clue_resp!r}")
        self.assertTrue(cwarn, f"clue add warnings empty for math TAB/CR: {clue_resp!r}")

    # ------------------------------------------------------------------
    # R09
    # ------------------------------------------------------------------
    def test_R09_rejected_draft_and_grade_no_orphan_asset(self):
        """R09: rejected draft (no main point) and rejected grade (粗心 bad cause) leave no orphan PNG asset."""
        c = self.new_course("r09")
        [pid] = self.add_points([point_spec("R09 孤儿资产考点")], course=c)
        assets_dir = self.assets_dir(c)
        q_src = write_bytes(self.tmp / "r09_src" / "q.png", unique_png_bytes(9091))
        a_src = write_bytes(self.tmp / "r09_src" / "a.png", unique_png_bytes(9092))
        q_name = sha256_bytes(q_src.read_bytes())[:16] + ".png"
        a_name = sha256_bytes(a_src.read_bytes())[:16] + ".png"

        # Valid .png question image, but draft fails validation (no main point).
        assets_before = tree_hashes(assets_dir)
        r = self.expect_fail("round", "draft", obj=simple_paper("R09 缺主测草稿", [
            part("q1.1", [pt_ref(pid, main=False)], prompt="无主测", answer="A", rubric="R"),
        ], images=[q_src.as_posix()]), course=c)
        self.assert_mentions(r.combined, "主测", "is_main")
        self.assertEqual(self.db_rounds(course=c), [])
        self.assertEqual(tree_hashes(assets_dir), assets_before,
                         "rejected draft left an orphan asset file")
        self.assertFalse((assets_dir / q_name).exists())

        # Published pending round: fail first grade with 粗心 + ability-only cause.
        rid, _, _ = self.draft_and_publish(
            single_point_paper("R09 合法轮", pid, main=True), course=c)
        assets_before = tree_hashes(assets_dir)
        snap = self.snapshot(c)
        r = self.grade_fail(rid, [
            gpart("q1.1", [res(pid, "粗心", ["原理"])], answer_text="作答",
                  analysis_md="解析", answer_refs=[a_src.as_posix()]),
        ], course=c)
        self.assert_mentions(r.combined, "causes", "错因", "粗心")
        self.assertEqual(self.db_round(rid, course=c)["state"], "待批改")
        self.assertEqual(self.db_grades(rid, course=c), [])
        self.assertEqual(self.snapshot(c), snap, "rejected grade must not modify DB")
        self.assertEqual(tree_hashes(assets_dir), assets_before,
                         "rejected grade left an orphan asset file")
        self.assertFalse((assets_dir / a_name).exists())

    # ------------------------------------------------------------------
    # R10
    # ------------------------------------------------------------------
    def test_R10_prep_entry_safe_path_and_cwd_hijack_resistance(self):
        """R10: prep.py entry pins scripts dir first on sys.path; cwd shadow _prep/_prep.py cannot hijack under -P+PYTHONPATH or -I."""
        hostile = self.tmp / "r10_hostile"
        hostile.mkdir()
        hijack_code = (
            "import sys\n"
            "sys.stderr.write('HIJACK\\n')\n"
            "sys.exit(77)\n"
        )
        write_bytes(hostile / "_prep" / "__init__.py", hijack_code.encode("utf-8"))
        write_bytes(hostile / "_prep.py", hijack_code.encode("utf-8"))
        scripts_dir = PREP_SCRIPT.parent
        base_env = os.environ.copy()
        base_env["PYTHONUTF8"] = "1"
        base_env["PYTHONIOENCODING"] = "utf-8"
        base_env["PYTHONDONTWRITEBYTECODE"] = "1"

        def run(flags, env, cwd):
            cmd = [sys.executable, *flags, str(PREP_SCRIPT), "guide", "--json"]
            proc = subprocess.run(
                cmd, cwd=str(cwd), env=env, capture_output=True,
                encoding="utf-8", errors="replace", timeout=120,
            )
            return cmd, proc

        # (a) -P with PYTHONPATH listing hostile cwd before the scripts dir.
        env_a = dict(base_env)
        env_a["PYTHONPATH"] = os.pathsep.join([str(hostile), str(scripts_dir)])
        cmd, proc = run(["-P", "-B"], env_a, hostile)
        self.assertEqual(
            proc.returncode, 0,
            f"prep entry hijacked under -P+PYTHONPATH\ncmd={cmd}\n"
            f"stdout={proc.stdout[:1000]!r}\nstderr={proc.stderr[:1000]!r}",
        )
        self.assertNotIn("HIJACK", proc.stderr)
        data_a = json.loads(proc.stdout)
        self.assertEqual(data_a.get("phase"), "all")

        # (b) -I (isolated mode: ignores PYTHON* env and drops cwd from sys.path) from hostile cwd.
        cmd, proc = run(["-I", "-B"], base_env, hostile)
        self.assertEqual(
            proc.returncode, 0,
            f"prep entry hijacked under -I\ncmd={cmd}\n"
            f"stdout={proc.stdout[:1000]!r}\nstderr={proc.stderr[:1000]!r}",
        )
        self.assertNotIn("HIJACK", proc.stderr)
        data_b = json.loads(proc.stdout)
        self.assertEqual(data_b.get("phase"), "all")

    # ------------------------------------------------------------------
    # R11
    # ------------------------------------------------------------------
    def test_R11_concurrent_delete_and_update_state_guards(self):
        """R11: stale state reads cannot delete a just-graded round or overwrite a just-published paper."""
        store, rounds_mod = load_engine()

        # (a) withdraw pauses after reading 待批改; another connection commits first grade.
        c = self.new_course("r11_a")
        a, b, cc = self.add_points(
            [point_spec("R11 甲"), point_spec("R11 乙"), point_spec("R11 丙")], course=c)
        payload = simple_paper("R11 并发卷", [
            part("q1.1", [pt_ref(a, main=True), pt_ref(b, main=False)],
                 prompt="R11_P1", answer="A1", rubric="R1"),
            part("q1.2", [pt_ref(cc, main=True)], prompt="R11_P2", answer="A2", rubric="R2"),
        ])
        rid, _, _ = self.draft_and_publish(payload, course=c)
        grade_payload = {"parts": [
            gpart("q1.1", [res(a, "全对"), res(b, "全对")],
                  answer_text="R11_作1", analysis_md="R11_析1"),
            gpart("q1.2", [res(cc, "全对")], answer_text="R11_作2", analysis_md="R11_析2"),
        ]}
        grade_file = self.tmp / "r11_grade.json"
        grade_file.write_text(json.dumps(grade_payload, ensure_ascii=False), encoding="utf-8")
        before_root = self.root_page(c).read_bytes()
        real_a = sqlite3.connect(str(db_path(c)))
        real_a.row_factory = sqlite3.Row
        real_a.execute("PRAGMA foreign_keys = ON")
        observed = {}

        def b_grades():
            args = types.SimpleNamespace(dir=str(c), id=str(rid), file=str(grade_file), stdin=False)
            with contextlib.redirect_stdout(io.StringIO()):
                rounds_mod.cmd_round_grade(args)
            observed["snapshot"] = self.snapshot(c)
            observed["root"] = self.root_page(c).read_bytes()
            observed["grades"] = self.db_grades(rid, course=c)

        proxy = _StaleReadConn(real_a, b_grades)
        paths = store.prep_paths(c)
        original_open_db = rounds_mod.open_db
        rounds_mod.open_db = lambda _dir: (proxy, paths)
        try:
            out = io.StringIO()
            with contextlib.redirect_stdout(out):
                with self.assertRaises(ValueError) as cm:
                    rounds_mod.cmd_round_delete(types.SimpleNamespace(dir=str(c), id=str(rid)))
            self.assertIn("状态已变化", str(cm.exception))
            self.assertEqual(out.getvalue(), "", "failed delete must not print success JSON")
        finally:
            rounds_mod.open_db = original_open_db
            real_a.close()
            store.close_open_dbs()
        self.assertEqual(len(observed.get("grades", [])), 3)
        self.assertEqual(self.snapshot(c), observed["snapshot"], "failed delete must not alter DB")
        self.assertEqual(self.root_page(c).read_bytes(), observed["root"],
                         "failed delete must not refresh the root page")
        self.assertNotEqual(self.root_page(c).read_bytes(), before_root)
        row = self.db_round(rid, course=c)
        self.assertEqual(row["state"], "已批改")
        self.assertIsNotNone(row["graded_at"])
        self.assertEqual(len(self.db_grades(rid, course=c)), 3)

        # (b) update pauses after reading 草稿; another connection publishes before the stale update writes.
        c2 = self.new_course("r11_b")
        [pid] = self.add_points([point_spec("R11 改稿考点")], course=c2)
        old_paper = simple_paper("R11 旧草稿", [
            part("q1.1", [pt_ref(pid, main=True)], prompt="R11_OLD_PROMPT",
                 answer="OLD_A", rubric="OLD_R"),
        ])
        d = self.draft(old_paper, course=c2)
        rid2 = norm_id(d["round_id"])
        new_paper = simple_paper("R11 旧改稿标题", [
            part("q1.1", [pt_ref(pid, main=True)], prompt="R11_STALE_UPDATE_PROMPT",
                 answer="NEW_A", rubric="NEW_R"),
        ])
        upd_file = self.tmp / "r11_update.json"
        upd_file.write_text(json.dumps(new_paper, ensure_ascii=False), encoding="utf-8")
        old_json = self.db_round(rid2, course=c2)["paper_json"]
        real_b = sqlite3.connect(str(db_path(c2)))
        real_b.row_factory = sqlite3.Row
        real_b.execute("PRAGMA foreign_keys = ON")
        observed_b = {}

        def b_publishes():
            with contextlib.redirect_stdout(io.StringIO()):
                rounds_mod.cmd_round_publish(types.SimpleNamespace(dir=str(c2), id=str(rid2)))
            observed_b["snapshot"] = self.snapshot(c2)
            observed_b["root"] = self.root_page(c2).read_bytes()

        proxy_b = _StaleReadConn(real_b, b_publishes)
        paths_b = store.prep_paths(c2)
        real_db_session = rounds_mod.db_session

        @contextlib.contextmanager
        def fake_session(_dir):
            yield proxy_b, paths_b

        rounds_mod.db_session = fake_session
        try:
            out_b = io.StringIO()
            with contextlib.redirect_stdout(out_b):
                with self.assertRaises(ValueError) as cm_b:
                    rounds_mod.cmd_round_update(types.SimpleNamespace(
                        dir=str(c2), id=str(rid2), file=str(upd_file), stdin=False))
            self.assertIn("状态已变化", str(cm_b.exception))
            self.assertEqual(out_b.getvalue(), "", "failed update must not print success JSON")
        finally:
            rounds_mod.db_session = real_db_session
            real_b.close()
            store.close_open_dbs()
        row2 = self.db_round(rid2, course=c2)
        self.assertEqual(row2["state"], "待批改")
        self.assertEqual(row2["paper_json"], old_json,
                         "stale update must not overwrite the published paper")
        root_text = self.root_page(c2).read_text(encoding="utf-8")
        self.assertIn("R11_OLD_PROMPT", root_text)
        self.assertNotIn("R11_STALE_UPDATE_PROMPT", root_text)
        self.assertEqual(self.snapshot(c2), observed_b["snapshot"])
        self.assertEqual(self.root_page(c2).read_bytes(), observed_b["root"])

    # ------------------------------------------------------------------
    # R12
    # ------------------------------------------------------------------
    def test_R12_store_asset_atomic_write_and_repair(self):
        """R12: truncated same-hash asset repaired atomically; failed draft keeps it; write OSError leaves no partial/temp."""
        store, _ = load_engine()
        c = self.new_course("r12")
        [pid] = self.add_points([point_spec("R12 资产考点")], course=c)
        paths = store.prep_paths(c)
        assets = paths["assets"]
        data = unique_png_bytes(1212)
        src = write_bytes(self.tmp / "r12_src" / "q.png", data)
        fname = sha256_bytes(data)[:16] + ".png"
        dest = assets / fname

        # Existing same-hash file with truncated content gets repaired atomically.
        write_bytes(dest, data[:3])
        created = []
        replace_calls = []
        real_replace = os.replace

        def spy_replace(src_path, dst_path):
            replace_calls.append((Path(src_path), Path(dst_path)))
            return real_replace(src_path, dst_path)

        with mock.patch.object(store.os, "replace", side_effect=spy_replace):
            name = store.store_asset(paths, str(src), "题图", created)
        self.assertEqual(name, fname)
        self.assertEqual(created, [], "repairing an existing file must not mark it for rollback deletion")
        self.assertEqual(dest.read_bytes(), data)
        self.assertEqual(len(replace_calls), 1)
        tmp_src, tmp_dst = replace_calls[0]
        self.assertEqual(tmp_dst, dest)
        self.assertEqual(tmp_src.parent, assets)
        self.assertTrue(tmp_src.name.startswith(".asset-tmp-"))
        self.assertEqual(list(assets.glob(".asset-tmp-*")), [])

        # Truncate the existing asset again; a failing draft repairs it, and rollback must not delete it.
        write_bytes(dest, data[:1])
        r = self.expect_fail("round", "draft", obj=simple_paper("R12 缺主测草稿", [
            part("q1.1", [pt_ref(pid, main=False)], prompt="无主测", answer="A", rubric="R"),
        ], images=[str(src)]), course=c)
        self.assert_mentions(r.combined, "主测", "is_main")
        self.assertEqual(self.db_rounds(course=c), [])
        self.assertTrue(dest.is_file(), "repaired pre-existing asset must survive draft validation rollback")
        self.assertEqual(dest.read_bytes(), data)
        self.assertEqual(list(assets.glob(".asset-tmp-*")), [])

        # OSError mid-write: no truncated target and no leftover temp file.
        data2 = unique_png_bytes(1213)
        src2 = write_bytes(self.tmp / "r12_src" / "q2.png", data2)
        dest2 = assets / (sha256_bytes(data2)[:16] + ".png")
        real_ntf = tempfile.NamedTemporaryFile

        class _FailingTemp:
            def __init__(self, inner):
                self._inner = inner
                self.name = inner.name

            def __enter__(self):
                return self

            def __exit__(self, exc_type, exc, tb):
                self._inner.close()
                return False

            def write(self, payload):
                self._inner.write(payload[:1])
                self._inner.flush()
                raise OSError("R12 simulated mid-write failure")

        def fake_ntf(*args, **kwargs):
            return _FailingTemp(real_ntf(*args, **kwargs))

        created2 = []
        with mock.patch.object(store.tempfile, "NamedTemporaryFile", new=fake_ntf):
            with self.assertRaises(OSError):
                store.store_asset(paths, str(src2), "答卷", created2)
        self.assertEqual(created2, [])
        self.assertFalse(dest2.exists(), "failed atomic write must not leave a partial target")
        self.assertEqual(list(assets.glob(".asset-tmp-*")), [],
                         "failed atomic write must clean its temp file")

    # ------------------------------------------------------------------
    # R15
    # ------------------------------------------------------------------
    def test_R15_page_failure_hints_exact_command(self):
        """R15: page-write failure hints give exactly one recovery command (id for grade, no id for publish/delete)."""
        # Grade history-page write failure.
        c1 = self.new_course("r15_grade")
        [pid] = self.add_points([point_spec("R15 批改考点")], course=c1)
        rid, _, _ = self.draft_and_publish(simple_paper("R15 批改轮", [
            part("q1.1", [pt_ref(pid, main=True)], prompt="R15", answer="A", rubric="R"),
        ]), course=c1)
        self.view_page(rid, c1).mkdir()
        r = self.run_cli("round", "grade", str(rid), obj={"parts": [
            gpart("q1.1", [res(pid, "全对")], answer_text="作", analysis_md="析"),
        ]}, course=c1)
        self.assertNotEqual(r.returncode, 0, fmt_cli(r))
        self.assertIn(f"prep round show {rid} --html", r.stderr)
        self.assertNotIn("或 `prep round show --html`", r.stderr)
        self.assertIn("不要重复批改", r.stderr)
        self.assertEqual(self.db_round(rid, course=c1)["state"], "已批改")

        # Publish root-page write failure.
        c2 = self.new_course("r15_publish")
        [pid2] = self.add_points([point_spec("R15 发布考点")], course=c2)
        d2 = self.draft(simple_paper("R15 发布轮", [
            part("q1.1", [pt_ref(pid2, main=True)], prompt="R15P", answer="A", rubric="R"),
        ]), course=c2)
        rid2 = norm_id(d2["round_id"])
        root2 = self.root_page(c2)
        if root2.exists():
            root2.unlink()
        root2.mkdir()
        r = self.run_cli("round", "publish", str(rid2), course=c2)
        self.assertNotEqual(r.returncode, 0, fmt_cli(r))
        self.assertIn("prep round show --html", r.stderr)
        self.assertNotRegex(r.stderr, r"round show\s+\d+\s+--html")
        self.assertNotIn("不要重复批改", r.stderr)
        self.assertIn("不要重复提交", r.stderr)
        self.assertEqual(self.db_round(rid2, course=c2)["state"], "待批改")

        # Delete root-page write failure.
        c3 = self.new_course("r15_delete")
        [pid3] = self.add_points([point_spec("R15 删卷考点")], course=c3)
        rid3, _, _ = self.draft_and_publish(simple_paper("R15 删卷轮", [
            part("q1.1", [pt_ref(pid3, main=True)], prompt="R15D", answer="A", rubric="R"),
        ]), course=c3)
        root3 = self.root_page(c3)
        root3.unlink()
        root3.mkdir()
        r = self.run_cli("round", "delete", str(rid3), course=c3)
        self.assertNotEqual(r.returncode, 0, fmt_cli(r))
        self.assertIn("prep round show --html", r.stderr)
        self.assertNotRegex(r.stderr, r"round show\s+\d+\s+--html")
        self.assertNotIn("不要重复批改", r.stderr)
        self.assertIn("不要重复提交", r.stderr)
        self.assertEqual(self.db_rounds(course=c3), [])

    # ------------------------------------------------------------------
    # R16
    # ------------------------------------------------------------------
    def test_R16_concurrent_shared_asset_not_deleted_on_failure(self):
        """R16: a failed concurrent request (invalid-round edit or validation rollback) never deletes the shared asset committed by the other request."""
        store, rounds_mod = load_engine()

        def make_conn(course):
            conn = sqlite3.connect(str(db_path(course)), timeout=10.0)
            conn.row_factory = sqlite3.Row
            conn.execute("PRAGMA foreign_keys = ON")
            return conn

        def run_pair(course, rid_a, payload_a, rid_b, payload_b, label):
            paths = store.prep_paths(course)
            payload_dir = self.tmp / f"r16_{label}"
            payload_dir.mkdir(parents=True, exist_ok=True)
            file_a = payload_dir / "a.json"
            file_b = payload_dir / "b.json"
            file_a.write_text(json.dumps(payload_a, ensure_ascii=False), encoding="utf-8")
            file_b.write_text(json.dumps(payload_b, ensure_ascii=False), encoding="utf-8")
            sessions, results, errors = {}, {}, {}

            @contextlib.contextmanager
            def per_thread_session(_dir):
                yield sessions[threading.current_thread().name], paths

            def worker(name, rid, file_path):
                conn = make_conn(course)
                sessions[name] = conn
                try:
                    rounds_mod.cmd_round_update(types.SimpleNamespace(
                        dir=str(course), id=str(rid), file=str(file_path), stdin=False))
                    results[name] = "ok"
                except BaseException as exc:
                    results[name] = "error"
                    errors[name] = exc
                finally:
                    with contextlib.suppress(sqlite3.Error):
                        if conn.in_transaction:
                            conn.rollback()
                    conn.close()

            real_session = rounds_mod.db_session
            real_normalize = rounds_mod.normalize_questions

            def slow_normalize_for_a(paths_arg, raw_questions, warnings, created=None):
                out = real_normalize(paths_arg, raw_questions, warnings, created)
                if threading.current_thread().name == "r16-A":
                    time.sleep(0.5)
                return out

            rounds_mod.db_session = per_thread_session
            rounds_mod.normalize_questions = slow_normalize_for_a
            try:
                with contextlib.redirect_stdout(io.StringIO()):
                    ta = threading.Thread(target=worker, args=("r16-A", rid_a, file_a), name="r16-A")
                    tb = threading.Thread(target=worker, args=("r16-B", rid_b, file_b), name="r16-B")
                    ta.start()
                    time.sleep(0.1)
                    tb.start()
                    ta.join(timeout=30)
                    tb.join(timeout=30)
            finally:
                rounds_mod.db_session = real_session
                rounds_mod.normalize_questions = real_normalize
            self.assertFalse(ta.is_alive(), f"{label}: thread A still alive (lock deadlock?)")
            self.assertFalse(tb.is_alive(), f"{label}: thread B still alive (lock deadlock?)")
            return results, errors

        # (a) A edits an already-graded round r1 with the shared image while B edits a legal draft r2 with it.
        c1 = self.new_course("r16_a")
        [pid1] = self.add_points([point_spec("R16 并发改稿考点")], course=c1)
        r1, _, _ = self.draft_and_publish(
            single_point_paper("R16 已批改轮", pid1, prompt="R16_GRADED_PROMPT"), course=c1)
        self.grade(r1, [gpart("q1.1", [res(pid1, "全对")], answer_text="R16_作", analysis_md="R16_析")],
                   course=c1)
        r2 = norm_id(self.draft(
            single_point_paper("R16 合法草稿", pid1, prompt="R16_DRAFT_OLD"), course=c1)["round_id"])
        img_a = unique_png_bytes(1616)
        src_a = write_bytes(self.tmp / "r16_src_a" / "shared.png", img_a)
        fname_a = sha256_bytes(img_a)[:16] + ".png"
        dest_a = self.assets_dir(c1) / fname_a
        self.assertFalse(dest_a.exists(), "R16(a): shared asset should not exist before the race")
        payload_a1 = simple_paper("R16_R1_改稿", [
            part("q1.1", [pt_ref(pid1, main=True)], prompt="R16_R1_NEW", answer="A", rubric="R"),
        ], images=[src_a.as_posix()])
        payload_b1 = simple_paper("R16_草稿改稿", [
            part("q1.1", [pt_ref(pid1, main=True)], prompt="R16_DRAFT_NEW", answer="A", rubric="R"),
        ], images=[src_a.as_posix()])
        results, errors = run_pair(c1, r1, payload_a1, r2, payload_b1, "a")
        self.assertEqual(results.get("r16-A"), "error", "R16(a): graded round update must be rejected")
        self.assertIsInstance(errors.get("r16-A"), ValueError)
        self.assertIn("仅草稿可修改", str(errors["r16-A"]))
        self.assertEqual(results.get("r16-B"), "ok",
                         f"R16(a): legal draft update failed: {errors.get('r16-B')!r}")
        self.assertEqual(self.db_round(r1, course=c1)["state"], "已批改")
        row2 = self.db_round(r2, course=c1)
        self.assertEqual(row2["state"], "草稿")
        paper2 = json.loads(row2["paper_json"])
        self.assertEqual(paper2["questions"][0]["images"], [fname_a],
                         "R16(a): concurrent legal draft lost its image reference")
        self.assertTrue(dest_a.is_file(),
                        "R16(a): failed request deleted the concurrent request's shared asset")
        self.assertEqual(dest_a.read_bytes(), img_a)
        self.assertEqual(tree_hashes(self.assets_dir(c1)), {fname_a: sha256_bytes(img_a)},
                         "R16(a): assets dir must contain only the referenced file (no temp/orphan)")
        self.publish(r2, course=c1)
        root_dom = parse_html(self.root_page(c1).read_text(encoding="utf-8"))
        self.assertIn(img_a, decoded_images(root_dom),
                      "R16(a): published root page must still inline the shared PNG")
        self.assertNotIn("无法显示", root_dom.visible_text())

        # (b) A legal-draft update that fails validation (no main point) races B's valid update on another draft.
        c2 = self.new_course("r16_b")
        [pid2] = self.add_points([point_spec("R16 校验失败考点")], course=c2)
        r3 = norm_id(self.draft(
            single_point_paper("R16 校验失败草稿", pid2, prompt="R16_BAD_OLD"), course=c2)["round_id"])
        r4 = norm_id(self.draft(
            single_point_paper("R16 成功草稿", pid2, prompt="R16_GOOD_OLD"), course=c2)["round_id"])
        img_b = unique_png_bytes(1617)
        src_b = write_bytes(self.tmp / "r16_src_b" / "shared.png", img_b)
        fname_b = sha256_bytes(img_b)[:16] + ".png"
        dest_b = self.assets_dir(c2) / fname_b
        self.assertFalse(dest_b.exists(), "R16(b): shared asset should not exist before the race")
        payload_a2 = simple_paper("R16_校验失败", [
            part("q1.1", [pt_ref(pid2, main=False)], prompt="R16_BAD_NEW", answer="A", rubric="R"),
        ], images=[src_b.as_posix()])
        payload_b2 = simple_paper("R16_校验成功", [
            part("q1.1", [pt_ref(pid2, main=True)], prompt="R16_GOOD_NEW", answer="A", rubric="R"),
        ], images=[src_b.as_posix()])
        results_b, errors_b = run_pair(c2, r3, payload_a2, r4, payload_b2, "b")
        self.assertEqual(results_b.get("r16-A"), "error", "R16(b): invalid update must fail validation")
        self.assertIsInstance(errors_b.get("r16-A"), ValueError)
        self.assert_mentions(str(errors_b["r16-A"]), "主测", "is_main")
        self.assertEqual(results_b.get("r16-B"), "ok",
                         f"R16(b): concurrent legal draft update failed: {errors_b.get('r16-B')!r}")
        row_bad = self.db_round(r3, course=c2)
        self.assertEqual(row_bad["state"], "草稿")
        self.assertEqual(row_bad["title"], "R16 校验失败草稿", "failed update must roll back")
        self.assertEqual(json.loads(row_bad["paper_json"])["questions"][0].get("images", []), [])
        row_good = self.db_round(r4, course=c2)
        self.assertEqual(row_good["state"], "草稿")
        self.assertEqual(row_good["title"], "R16_校验成功")
        self.assertEqual(json.loads(row_good["paper_json"])["questions"][0]["images"], [fname_b],
                         "R16(b): successful draft lost its image reference")
        self.assertTrue(dest_b.is_file(),
                        "R16(b): failed validation deleted the concurrent request's shared asset")
        self.assertEqual(dest_b.read_bytes(), img_b)
        self.assertEqual(tree_hashes(self.assets_dir(c2)), {fname_b: sha256_bytes(img_b)},
                         "R16(b): failed request left an unreferenced orphan or temp file")

        # (c)/(d) COMMIT-stage failure: write_tx must own cleanup for both a still-active
        # transaction and a simulated SQLite auto-rollback that released the write lock.
        class _CommitFailConn(sqlite3.Connection):
            def __init__(self, *a, **k):
                super().__init__(*a, **k)
                self.fail_mode = None
                self.observed_in_tx = None
                self.after_fail_hook = None

            def commit(self):
                mode, self.fail_mode = self.fail_mode, None
                if mode == "in_tx":
                    self.observed_in_tx = self.in_transaction
                    raise sqlite3.IntegrityError("FOREIGN KEY constraint failed")
                if mode == "auto_rollback":
                    self.observed_in_tx = self.in_transaction
                    self.rollback()
                    if self.after_fail_hook is not None:
                        self.after_fail_hook(self.in_transaction)
                    raise sqlite3.IntegrityError("FOREIGN KEY constraint failed")
                return super().commit()

        def run_update_with_commit_failure(course, rid, payload, mode, label, after_fail_hook=None):
            paths = store.prep_paths(course)
            payload_file = self.tmp / f"r16_commit_{label}.json"
            payload_file.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")
            conn = sqlite3.connect(str(db_path(course)), factory=_CommitFailConn)
            conn.row_factory = sqlite3.Row
            conn.execute("PRAGMA foreign_keys = ON")
            conn.fail_mode = mode
            conn.after_fail_hook = after_fail_hook
            real_session = rounds_mod.db_session

            @contextlib.contextmanager
            def fake_session(_dir):
                try:
                    yield conn, paths
                finally:
                    with contextlib.suppress(sqlite3.Error):
                        conn.close()

            rounds_mod.db_session = fake_session
            try:
                out = io.StringIO()
                with contextlib.redirect_stdout(out):
                    with self.assertRaises(sqlite3.IntegrityError):
                        rounds_mod.cmd_round_update(types.SimpleNamespace(
                            dir=str(course), id=str(rid), file=str(payload_file), stdin=False))
                return out.getvalue(), conn.observed_in_tx
            finally:
                rounds_mod.db_session = real_session
                with contextlib.suppress(sqlite3.Error):
                    conn.close()

        # (c) commit() raises sqlite3.IntegrityError with the transaction still active.
        c3 = self.new_course("r16_c")
        [pid3] = self.add_points([point_spec("R16 提交失败考点")], course=c3)
        img_shared_c = unique_png_bytes(1620)
        src_shared_c = write_bytes(self.tmp / "r16_src_c" / "shared.png", img_shared_c)
        fname_shared_c = sha256_bytes(img_shared_c)[:16] + ".png"
        dest_shared_c = self.assets_dir(c3) / fname_shared_c
        keep_c = norm_id(self.draft(simple_paper(
            "R16 共享引用轮", [
                part("q1.1", [pt_ref(pid3, main=True)], prompt="R16_KEEP_C", answer="A", rubric="R"),
            ], images=[src_shared_c.as_posix()]), course=c3)["round_id"])
        r5 = norm_id(self.draft(single_point_paper(
            "R16 提交失败草稿", pid3, prompt="R16_COMMIT_OLD_C"), course=c3)["round_id"])
        self.assertTrue(dest_shared_c.is_file())
        self.assertEqual(tree_hashes(self.assets_dir(c3)), {fname_shared_c: sha256_bytes(img_shared_c)})
        img_unique_c = unique_png_bytes(1621)
        src_unique_c = write_bytes(self.tmp / "r16_src_c" / "unique.png", img_unique_c)
        fname_unique_c = sha256_bytes(img_unique_c)[:16] + ".png"
        dest_unique_c = self.assets_dir(c3) / fname_unique_c
        self.assertFalse(dest_unique_c.exists())
        payload_c = simple_paper("R16_提交失败新标题", [
            part("q1.1", [pt_ref(pid3, main=True)], prompt="R16_COMMIT_NEW_C", answer="A", rubric="R"),
        ], images=[src_shared_c.as_posix(), src_unique_c.as_posix()])
        snap_c = self.snapshot(c3)
        stdout_c, observed_c = run_update_with_commit_failure(c3, r5, payload_c, "in_tx", "c")
        self.assertEqual(stdout_c, "", "R16(c): failed update must not print success JSON")
        self.assertIs(observed_c, True, "R16(c): commit failure must occur while transaction is active")
        self.assertEqual(self.snapshot(c3), snap_c, "R16(c): failed commit must leave DB unchanged")
        row_c = self.db_round(r5, course=c3)
        self.assertEqual(row_c["title"], "R16 提交失败草稿")
        self.assertEqual(json.loads(row_c["paper_json"])["questions"][0].get("images", []), [])
        row_keep = self.db_round(keep_c, course=c3)
        self.assertEqual(json.loads(row_keep["paper_json"])["questions"][0]["images"], [fname_shared_c])
        self.assertTrue(dest_shared_c.is_file(), "R16(c): pre-existing shared asset must be kept")
        self.assertEqual(dest_shared_c.read_bytes(), img_shared_c)
        self.assertFalse(dest_unique_c.exists(), "R16(c): request-only new asset must be cleaned up")
        self.assertEqual(tree_hashes(self.assets_dir(c3)), {fname_shared_c: sha256_bytes(img_shared_c)},
                         "R16(c): assets dir must contain only the shared asset (no orphan/temp)")

        # (d) commit() fails after SQLite auto-rolls back (lock released): cleanup must re-acquire
        # the write lock, re-check live references, and keep an asset now referenced elsewhere.
        c4 = self.new_course("r16_d")
        [pid4] = self.add_points([point_spec("R16 自动回滚考点")], course=c4)
        r7 = norm_id(self.draft(single_point_paper(
            "R16 自动回滚草稿", pid4, prompt="R16_D_OLD"), course=c4)["round_id"])
        r8 = norm_id(self.draft(single_point_paper(
            "R16 并发引用草稿", pid4, prompt="R16_D_REF"), course=c4)["round_id"])
        img_shared_d = unique_png_bytes(1622)
        src_shared_d = write_bytes(self.tmp / "r16_src_d" / "shared.png", img_shared_d)
        fname_shared_d = sha256_bytes(img_shared_d)[:16] + ".png"
        dest_shared_d = self.assets_dir(c4) / fname_shared_d
        img_unique_d = unique_png_bytes(1623)
        src_unique_d = write_bytes(self.tmp / "r16_src_d" / "unique.png", img_unique_d)
        fname_unique_d = sha256_bytes(img_unique_d)[:16] + ".png"
        dest_unique_d = self.assets_dir(c4) / fname_unique_d
        self.assertFalse(dest_shared_d.exists())
        self.assertFalse(dest_unique_d.exists())
        payload_d = simple_paper("R16_自动回滚新标题", [
            part("q1.1", [pt_ref(pid4, main=True)], prompt="R16_D_NEW", answer="A", rubric="R"),
        ], images=[src_shared_d.as_posix(), src_unique_d.as_posix()])
        before_r7 = self.db_round(r7, course=c4)
        before_r8 = self.db_round(r8, course=c4)
        snap_d = self.snapshot(c4)
        hook_seen = {}

        def concurrent_reference(in_tx_after_rollback):
            hook_seen["in_tx"] = in_tx_after_rollback
            other = sqlite3.connect(str(db_path(c4)))
            try:
                row8 = other.execute("SELECT paper_json FROM rounds WHERE id = ?", (r8,)).fetchone()
                paper8 = json.loads(row8[0])
                paper8["questions"][0]["images"] = [fname_shared_d]
                other.execute("UPDATE rounds SET paper_json = ? WHERE id = ?",
                              (json.dumps(paper8, ensure_ascii=False), r8))
                other.commit()
            finally:
                other.close()
            hook_seen["shared_exists_before_cleanup"] = dest_shared_d.is_file()
            hook_seen["unique_exists_before_cleanup"] = dest_unique_d.is_file()

        stdout_d, observed_d = run_update_with_commit_failure(
            c4, r7, payload_d, "auto_rollback", "d", after_fail_hook=concurrent_reference)
        self.assertEqual(stdout_d, "", "R16(d): failed update must not print success JSON")
        self.assertIs(observed_d, True, "R16(d): commit() must be entered with an active transaction")
        self.assertIs(hook_seen.get("in_tx"), False,
                      "R16(d): simulated auto-rollback must leave in_transaction False")
        self.assertTrue(hook_seen.get("shared_exists_before_cleanup"),
                        "R16(d): shared asset must exist before reference-aware cleanup")
        self.assertTrue(hook_seen.get("unique_exists_before_cleanup"),
                        "R16(d): request-only asset must exist before reference-aware cleanup")
        after_r7 = self.db_round(r7, course=c4)
        self.assertEqual(after_r7, before_r7, "R16(d): failed update must leave its round unchanged")
        self.assertEqual(json.loads(after_r7["paper_json"])["questions"][0].get("images", []), [])
        self.assertEqual(json.loads(after_r7["paper_json"])["questions"][0]["parts"][0]["prompt"],
                         "R16_D_OLD")
        after_r8 = self.db_round(r8, course=c4)
        for col in ("title", "state", "publish_seq", "published_at", "graded_at", "created_at"):
            self.assertEqual(after_r8[col], before_r8[col], f"R16(d): concurrent round column {col} changed")
        self.assertEqual(json.loads(after_r8["paper_json"])["questions"][0]["images"], [fname_shared_d])
        snap_after = self.snapshot(c4)
        for table in ("course", "points", "grades", "clues"):
            self.assertEqual(snap_after[table], snap_d[table], f"R16(d): failed commit altered table {table}")
        self.assertEqual(len(snap_after["rounds"]), len(snap_d["rounds"]))
        self.assertTrue(dest_shared_d.is_file(),
                        "R16(d): cleanup deleted an asset now referenced by a committed round")
        self.assertEqual(dest_shared_d.read_bytes(), img_shared_d)
        self.assertFalse(dest_unique_d.exists(),
                         "R16(d): unreferenced request-only asset must be cleaned up")
        self.assertEqual(tree_hashes(self.assets_dir(c4)), {fname_shared_d: sha256_bytes(img_shared_d)},
                         "R16(d): assets dir must keep only the referenced asset (no orphan/temp)")

    # ------------------------------------------------------------------
    # R17
    # ------------------------------------------------------------------
    def test_R17_auto_points_and_plan_md_sync_and_out_guard(self):
        """R17: point import/course set/clue add/grade auto-sync 考点.md/备考纲要.md; --out protects both."""
        c = self.new_course("r17", course_name="自动同步课程", exam_date="2026-12-20")
        points_md_path = c / "考点.md"
        outline_md_path = c / "备考纲要.md"
        p_pass, p_prelim, p_retest, _p_na, _p_known, p_obj = self.add_points([
            point_spec("已过考点", chapter="第1章 基础", code="1.1", weight=2,
                       criteria="能独立完成「已过考点」\n并给出可验证结果。"),
            point_spec("初步考点", chapter="第1章 基础", code="1.2", weight=3),
            point_spec("复测考点", chapter="第1章 基础", code="1.3", weight=2),
            point_spec("不考考点", chapter="第2章 扩展", scope="不考", scope_note="超纲不考"),
            point_spec("了解考点", chapter="第2章 扩展", scope="了解", scope_note="仅需了解"),
            point_spec("客观考点", chapter="第1章 基础", code="1.4", weight=2),
        ], course=c)
        self.assertTrue(points_md_path.is_file(), "point import must auto-generate 考点.md")
        md = points_md_path.read_text(encoding="utf-8")
        self.assertIn("# 自动同步课程 · 考点", md)
        self.assertIn("> 考内总计 4 · 已过 0 · 初步过 0 · 待复测 0 · 未测 4 · 目标考试日：2026-12-20", md)
        self.assertIn("## 第1章 基础（已过 0 / 考内 4）", md)
        self.assertIn("## 第2章 扩展（已过 0 / 考内 0）", md)
        self.assertIn("| 编号 | 考点 | 状态 | 权重 |", md)
        self.assertIn("| --- | --- | --- | --- |", md)
        self.assertIn("| 1.1 | 已过考点 | 未测 | 2 |", md)
        self.assertIn("| 1.2 | 初步考点 | 未测 | 3 |", md)
        self.assertIn("| 1.3 | 复测考点 | 未测 | 2 |", md)
        self.assertIn("| 1.4 | 客观考点 | 未测 | 2 |", md)
        # v0.4: 考点.md never renders criteria content nor old indented "> criteria" quote blocks.
        self.assertNotIn("能独立完成「已过考点」", md)
        for line in md.splitlines():
            if line.lstrip().startswith(">"):
                self.assertTrue(line.startswith("> 考内总计 "),
                                f"unexpected blockquote line in 考点.md: {line!r}")
        self.assertIn("**非考内条目**", md)
        self.assertIn("| 编号 | 考点 | 范围 | 说明 |", md)
        self.assertIn("| — | ~~不考考点~~ | 不考 | 超纲不考 |", md)
        self.assertIn("| — | ~~了解考点~~ | 了解 | 仅需了解 |", md)

        # course set roadmap + exam notes + preferences auto-creates 备考纲要.md; preferences are not rendered.
        roadmap = [{
            "chapter": "第1章 基础", "title": "基础轮",
            "point_ids": [p_pass, p_prelim, p_retest], "focus": "打基础",
        }]
        self.course_set({
            "roadmap": roadmap,
            "exam_notes": "NOTES_R17 闭卷笔试",
            "preferences": ["PREF_R17 每次三问"],
        }, course=c)
        self.assertTrue(outline_md_path.is_file(), "course set must auto-generate 备考纲要.md")
        plan = outline_md_path.read_text(encoding="utf-8")
        self.assertIn("# 自动同步课程 · 备考纲要", plan)
        self.assertIn("## 考情与口径", plan)
        self.assertIn("NOTES_R17 闭卷笔试", plan)
        self.assertIn("## 轮次预安排", plan)
        self.assertIn("| 序 | 章节 | 轮次主题 | 目标考点 | 题型侧重 | 当前进度 |", plan)
        self.assertIn("| --- | --- | --- | --- | --- | --- |", plan)
        self.assertIn("| R1 | 第1章 基础 | 基础轮 | 1.1、1.2、1.3 | 打基础 | 已过 0/3（全部未测） |", plan)
        self.assertNotIn("练习偏好", plan)
        self.assertNotIn("PREF_R17 每次三问", plan)

        [cid] = self.clue_add([
            {"content": "CLUE_R17 范围待确认", "chapter": "第1章 基础", "source": "课堂"},
        ], course=c)
        plan = outline_md_path.read_text(encoding="utf-8")
        self.assertIn("## 待补疑点", plan)
        self.assertIn("| 章节 | 疑点 | 来源 |", plan)
        self.assertIn("| --- | --- | --- |", plan)
        self.assertIn("| 第1章 基础 | CLUE_R17 范围待确认 | 课堂 |", plan)
        self.assertNotIn("## 待处理线索", plan)
        self.assertNotIn("## 复习计划", plan)

        # round grade refreshes 考点.md in realtime: ✅ 已过 / 初步过（重点需再过一轮）/ 初步过（客观题需再验）/ 待复测（原理）.
        payload = simple_paper("R17 同步轮", [
            part("q1.1", [pt_ref(p_pass, main=True)], prompt="R17 已过", answer="A1", rubric="R1"),
            part("q1.2", [pt_ref(p_prelim, main=True)], prompt="R17 初步", answer="A2", rubric="R2"),
            part("q1.3", [pt_ref(p_retest, main=True)], prompt="R17 复测", answer="A3", rubric="R3"),
            part("q1.4", [pt_ref(p_obj, main=True, objective=True)], prompt="R17 客观", answer="A4", rubric="R4"),
        ])
        rid, _, _ = self.draft_and_publish(payload, course=c)
        self.grade(rid, [
            gpart("q1.1", [res(p_pass, "全对")], answer_text="作答一", analysis_md="解析一"),
            gpart("q1.2", [res(p_prelim, "全对")], answer_text="作答二", analysis_md="解析二"),
            gpart("q1.3", [res(p_retest, "有错", ["原理"])], answer_text="作答三", analysis_md="解析三"),
            gpart("q1.4", [res(p_obj, "全对")], answer_text="作答四", analysis_md="解析四"),
        ], course=c)
        md = points_md_path.read_text(encoding="utf-8")
        self.assertIn("> 考内总计 4 · 已过 1 · 初步过 2 · 待复测 1 · 未测 0 · 目标考试日：2026-12-20", md)
        self.assertIn("## 第1章 基础（已过 1 / 考内 4）", md)
        self.assertIn("| 1.1 | 已过考点 | ✅ 已过 | 2 |", md)
        self.assertIn("| 1.2 | 初步考点 | 初步过（重点需再过一轮） | 3 |", md)
        self.assertIn("| 1.3 | 复测考点 | 待复测（原理） | 2 |", md)
        self.assertIn("| 1.4 | 客观考点 | 初步过（客观题需再验） | 2 |", md)
        self.assertNotIn("核心二验", md, "考点.md must render human-readable preliminary labels, not internal codes")
        self.assertNotIn("客观二验", md, "考点.md must render human-readable preliminary labels, not internal codes")
        st_prelim = {norm_id(it["id"]): it for it in self.status(course=c)["queues"]["preliminary"]}
        self.assertEqual(list(st_prelim[norm_id(p_prelim)]["preliminary_reasons"]), ["核心二验"])
        self.assertEqual(list(st_prelim[norm_id(p_obj)]["preliminary_reasons"]), ["客观二验"])
        plan = outline_md_path.read_text(encoding="utf-8")
        self.assertIn("| R1 | 第1章 基础 | 基础轮 | 1.1、1.2、1.3 | 打基础 | 已过 1/3（1 待复测 · 1 初步过） |", plan)

        # clue resolve removes the clue from 备考纲要.md.
        self.clue_resolve([{"id": cid, "resolution": "已确认范围"}], course=c)
        plan = outline_md_path.read_text(encoding="utf-8")
        self.assertNotIn("CLUE_R17 范围待确认", plan)
        self.assertNotIn("## 待补疑点", plan)
        self.assertIn("NOTES_R17 闭卷笔试", plan)
        self.assertNotIn("练习偏好", plan)

        # --out protection: 考点.md / 备考纲要.md / 复习计划.md (and ./ variants) rejected, hashes unchanged.
        study_plan = c / "复习计划.md"
        study_plan.write_text("# R17 复习计划\n", encoding="utf-8")
        raw_file = c / "raw" / "r17_raw.md"
        raw_file.parent.mkdir(exist_ok=True)
        raw_file.write_bytes(b"R17_RAW_ORIGINAL_SENTINEL\n")
        asset_file = self.assets_dir(c) / "r17_probe.png"
        asset_file.write_bytes(unique_png_bytes(1717))
        protected = {
            points_md_path: sha256_file(points_md_path),
            outline_md_path: sha256_file(outline_md_path),
            study_plan: sha256_file(study_plan),
        }
        for args in (
            ["export", "points", "--out", "考点.md"],
            ["export", "points", "--out", "./考点.md"],
            ["export", "outline", "--out", "备考纲要.md"],
            ["export", "outline", "--out", "./备考纲要.md"],
            ["export", "outline", "--out", "复习计划.md"],
            ["export", "outline", "--out", "./复习计划.md"],
        ):
            with self.subTest(args=args):
                r = self.expect_fail(*args, course=c, cwd=c)
                self.assertEqual(r.returncode, 1)
                self.assertIn("受保护路径", r.stderr, fmt_cli(r))
                if "复习计划.md" in args[-1]:
                    self.assertIn("复习计划.md", r.stderr, fmt_cli(r))
        for path, before in protected.items():
            self.assertEqual(sha256_file(path), before,
                             f"protected markdown mutated by export --out: {path.name}")

        # --- guard_out_path bypass matrix ---
        root_page = self.root_page(c)
        db_file = db_path(c)
        view_file = self.view_page(rid, c)
        protected_paths = [points_md_path, outline_md_path, study_plan, root_page, db_file, view_file,
                           raw_file, asset_file]
        hashes_before = {p: sha256_file(p) for p in protected_paths}
        root_entries_before = sorted(p.name for p in c.iterdir())
        ext, dev = "\\\\?\\", "\\\\.\\"
        bypass_targets = [
            ("ext-prep-db", ext + str(db_file)),
            ("ext-prep-db-root", ext + str(c / "prep.db")),
            ("ext-root", ext + str(root_page)),
            ("ext-points", ext + str(points_md_path)),
            ("ext-outline", ext + str(outline_md_path)),
            ("ext-plan", ext + str(study_plan)),
            ("dev-root", dev + str(root_page)),
            ("trailing-dot", "考点.md."),
            ("trailing-space", "考点.md "),
            ("trailing-dot-outline", "备考纲要.md."),
            ("trailing-space-outline", "备考纲要.md "),
            ("trailing-dot-plan", "复习计划.md."),
            ("trailing-space-plan", "复习计划.md "),
            ("ads-points", "考点.md:stream"),
            ("ads-outline", "备考纲要.md:stream"),
            ("ads-plan", "复习计划.md:stream"),
            ("ads-db", "prep.db::$DATA"),
            ("ads-db-rel", "_agent/prep/prep.db::$DATA"),
            ("case-root", "练习.HTML"),
            ("case-plan", "复习计划.MD"),
            ("dotdot-rel", "sub/../考点.md"),
            ("dotdot-outline", "sub/../备考纲要.md"),
            ("dotdot-plan", "sub/../复习计划.md"),
            ("abs-points", str(points_md_path)),
            ("abs-outline", str(outline_md_path)),
            ("abs-plan", str(study_plan)),
            ("abs-db", str(db_file)),
            ("abs-root", str(root_page)),
        ]
        for label, target in bypass_targets:
            with self.subTest(bypass=label, target=target):
                r = self.run_cli("export", "points", "--out", target, course=c, cwd=c)
                self.assertEqual(r.returncode, 1, fmt_cli(r))
                self.assertIn("受保护路径", r.stderr, fmt_cli(r))
                for path, before in hashes_before.items():
                    self.assertEqual(sha256_file(path), before,
                                     f"protected file mutated by bypass {label}: {path}")
                self.assertEqual(sorted(p.name for p in c.iterdir()), root_entries_before,
                                 f"bypass {label} created or removed a course-root entry")
        hl_dir = self.tmp / "r17_hardlinks"
        hl_dir.mkdir()
        hardlink_sources = [
            ("hl-points", points_md_path), ("hl-outline", outline_md_path),
            ("hl-plan", study_plan), ("hl-db", db_file), ("hl-root", root_page),
            ("hl-view", view_file), ("hl-asset", asset_file), ("hl-raw", raw_file),
        ]
        hardlink_hashes = {src: sha256_file(src) for _, src in hardlink_sources}
        for label, src in hardlink_sources:
            link = hl_dir / f"{label}_{src.name}"
            try:
                os.link(src, link)
            except OSError as exc:
                self.fail(f"hardlink {label}: os.link must work in same-volume temp dir, got {exc!r}")
            with self.subTest(hardlink=label):
                r = self.run_cli("export", "points", "--out", str(link), course=c, cwd=c)
                self.assertEqual(r.returncode, 1, fmt_cli(r))
                self.assertIn("受保护路径", r.stderr, fmt_cli(r))
                self.assertEqual(sha256_file(src), hardlink_hashes[src],
                                 f"hardlink bypass {label} mutated protected file")
                self.assertEqual(sha256_file(link), hardlink_hashes[src],
                                 f"hardlink bypass {label} mutated external link")

        # --- bare CR / U+2028 in point fields and clue content must not break lines or forge checkboxes ---
        self.update_points([{
            "id": p_retest,
            "name": "复测\r考点\u2028甲",
            "criteria": "验收\r标准\u2028续行",
        }], course=c)
        md = points_md_path.read_text(encoding="utf-8")
        self.assertIn("| 1.3 | 复测 考点 甲 | 待复测（原理） | 2 |", md,
                      "bare CR/U+2028 in point name must flatten to one table cell")
        self.assertNotIn("验收 标准 续行", md, "criteria must never be rendered into 考点.md")
        self.assertNotIn("\r", md)
        self.assertNotIn(chr(0x2028), md)
        self.assertIsNone(re.search(r"^\s*- \[x\].*复测", md, flags=re.M),
                          "bare CR/U+2028 in point name forged a checked line")
        [inject_cid] = self.clue_add([
            {"content": "线索\r注入\u2028- [x] 伪造已过", "chapter": "第1章 基础"},
        ], course=c)
        plan = outline_md_path.read_text(encoding="utf-8")
        self.assertIn("| 第1章 基础 | 线索 注入 - [x] 伪造已过 | — |", plan)
        self.assertNotIn("\r", plan)
        self.assertNotIn(chr(0x2028), plan)
        self.assertIsNone(re.search(r"^\s*- \[x\]", plan, flags=re.M),
                          "bare CR/U+2028 in clue content forged a checked line in 备考纲要.md")
        self.clue_resolve([{"id": inject_cid, "resolution": "注入回归测试清理"}], course=c)

        # --- nested ATX headings in 备考纲要.md 考情 are downgraded; fenced code and < > are untouched ---
        nested_notes = ("# 一级标题\n\n正文 $a < b$ 与 `code <tag>`\n\n```text\n# 代码内注释\n```\n\n"
                        "## 二级标题\n\n~~~\n# 波浪注释\n~~~\n\n### 考情三级")
        self.course_set({"exam_notes": nested_notes}, course=c)
        plan = outline_md_path.read_text(encoding="utf-8")
        self.assertIn("\n### 一级标题\n", plan)
        self.assertIn("\n#### 二级标题\n", plan)
        self.assertIn("\n##### 考情三级\n", plan)
        self.assertIn("\n# 代码内注释\n", plan, "heading-like line inside ``` fence must not be shifted")
        self.assertIn("\n# 波浪注释\n", plan, "heading-like line inside ~~~ fence must not be shifted")
        self.assertIn("正文 $a < b$ 与 `code <tag>`", plan, "exam notes markdown must not escape < or >")
        self.assertNotIn("&lt;", plan)

        # P2-8: 0-3 space indented ATX headings shift; stricter fence length matching keeps code intact.
        strict_notes = ("正文开头\n\n"
                        "  ## 缩进二级\n\n"
                        "````md\n# 四反引号代码内\n```\n# 仍在代码内\n```text\n````\n\n"
                        "### 围栏后三级")
        self.course_set({"exam_notes": strict_notes}, course=c)
        plan = outline_md_path.read_text(encoding="utf-8")
        self.assertIn("\n  #### 缩进二级\n", plan)
        self.assertIn("\n# 四反引号代码内\n```\n# 仍在代码内\n```text\n", plan,
                      "shorter/info-string fences inside a 4-backtick fence must not close it")
        self.assertIn("\n##### 围栏后三级\n", plan)

        # --- course set touching only preferences must not rewrite 考点.md / 备考纲要.md (busy directories) ---
        points_md_path.unlink()
        points_md_path.mkdir()
        (points_md_path / "sentinel.txt").write_text("BUSY", encoding="utf-8")
        outline_md_path.unlink()
        outline_md_path.mkdir()
        (outline_md_path / "sentinel.txt").write_text("BUSY", encoding="utf-8")
        try:
            cs = self.course_set({"preferences": ["PREF_R17_ONLY 仅更新偏好"]}, course=c)
            self.assertEqual(cs["course"]["preferences"], ["PREF_R17_ONLY 仅更新偏好"])
            self.assertTrue(points_md_path.is_dir(),
                            "course set must not rewrite 考点.md for preferences-only change")
            self.assertTrue(outline_md_path.is_dir(),
                            "course set must not rewrite 备考纲要.md for preferences-only change")
        finally:
            (points_md_path / "sentinel.txt").unlink()
            points_md_path.rmdir()
            (outline_md_path / "sentinel.txt").unlink()
            outline_md_path.rmdir()

        # --- point update / split (linked clue triggers 备考纲要.md) / delete auto-sync ---
        self.update_points([{"id": p_prelim, "name": "初步考点改名"}], course=c)
        md = points_md_path.read_text(encoding="utf-8")
        self.assertIn("| 1.2 | 初步考点改名 | 初步过（重点需再过一轮） | 3 |", md)
        self.assertNotIn("**1.2 初步考点**", md)
        self.assertTrue(outline_md_path.is_file(), "point update with roadmap must restore 备考纲要.md")

        self.clue_add([
            {"content": "SPLIT_CLUE 关联线索", "chapter": "第2章 扩展", "point_id": _p_known},
        ], course=c)
        outline_md_path.unlink()
        split_data = self.split_point(_p_known, [
            {"name": "了解子点甲", "criteria": "原子点验收甲"},
            {"name": "了解子点乙", "criteria": "原子点验收乙"},
        ], course=c)
        child_a, child_b = norm_ids(split_data["children"])
        self.assertTrue(outline_md_path.is_file(), "split with linked clue must auto-sync 备考纲要.md")
        self.assertIn("SPLIT_CLUE 关联线索", outline_md_path.read_text(encoding="utf-8"))
        md = points_md_path.read_text(encoding="utf-8")
        self.assertIn("~~了解子点甲~~", md)
        self.assertIn("~~了解子点乙~~", md)
        self.ok_json("point", "delete", str(child_b), course=c)
        md = points_md_path.read_text(encoding="utf-8")
        self.assertNotIn("了解子点乙", md)
        self.assertIn("了解子点甲", md)

        # --- prep sync / prep sync --all-views: read-only lossless rebuild ---
        mk = self.ok_json("export", "mistakes", "--html", course=c)
        self.assertGreaterEqual(mk.get("count", 0), 1, f"expected at least one mistake item: {mk!r}")
        mistakes_path = c / "_agent" / "prep" / "views" / "mistakes.html"
        self.assertTrue(mistakes_path.is_file())
        mistakes_before = sha256_file(mistakes_path)
        self.ok_json("sync", "--all-views", course=c)  # bring history views up to date before snapshotting
        self.assertEqual(sha256_file(mistakes_path), mistakes_before,
                         "sync --all-views must not rewrite views/mistakes.html")
        snap_before = self.snapshot(c)
        points_before = points_md_path.read_text(encoding="utf-8")
        outline_before = outline_md_path.read_text(encoding="utf-8")
        root_before = root_page.read_text(encoding="utf-8")
        view_before = view_file.read_text(encoding="utf-8")

        for p in (points_md_path, outline_md_path, root_page, view_file):
            p.unlink()
        synced = self.ok_json("sync", course=c)
        self.assertEqual(synced.get("root_page"), "练习.html")
        self.assertTrue(synced.get("points_md"))
        self.assertTrue(synced.get("outline_md"))
        self.assertNotIn("plan_md", synced)
        self.assertEqual(synced.get("views"), [])
        self.assertEqual(points_md_path.read_text(encoding="utf-8"), points_before)
        self.assertEqual(outline_md_path.read_text(encoding="utf-8"), outline_before)
        self.assertEqual(root_page.read_text(encoding="utf-8"), root_before)
        self.assertFalse(view_file.exists(), "prep sync without --all-views must not rebuild history views")
        self.assertEqual(self.snapshot(c), snap_before, "prep sync must not mutate DB")

        for p in (points_md_path, outline_md_path, root_page):
            p.unlink()
        synced2 = self.ok_json("sync", "--all-views", course=c)
        self.assertEqual(synced2.get("root_page"), "练习.html")
        self.assertTrue(synced2.get("points_md"))
        self.assertTrue(synced2.get("outline_md"))
        self.assertEqual(norm_ids(synced2.get("views") or []), [rid])
        self.assertEqual(points_md_path.read_text(encoding="utf-8"), points_before)
        self.assertEqual(outline_md_path.read_text(encoding="utf-8"), outline_before)
        self.assertEqual(root_page.read_text(encoding="utf-8"), root_before)
        self.assertTrue(view_file.is_file())
        self.assertEqual(view_file.read_text(encoding="utf-8"), view_before)
        self.assertEqual(self.snapshot(c), snap_before, "prep sync --all-views must not mutate DB")
        self.assertEqual(sha256_file(mistakes_path), mistakes_before,
                         "sync --all-views must not rewrite existing views/mistakes.html")
        mistakes_txt = mistakes_path.read_text(encoding="utf-8")
        self.assertIn("R17 复测", mistakes_txt)
        self.assertIn("错题本", mistakes_txt)

    # ------------------------------------------------------------------
    # R18
    # ------------------------------------------------------------------
    def test_R18_choice_a_answer_images_no_bloat(self):
        """R18: Scheme A inlines no shared answer image for 11 text parts while keeping the pure-image answer inline."""
        c = self.new_course("r18")
        [pid] = self.add_points([point_spec("R18 答卷图考点", weight=2)], course=c)
        src_dir = self.tmp / "r18_src"
        shared_bytes = unique_png_bytes(1801) + b"\x00" * 150000
        pure_bytes = unique_png_bytes(1802)
        shared_src = write_bytes(src_dir / "shared_answer.png", shared_bytes)
        pure_src = write_bytes(src_dir / "pure_answer.png", pure_bytes)
        shared_name = sha256_bytes(shared_bytes)[:16] + ".png"
        pure_name = sha256_bytes(pure_bytes)[:16] + ".png"
        shared_b64 = base64.b64encode(shared_bytes).decode("ascii")

        text_keys = [f"q1.{i}" for i in range(1, 12)]
        pure_key = "q1.12"
        all_keys = text_keys + [pure_key]
        parts_payload = [
            part(k, [pt_ref(pid, main=True)], prompt=f"R18 设问 {k}", answer=f"ANS_{k}", rubric=f"RUB_{k}")
            for k in all_keys
        ]
        rid, _, _ = self.draft_and_publish(simple_paper("R18 答卷图轮", parts_payload), course=c)
        grade_parts = [
            gpart(k, [res(pid, "全对")], answer_text=f"文字作答 {k}",
                  answer_refs=[shared_src.as_posix()], analysis_md=f"解析 {k}")
            for k in text_keys
        ]
        grade_parts.append(gpart(pure_key, [res(pid, "全对")], answer_text="",
                                 answer_refs=[pure_src.as_posix()], analysis_md="纯图解析"))
        self.grade(rid, grade_parts, course=c)

        # assets keep both referenced files exactly.
        assets = self.assets_dir(c)
        self.assertEqual((assets / shared_name).read_bytes(), shared_bytes)
        self.assertEqual((assets / pure_name).read_bytes(), pure_bytes)

        for label, path in (("练习.html", self.root_page(c)),
                            ("views/r1.html", self.view_page(rid, c))):
            with self.subTest(page=label):
                raw_bytes = path.read_bytes()
                raw = raw_bytes.decode("utf-8")
                self.assertNotIn(shared_b64, raw,
                                 f"{label}: shared answer PNG base64 must not be inlined")
                dom = parse_html(raw)
                decoded = decoded_images(dom)
                self.assertNotIn(shared_bytes, decoded,
                                 f"{label}: shared answer PNG must not be inlined for text parts")
                self.assertEqual(decoded.count(pure_bytes), 1,
                                 f"{label}: pure-image answer PNG must be inlined exactly once")
                self.assertEqual(raw.count("data:image/"), 1,
                                 f"{label}: exactly one data:image/ (pure-image answer) expected, "
                                 f"got {raw.count('data:image/')}")
                s_pure = find_part_section(dom, pure_key)
                self.assertIn(pure_bytes, decoded_images(s_pure),
                              f"{label}: pure-image answer not in {pure_key} section")
                for k in text_keys:
                    sec = find_part_section(dom, k)
                    self.assertNotIn(shared_bytes, decoded_images(sec),
                                     f"{label}: text part {k} inlined the shared answer image")

        # assets/ and round show --for-grade retain every attachment reference.
        self.assertTrue((assets / shared_name).is_file())
        self.assertTrue((assets / pure_name).is_file())
        shown = self.show(rid, "--for-grade", course=c)
        rows = shown.get("existing_grades") or []
        refs_by_part = {}
        for row in rows:
            pkey = row.get("part_key") or row.get("part")
            refs = grade_row_value(row, "answer_refs")
            if isinstance(refs, str):
                refs = parse_json_col(refs)
            refs_by_part[pkey] = list(refs or [])
        self.assertEqual(set(refs_by_part), set(all_keys),
                         f"show --for-grade must keep all 12 parts' grade rows: {sorted(refs_by_part)}")
        for k in text_keys:
            self.assertEqual(refs_by_part[k], [shared_name], f"{k} refs not retained")
        self.assertEqual(refs_by_part[pure_key], [pure_name], "pure-image refs not retained")
        dump = json_text(shown)
        self.assertIn(shared_name, dump)
        self.assertIn(pure_name, dump)

        # export mistakes --html follows Scheme A: no shared inline for text answers,
        # inline only for whitespace-only answer_text, missing attachment degrades to the 无法显示 erratum.
        c2 = self.new_course("r18_mistakes")
        [pid2] = self.add_points([point_spec("R18 错题图考点", weight=2)], course=c2)
        miss_src = write_bytes(self.tmp / "r18_src" / "missing_answer.png", unique_png_bytes(1803))
        miss_name = sha256_bytes(miss_src.read_bytes())[:16] + ".png"
        paper2 = simple_paper("R18 错题图轮", [
            part("q1.1", [pt_ref(pid2, main=True)], prompt="R18_M1 设问", answer="A_M1", rubric="R_M1"),
            part("q1.2", [pt_ref(pid2, main=True)], prompt="R18_M2 设问", answer="A_M2", rubric="R_M2"),
            part("q1.3", [pt_ref(pid2, main=True)], prompt="R18_M3 设问", answer="A_M3", rubric="R_M3"),
        ])
        rid2, _, _ = self.draft_and_publish(paper2, course=c2)
        self.grade(rid2, [
            gpart("q1.1", [res(pid2, "有错", ["方法"])], answer_text="文字作答 M1",
                  answer_refs=[shared_src.as_posix()], analysis_md="解析 M1"),
            gpart("q1.2", [res(pid2, "粗心", ["计算"])], answer_text=" \n\t",
                  answer_refs=[pure_src.as_posix()], analysis_md="解析 M2"),
            gpart("q1.3", [res(pid2, "有错", ["原理"])], answer_text="",
                  answer_refs=[miss_src.as_posix()], analysis_md="解析 M3"),
        ], course=c2)
        assets2 = self.assets_dir(c2)
        self.assertTrue((assets2 / miss_name).is_file(), "missing-asset fixture must be stored first")
        (assets2 / miss_name).unlink()  # simulate attachment missing at render time
        mk2 = self.ok_json("export", "mistakes", "--html", course=c2)
        self.assertEqual(mk2.get("count"), 3, f"expected 3 mistake items: {mk2!r}")
        mistakes_path = c2 / "_agent" / "prep" / "views" / "mistakes.html"
        self.assertTrue(mistakes_path.is_file())
        mraw = mistakes_path.read_text(encoding="utf-8")
        self.assertEqual(mraw.count("data:image/"), 1,
                         "mistakes.html: only the whitespace-only answer's pure image may be inlined")
        self.assertNotIn(shared_b64, mraw, "mistakes.html: text-answered part must not inline the shared image")
        mdom = parse_html(mraw)
        mdecoded = decoded_images(mdom)
        self.assertNotIn(shared_bytes, mdecoded)
        self.assertEqual(mdecoded.count(pure_bytes), 1)
        self.assertIn("答卷 1 无法显示，请让 Agent 核对附件后重新生成页面。", mdom.visible_text(),
                      "missing attachment must render the recovery erratum without crashing")
        self.assertNotIn(miss_name, mdom.visible_text(),
                         "missing attachment must not expose the hashed asset filename")
        m1 = find_part_section(mdom, "q1.1")
        m2 = find_part_section(mdom, "q1.2")
        m3 = find_part_section(mdom, "q1.3")
        self.assertEqual(decoded_images(m1), [], "text-answered part must not inline answer image")
        self.assertIn(pure_bytes, decoded_images(m2), "whitespace-only answer_text must inline its image")
        self.assertEqual(decoded_images(m3), [], "missing attachment must not inline any image")
        self.assertIn("无法显示", m3.visible_text())
        self.assertIn("答卷 1 无法显示，请让 Agent 核对附件后重新生成页面。", m3.visible_text())
        self.assertNotIn(miss_name, m3.visible_text())
        self.assertNotIn(miss_name, mraw, "mistakes.html must not leak hashed missing asset filename")
        self.assertNotIn("无法显示", m1.visible_text())

    # ------------------------------------------------------------------
    # R21
    # ------------------------------------------------------------------
    def test_R21_guide_grade_lists_verdict_and_cause_enums(self):
        """R21: guide grade --json lists all 6 verdicts and all 6 causes for both first grade and regrade."""
        c = self.new_course("r21")
        data = self.ok_json("guide", "grade", "--json", course=c)
        fields = data.get("fields")
        self.assertIsInstance(fields, dict, f"guide grade --json fields must be a mapping: {data!r}")
        verdicts = ("全对", "粗心", "有错", "非独立", "未做", "废题")
        causes = ("记忆", "原理", "方法", "审题", "计算", "漏写")
        for key in ("round grade 首次", "round grade 改判"):
            with self.subTest(field=key):
                self.assertIn(key, fields, f"guide grade --json missing field entry {key!r}")
                spec = fields[key]
                blob = json.dumps(spec, ensure_ascii=False)
                if isinstance(spec, (list, tuple)) and len(spec) >= 3 and isinstance(spec[2], str):
                    blob += "\n" + spec[2]
                for token in verdicts:
                    self.assertIn(token, blob, f"{key}: missing verdict enum {token!r}")
                for token in causes:
                    self.assertIn(token, blob, f"{key}: missing cause enum {token!r}")

    # ------------------------------------------------------------------
    # R22
    # ------------------------------------------------------------------
    def test_R22_post_commit_sync_failure_and_prep_sync_recovery(self):
        """R22: post-commit derived-file failures report 已提交/不要重复/prep sync with empty stdout and no temp residue; prep sync recovers read-only."""
        # (1) round grade with 考点.md replaced by a directory.
        c1 = self.new_course("r22_grade")
        [pid1] = self.add_points([point_spec("R22 批改考点")], course=c1)
        rid1, _, _ = self.draft_and_publish(simple_paper("R22 批改轮", [
            part("q1.1", [pt_ref(pid1, main=True)], prompt="R22_G 设问", answer="R22_G 标答", rubric="R22_G 采分"),
        ]), course=c1)
        pmd1 = c1 / "考点.md"
        self.assertTrue(pmd1.is_file())
        pmd1.unlink()
        pmd1.mkdir()
        r = self.run_cli("round", "grade", str(rid1), obj={"parts": [
            gpart("q1.1", [res(pid1, "全对")], answer_text="R22_G_作答", analysis_md="R22_G_解析"),
        ]}, course=c1)
        self.assertNotEqual(r.returncode, 0, fmt_cli(r))
        self.assertEqual(r.stdout, "", "failed post-commit sync must not print success JSON")
        for needle in ("已提交", "不要重复批改", "prep sync"):
            self.assertIn(needle, r.stderr, fmt_cli(r))
        self.assertEqual(self.db_round(rid1, course=c1)["state"], "已批改")
        view1 = self.view_page(rid1, c1)
        self.assertTrue(view1.is_file())
        for label, path in (("views/r1.html", view1), ("练习.html", self.root_page(c1))):
            txt = path.read_text(encoding="utf-8")
            self.assertIn("R22_G_作答", txt, f"{label} must be updated despite 考点.md failure")
            self.assertIn("R22_G_解析", txt, f"{label} must be updated despite 考点.md failure")
        self.assertEqual(list(c1.rglob(".prep-tmp-*")), [], "no .prep-tmp-* leftovers allowed")
        pmd1.rmdir()
        snap1 = self.snapshot(c1)
        self.ok_json("sync", course=c1)
        self.assertTrue(pmd1.is_file())
        self.assertIn("R22 批改考点", pmd1.read_text(encoding="utf-8"))
        self.assertEqual(self.snapshot(c1), snap1, "prep sync must not mutate DB")

        # (2) point import with 考点.md as a directory.
        c2 = self.new_course("r22_import")
        pmd2 = c2 / "考点.md"
        pmd2.mkdir()
        r = self.run_cli("point", "import", obj=[point_spec("R22 导入考点")], course=c2)
        self.assertNotEqual(r.returncode, 0, fmt_cli(r))
        self.assertEqual(r.stdout, "", "failed post-commit sync must not print success JSON")
        for needle in ("已提交", "不要重复", "prep sync"):
            self.assertIn(needle, r.stderr, fmt_cli(r))
        rows = self.db_query("SELECT * FROM points", course=c2)
        self.assertEqual([row["name"] for row in rows], ["R22 导入考点"])
        self.assertEqual(list(c2.rglob(".prep-tmp-*")), [], "no .prep-tmp-* leftovers allowed")
        pmd2.rmdir()
        snap2 = self.snapshot(c2)
        self.ok_json("sync", course=c2)
        self.assertTrue(pmd2.is_file())
        self.assertIn("R22 导入考点", pmd2.read_text(encoding="utf-8"))
        self.assertEqual(self.snapshot(c2), snap2, "prep sync must not mutate DB")

        # (3) clue add with 备考纲要.md as a directory.
        c3 = self.new_course("r22_clue")
        outline3 = c3 / "备考纲要.md"
        outline3.mkdir()
        r = self.run_cli("clue", "add", obj=[{"content": "R22 线索内容", "chapter": "第1章"}], course=c3)
        self.assertNotEqual(r.returncode, 0, fmt_cli(r))
        self.assertEqual(r.stdout, "", "failed post-commit sync must not print success JSON")
        for needle in ("已提交", "不要重复", "prep sync"):
            self.assertIn(needle, r.stderr, fmt_cli(r))
        clues = self.db_query("SELECT * FROM clues", course=c3)
        self.assertEqual([row["content"] for row in clues], ["R22 线索内容"])
        self.assertEqual(list(c3.rglob(".prep-tmp-*")), [], "no .prep-tmp-* leftovers allowed")
        outline3.rmdir()
        snap3 = self.snapshot(c3)
        self.ok_json("sync", course=c3)
        self.assertTrue(outline3.is_file())
        outline3_txt = outline3.read_text(encoding="utf-8")
        self.assertIn("R22 线索内容", outline3_txt)
        self.assertIn("## 待补疑点", outline3_txt)
        self.assertNotIn("练习偏好", outline3_txt)
        self.assertEqual(self.snapshot(c3), snap3, "prep sync must not mutate DB")

        # (4) course set with 备考纲要.md as a directory.
        c4 = self.new_course("r22_course")
        outline4 = c4 / "备考纲要.md"
        outline4.mkdir()
        r = self.run_cli("course", "set", obj={"exam_notes": "R22 新考情正文"}, course=c4)
        self.assertNotEqual(r.returncode, 0, fmt_cli(r))
        self.assertEqual(r.stdout, "", "failed post-commit sync must not print success JSON")
        for needle in ("已提交", "prep sync"):
            self.assertIn(needle, r.stderr, fmt_cli(r))
        self.assertEqual(self.course_show(course=c4)["course"]["exam_notes"], "R22 新考情正文")
        self.assertEqual(list(c4.rglob(".prep-tmp-*")), [], "no .prep-tmp-* leftovers allowed")
        outline4.rmdir()
        snap4 = self.snapshot(c4)
        self.ok_json("sync", course=c4)
        self.assertTrue(outline4.is_file())
        outline4_txt = outline4.read_text(encoding="utf-8")
        self.assertIn("R22 新考情正文", outline4_txt)
        self.assertIn("## 考情与口径", outline4_txt)
        self.assertNotIn("复习计划", outline4_txt)
        self.assertNotIn("练习偏好", outline4_txt)
        self.assertEqual(self.snapshot(c4), snap4, "prep sync must not mutate DB")
        guide = self.ok_json("guide", "grade", "--json", course=c4)
        self.assertIn("sync [--all-views]", guide.get("commands") or [])

    # ------------------------------------------------------------------
    # R23
    # ------------------------------------------------------------------
    def test_R23_roadmap_lifecycle_status_and_outline_sync(self):
        """R23: roadmap validation/lifecycle pruning, outline sync/progress/recovery, status, export and sync."""
        c = self.new_course("r23", course_name="R23 纲要课程", exam_date="2026-12-20")
        a, b, cc, na, known, off = self.add_points([
            point_spec("R23 考点甲", chapter="第1章", code="1.1", weight=2),
            point_spec("R23 考点乙", chapter="第1章", code="1.2", weight=2),
            point_spec("R23 考点丙", chapter="第2章", code="2.1", weight=3),
            point_spec("R23 不考点", chapter="第2章", scope="不考", scope_note="超纲"),
            point_spec("R23 了解点", chapter="第2章", scope="了解", scope_note="仅了解"),
            point_spec("R23 待停用点", chapter="第3章", code="3.1", weight=2),
        ], course=c)
        self.update_points([{"id": off, "status": "已停用"}], course=c)
        outline_path = c / "备考纲要.md"

        # --- course set roadmap validation: multi-round reuse accepted, [] clears ---
        live_rm = [
            {"chapter": "第1章", "title": "第一轮", "point_ids": [a, b], "focus": "基础"},
            {"chapter": "第2章", "title": "第二轮", "point_ids": [a, cc], "focus": "综合"},
        ]
        self.course_set({"roadmap": live_rm}, course=c)
        self.assertEqual(self.course_show(course=c)["course"]["roadmap"], live_rm)
        st_live = self.status(course=c)
        self.assertIs(st_live["course"]["has_roadmap"], True)
        self.assertEqual([item["label"] for item in st_live["roadmap"]], ["R1", "R2"])
        self.assertEqual(st_live["roadmap"][0]["point_ids"], [a, b])
        self.assertEqual(st_live["roadmap"][1]["point_ids"], [a, cc],
                         "same point_id may be reused across different roadmap rounds")

        res_clear = self.course_set({"roadmap": []}, course=c)
        self.assertNotIn("warnings", res_clear)
        self.assertEqual(self.course_show(course=c)["course"]["roadmap"], [])
        st_clear = self.status(course=c)
        self.assertIs(st_clear["course"]["has_roadmap"], False)
        self.assertEqual(st_clear["roadmap"], [])
        self.assertFalse("轮次预安排" in outline_path.read_text(encoding="utf-8"))

        base_rm = [{"chapter": "第1章", "title": "基线轮", "point_ids": [a, b], "focus": "基线"}]
        self.course_set({"roadmap": base_rm}, course=c)
        snap = self.snapshot(c)
        outline_hash = sha256_file(outline_path)
        root_hash = sha256_file(self.root_page(c))

        def reject(payload, needles, label):
            with self.subTest(case=label):
                r = self.expect_fail("course", "set", obj=payload, course=c)
                self.assert_mentions(r.combined, *needles)
                self.assertEqual(self.snapshot(c), snap,
                                 f"rejected roadmap must not alter DB ({label})")
                self.assertEqual(sha256_file(outline_path), outline_hash,
                                 f"rejected roadmap must not rewrite 备考纲要.md ({label})")
                self.assertEqual(sha256_file(self.root_page(c)), root_hash,
                                 f"rejected roadmap must not rewrite root page ({label})")

        reject({"roadmap": [{"chapter": "第1章", "title": "同轮重复",
                             "point_ids": [a, a], "focus": ""}]},
               ("point_ids", "重复", f"p{a}"), "duplicate point in same round")
        reject({"roadmap": [{"chapter": "第1章", "title": "空轮",
                             "point_ids": [], "focus": ""}]},
               ("point_ids", "非空"), "empty point_ids")
        reject({"roadmap": [{"chapter": "第2章", "title": "不考点",
                             "point_ids": [na], "focus": ""}]},
               (f"p{na}", "不考", "考内"), "scope 不考 rejected")
        reject({"roadmap": [{"chapter": "第2章", "title": "了解点",
                             "point_ids": [known], "focus": ""}]},
               (f"p{known}", "了解", "考内"), "scope 了解 rejected")
        reject({"roadmap": [{"chapter": "第3章", "title": "停用点",
                             "point_ids": [off], "focus": ""}]},
               (f"p{off}", "已停用", "有效"), "deactivated point rejected")
        reject({"roadmap": [{"chapter": "第x章", "title": "不存在点",
                             "point_ids": [999999], "focus": ""}]},
               ("999999", "不存在"), "nonexistent point rejected")
        reject({"plan_md": "旧字段不应被接受"}, ("plan_md", "未知"), "legacy plan_md rejected")
        reject({"roadmap": base_rm, "plan_md": "旧字段并存"}, ("plan_md", "未知"),
               "legacy plan_md mixed rejected")
        self.assertEqual(self.course_show(course=c)["course"]["roadmap"], base_rm)

        # --- uncovered in-scope points produce accurate warnings ---
        res_unc = self.course_set({"roadmap": [
            {"chapter": "第1章", "title": "只覆甲", "point_ids": [a], "focus": ""},
        ]}, course=c)
        warns = [str(w) for w in (res_unc.get("warnings") or [])]
        unc = [w for w in warns if "未覆盖" in w]
        self.assertEqual(len(unc), 1, f"expected exactly one uncovered warning: {warns!r}")
        self.assertIn("roadmap 未覆盖", unc[0])
        self.assertRegex(unc[0], rf"(?<!\d)p{b}(?!\d)")
        self.assertRegex(unc[0], rf"(?<!\d)p{cc}(?!\d)")
        self.assertNotRegex(unc[0], rf"(?<!\d)p{a}(?!\d)")
        for absent in (off, na, known):
            self.assertNotRegex(unc[0], rf"(?<!\d)p{absent}(?!\d)",
                                f"non-covered-eligible p{absent} must not appear in warning")

        # --- lifecycle roadmap with cross-round point reuse ---
        life_rm = [
            {"chapter": "第1章 基础", "title": "分裂轮", "point_ids": [a, b], "focus": "拆分"},
            {"chapter": "第2章 提升", "title": "移出轮", "point_ids": [b, cc], "focus": "移出清理"},
            {"chapter": "第3章 冲刺", "title": "删除轮", "point_ids": [cc], "focus": "删除清空"},
        ]
        self.course_set({"roadmap": life_rm}, course=c)

        # point split expands parent ID in place into child IDs (order preserved) and syncs 备考纲要.md.
        split_resp = self.split_point(a, [
            {"name": "R23 子甲", "criteria": "R23 子甲验收标准"},
            {"name": "R23 子乙", "criteria": "R23 子乙验收标准"},
        ], course=c)
        a1, a2 = norm_ids(split_resp["children"])
        self.assertEqual(self.course_show(course=c)["course"]["roadmap"], [
            {"chapter": "第1章 基础", "title": "分裂轮", "point_ids": [a1, a2, b], "focus": "拆分"},
            {"chapter": "第2章 提升", "title": "移出轮", "point_ids": [b, cc], "focus": "移出清理"},
            {"chapter": "第3章 冲刺", "title": "删除轮", "point_ids": [cc], "focus": "删除清空"},
        ])
        outline = outline_path.read_text(encoding="utf-8")
        self.assertIn("| R1 | 第1章 基础 | 分裂轮 | R23 子甲、R23 子乙、1.2 | 拆分 | 已过 0/3（全部未测） |", outline)
        self.assertNotIn("1.1", outline)

        # point update deactivate cleans roadmap; partial removal gives no empty-round warning.
        upd_b = self.update_points([{"id": b, "status": "已停用"}], course=c)
        self.assertEqual(upd_b.get("updated"), 1)
        self.assertFalse(any("自动移除" in str(w) for w in (upd_b.get("warnings") or [])),
                         f"partial removal must not warn: {upd_b.get('warnings')!r}")
        self.assertEqual(self.course_show(course=c)["course"]["roadmap"], [
            {"chapter": "第1章 基础", "title": "分裂轮", "point_ids": [a1, a2], "focus": "拆分"},
            {"chapter": "第2章 提升", "title": "移出轮", "point_ids": [cc], "focus": "移出清理"},
            {"chapter": "第3章 冲刺", "title": "删除轮", "point_ids": [cc], "focus": "删除清空"},
        ])
        outline = outline_path.read_text(encoding="utf-8")
        self.assertIn("| R1 | 第1章 基础 | 分裂轮 | R23 子甲、R23 子乙 | 拆分 | 已过 0/2（全部未测） |", outline)

        # point update moving out of 考内 removes point; rounds emptied are auto-deleted with warnings.
        upd_cc = self.update_points([{"id": cc, "scope": "了解"}], course=c)
        warns_cc = [str(w) for w in (upd_cc.get("warnings") or [])]
        joined_cc = "\n".join(warns_cc)
        self.assertIn("移出轮", joined_cc)
        self.assertIn("删除轮", joined_cc)
        self.assertNotIn("分裂轮", joined_cc)
        self.assertEqual(len([w for w in warns_cc if "自动移除该计划轮次" in w]), 2,
                         f"expected two emptied-round warnings: {warns_cc!r}")
        self.assertEqual(self.course_show(course=c)["course"]["roadmap"], [
            {"chapter": "第1章 基础", "title": "分裂轮", "point_ids": [a1, a2], "focus": "拆分"},
        ])
        outline = outline_path.read_text(encoding="utf-8")
        self.assertIn("| R1 | 第1章 基础 | 分裂轮 | R23 子甲、R23 子乙 | 拆分 | 已过 0/2（全部未测） |", outline)
        self.assertNotIn("移出轮", outline)
        self.assertNotIn("删除轮", outline)

        # point delete cleans roadmap and warns when its whole plan round is emptied.
        [solo] = self.add_points([
            point_spec("R23 删除单点", chapter="第4章", code="4.1", weight=2),
        ], course=c)
        self.course_set({"roadmap": [
            {"chapter": "第1章 基础", "title": "分裂轮", "point_ids": [a1, a2], "focus": "拆分"},
            {"chapter": "第4章", "title": "删除清空轮", "point_ids": [solo], "focus": "删除"},
        ]}, course=c)
        del_res = self.ok_json("point", "delete", str(solo), course=c)
        self.assertEqual(norm_id(del_res["deleted"]), solo)
        warns_del = [str(w) for w in (del_res.get("warnings") or [])]
        self.assertEqual(len(warns_del), 1, f"expected one emptied-round warning: {warns_del!r}")
        self.assertIn("删除清空轮", warns_del[0])
        self.assertIn("自动移除该计划轮次", warns_del[0])
        self.assertEqual(self.course_show(course=c)["course"]["roadmap"], [
            {"chapter": "第1章 基础", "title": "分裂轮", "point_ids": [a1, a2], "focus": "拆分"},
        ])
        outline = outline_path.read_text(encoding="utf-8")
        self.assertNotIn("删除清空轮", outline)
        self.assertIn("R23 子甲", outline)

        # preferences-only update must not touch 备考纲要.md (busy directory proves no write attempted).
        outline_path.unlink()
        outline_path.mkdir()
        (outline_path / "busy.txt").write_text("R23_BUSY", encoding="utf-8")
        try:
            res_pref = self.course_set({"preferences": ["R23 偏好一句"]}, course=c)
            self.assertEqual(res_pref["course"]["preferences"], ["R23 偏好一句"])
            self.assertTrue(outline_path.is_dir(),
                            "preferences-only course set must not rewrite 备考纲要.md")
        finally:
            (outline_path / "busy.txt").unlink()
            outline_path.rmdir()

        # --- round grade refreshes 备考纲要.md derived progress; busy outline dir yields commit-aware PageError ---
        g_pass, g_retest, g_ok, g_untested = self.add_points([
            point_spec("R23 全过点", chapter="第5章 进度", weight=2),
            point_spec("R23 复测点", chapter="第5章 进度", weight=2),
            point_spec("R23 同行过点", chapter="第5章 进度", weight=2),
            point_spec("R23 未测点", chapter="第5章 进度", weight=2),
        ], course=c)
        progress_rm = [
            {"chapter": "第5章 进度", "title": "全过轮", "point_ids": [g_pass], "focus": "全过路径"},
            {"chapter": "第5章 进度", "title": "复测轮", "point_ids": [g_retest, g_ok], "focus": "复测路径"},
            {"chapter": "第5章 进度", "title": "未测轮", "point_ids": [g_untested, a1, a2], "focus": "未测路径"},
        ]
        res_prog = self.course_set({"roadmap": progress_rm}, course=c)
        self.assertNotIn("warnings", res_prog, f"all active 考内 points must be covered: {res_prog!r}")
        outline = outline_path.read_text(encoding="utf-8")
        self.assertIn("| R1 | 第5章 进度 | 全过轮 | R23 全过点 | 全过路径 | 已过 0/1（全部未测） |", outline)
        self.assertIn("| R2 | 第5章 进度 | 复测轮 | R23 复测点、R23 同行过点 | 复测路径 | 已过 0/2（全部未测） |", outline)
        self.assertIn("| R3 | 第5章 进度 | 未测轮 | R23 未测点、R23 子甲、R23 子乙 | 未测路径 | 已过 0/3（全部未测） |", outline)

        payload = simple_paper("R23 进度轮", [
            part("q1.1", [pt_ref(g_pass, main=True)], prompt="全过", answer="A1", rubric="R1"),
            part("q1.2", [pt_ref(g_retest, main=True)], prompt="复测", answer="A2", rubric="R2"),
            part("q1.3", [pt_ref(g_ok, main=True)], prompt="同行过", answer="A3", rubric="R3"),
        ])
        d = self.draft(payload, course=c)
        rid = norm_id(d["round_id"])
        self.publish(rid, course=c)
        outline_path.unlink()
        outline_path.mkdir()
        (outline_path / "busy.txt").write_text("R23_BUSY", encoding="utf-8")
        grade_parts = [
            gpart("q1.1", [res(g_pass, "全对")], answer_text="作1", analysis_md="析1"),
            gpart("q1.2", [res(g_retest, "有错", ["原理"])], answer_text="作2", analysis_md="析2"),
            gpart("q1.3", [res(g_ok, "全对")], answer_text="作3", analysis_md="析3"),
        ]
        r = self.run_cli("round", "grade", str(rid), obj={"parts": grade_parts}, course=c)
        self.assertNotEqual(r.returncode, 0, fmt_cli(r))
        self.assertEqual(r.stdout, "", "post-commit grade sync failure must not print success JSON")
        for needle in ("已提交", "不要重复批改", "prep sync"):
            self.assertIn(needle, r.stderr, fmt_cli(r))
        self.assertIn("备考纲要.md", r.stderr, fmt_cli(r))
        self.assertEqual(self.db_round(rid, course=c)["state"], "已批改")
        self.assertEqual(len(self.db_grades(rid, course=c)), 3)
        self.assertTrue(self.view_page(rid, c).is_file())
        (outline_path / "busy.txt").unlink()
        outline_path.rmdir()
        snap_after_grade = self.snapshot(c)
        synced = self.ok_json("sync", course=c)
        self.assertTrue(synced.get("outline_md"))
        self.assertTrue(outline_path.is_file())
        self.assertEqual(self.snapshot(c), snap_after_grade, "prep sync recovery must not mutate DB")
        outline = outline_path.read_text(encoding="utf-8")
        self.assertIn("| R1 | 第5章 进度 | 全过轮 | R23 全过点 | 全过路径 | ✅ 1/1 已过 |", outline)
        self.assertIn("| R2 | 第5章 进度 | 复测轮 | R23 复测点、R23 同行过点 | 复测路径 | 已过 1/2（1 待复测） |", outline)
        self.assertIn("| R3 | 第5章 进度 | 未测轮 | R23 未测点、R23 子甲、R23 子乙 | 未测路径 | 已过 0/3（全部未测） |", outline)
        self.assertNotIn("练习偏好", outline)
        self.assertNotIn("R23 偏好一句", outline)

        # --- status --json and text: roadmap with per-round progress, has_roadmap, has_study_plan_file ---
        st = self.status(course=c)
        self.assertIs(st["course"]["has_roadmap"], True)
        self.assertNotIn("has_plan", st["course"])
        self.assertEqual([item["label"] for item in st["roadmap"]], ["R1", "R2", "R3"])
        self.assertEqual(st["roadmap"][0]["progress"],
                         {"passed": 1, "preliminary": 0, "retest": 0, "untested": 0, "total": 1})
        self.assertEqual(st["roadmap"][1]["progress"],
                         {"passed": 1, "preliminary": 0, "retest": 1, "untested": 0, "total": 2})
        self.assertEqual(st["roadmap"][2]["progress"],
                         {"passed": 0, "preliminary": 0, "retest": 0, "untested": 3, "total": 3})
        self.assertEqual(st["roadmap"][1]["point_labels"], ["R23 复测点", "R23 同行过点"])
        self.assertEqual(st["roadmap"][2]["point_labels"], ["R23 未测点", "R23 子甲", "R23 子乙"])
        self.assertIs(st["has_study_plan_file"], False)
        st_text0 = self.ok("status", course=c).stdout
        self.assertIn("轮次纲要：共 3 轮（已清 1 轮）；下一未清：R2 第5章 进度 · 复测轮（1/2）", st_text0)
        self.assertNotIn("按天计划", st_text0)

        study_plan = c / "复习计划.md"
        study_plan.write_text("# 复习计划\n", encoding="utf-8")
        try:
            st2 = self.status(course=c)
            self.assertIs(st2["has_study_plan_file"], True)
            st_text1 = self.ok("status", course=c).stdout
            self.assertIn("按天计划：复习计划.md（已建立）", st_text1)
            self.assertIn("轮次纲要：共 3 轮（已清 1 轮）", st_text1)
            self.assertIn("R2 第5章 进度 · 复测轮（1/2）", st_text1)
        finally:
            study_plan.unlink()
        st3 = self.status(course=c)
        self.assertIs(st3["has_study_plan_file"], False)
        self.assertNotIn("按天计划", self.ok("status", course=c).stdout)

        # --- export outline (stdout + --out) succeeds; export plan is rejected ---
        out_stdout = self.export_text("outline", course=c)
        self.assertIn("| R1 | 第5章 进度 | 全过轮 | R23 全过点 | 全过路径 | ✅ 1/1 已过 |", out_stdout)
        self.assertIn("| R2 | 第5章 进度 | 复测轮 | R23 复测点、R23 同行过点 | 复测路径 | 已过 1/2（1 待复测） |", out_stdout)
        self.assertIn("| R3 | 第5章 进度 | 未测轮 | R23 未测点、R23 子甲、R23 子乙 | 未测路径 | 已过 0/3（全部未测） |", out_stdout)
        self.assertNotIn("练习偏好", out_stdout)
        out_path = self.tmp / "r23_exports" / "outline.md"
        out_r = self.ok("export", "outline", "--out", str(out_path), course=c, cwd=c)
        self.assertEqual(out_r.json().get("chars"), len(out_stdout))
        self.assertTrue(out_path.is_file())
        out_bytes = out_path.read_bytes()
        self.assertNotIn(b"\r\n", out_bytes, "export --out must write LF line endings on every platform")
        self.assertNotIn(b"\r", out_bytes, "export --out must not contain bare CR")
        self.assertEqual(out_bytes, out_stdout.encode("utf-8"),
                         "export --out bytes must be byte-identical to stdout payload (LF)")
        self.assertEqual(out_path.read_text(encoding="utf-8"), out_stdout)
        legacy = self.expect_fail("export", "plan", course=c, expect_code=None)
        self.assertTrue(legacy.stderr.strip())

        # --- sync --all-views must not rewrite existing views/mistakes.html (sha256 unchanged) ---
        mk = self.ok_json("export", "mistakes", "--html", course=c)
        self.assertEqual(mk.get("count"), 1, f"expected one mistake item: {mk!r}")
        mistakes_path = c / "_agent" / "prep" / "views" / "mistakes.html"
        self.assertTrue(mistakes_path.is_file())
        self.assertIn("错题本", mistakes_path.read_text(encoding="utf-8"))
        mistakes_path.write_text(
            mistakes_path.read_text(encoding="utf-8") + "\n<!-- R23_KEEP_MISTAKES_SENTINEL -->\n",
            encoding="utf-8")
        mistakes_hash = sha256_file(mistakes_path)
        snap_sync = self.snapshot(c)
        synced_views = self.ok_json("sync", "--all-views", course=c)
        self.assertEqual(norm_ids(synced_views.get("views") or []), [rid])
        self.assertEqual(sha256_file(mistakes_path), mistakes_hash,
                         "sync --all-views must not rewrite existing views/mistakes.html")
        self.assertIn("R23_KEEP_MISTAKES_SENTINEL", mistakes_path.read_text(encoding="utf-8"))
        self.assertTrue(self.view_page(rid, c).is_file())
        self.assertEqual(self.snapshot(c), snap_sync, "prep sync --all-views must not mutate DB")

        # --- P1-2: point split expands only 考内 children; non-scope children are skipped with warnings ---
        cm = self.new_course("r23_split_mix", course_name="R23 拆分课程", exam_date="2026-12-20")
        c_anchor, c_mix_parent, c_all_parent = self.add_points([
            point_spec("R23 拆分锚点", chapter="第1章 混合", code="1.1", weight=2),
            point_spec("R23 拆分混合父", chapter="第1章 混合", code="1.2", weight=2),
            point_spec("R23 拆分全非父", chapter="第2章 全非", code="2.1", weight=2),
        ], course=cm)
        self.course_set({"roadmap": [
            {"chapter": "第1章 混合", "title": "混合轮", "point_ids": [c_mix_parent, c_anchor], "focus": "混合拆分"},
            {"chapter": "第2章 全非", "title": "全非轮", "point_ids": [c_all_parent], "focus": "全非拆分"},
        ]}, course=cm)
        mix_resp = self.split_point(c_mix_parent, [
            {"name": "R23 混合考内子", "criteria": "R23 混合考内验收", "scope": "考内"},
            {"name": "R23 混合不考子", "criteria": "R23 混合不考验收", "scope": "不考"},
        ], course=cm)
        mix_kid, mix_skip = norm_ids(mix_resp["children"])
        mix_warns = [str(w) for w in (mix_resp.get("warnings") or [])]
        skip_warns = [w for w in mix_warns if "非考内子点" in w]
        self.assertEqual(len(skip_warns), 1, f"expected one skipped non-scope warning: {mix_warns!r}")
        self.assertIn("未加入 roadmap", skip_warns[0])
        self.assertRegex(skip_warns[0], rf"(?<!\d)p{mix_skip}(?!\d)")
        self.assertNotRegex(skip_warns[0], rf"(?<!\d)p{mix_kid}(?!\d)")
        rm_mix = self.course_show(course=cm)["course"]["roadmap"]
        self.assertEqual(rm_mix[0]["point_ids"], [mix_kid, c_anchor],
                         "split must expand only 考内 children in place, preserving order")
        self.assertEqual(rm_mix[1]["point_ids"], [c_all_parent],
                         "rounds without the split parent stay untouched")
        split_scope = {pid: self.point(pid, course=cm)["scope"] for pid in (mix_kid, mix_skip)}
        self.assertEqual(split_scope, {mix_kid: "考内", mix_skip: "不考"})

        all_resp = self.split_point(c_all_parent, [
            {"name": "R23 全非子甲", "criteria": "R23 全非验收甲", "scope": "了解"},
            {"name": "R23 全非子乙", "criteria": "R23 全非验收乙", "scope": "不考"},
        ], course=cm)
        all_skip_ids = norm_ids(all_resp["children"])
        all_warns = [str(w) for w in (all_resp.get("warnings") or [])]
        emptied = [w for w in all_warns if "自动移除该计划轮次" in w]
        self.assertEqual(len(emptied), 1, f"expected one emptied-round warning: {all_warns!r}")
        self.assertIn("全非轮", emptied[0])
        skip_all = [w for w in all_warns if "非考内子点" in w]
        self.assertEqual(len(skip_all), 1, f"expected one skipped non-scope warning: {all_warns!r}")
        rm_after = self.course_show(course=cm)["course"]["roadmap"]
        self.assertEqual([r["title"] for r in rm_after], ["混合轮"],
                         "all-non-scope split must auto-remove the emptied plan round")
        self.assertEqual(rm_after[0]["point_ids"], [mix_kid, c_anchor])
        all_rm_ids = [pid for item in rm_after for pid in item["point_ids"]]
        for sid in all_skip_ids:
            self.assertRegex(skip_all[0], rf"(?<!\d)p{sid}(?!\d)")
            self.assertNotIn(sid, all_rm_ids, "non-scope split children must never enter roadmap")

        # --- P1-6: status --chapter filters roadmap + text 下一未清; has_roadmap remains whole-course ---
        cs = self.new_course("r23_chapter", course_name="R23 分章课程", exam_date="2026-12-20")
        ch1p, ch2p, ch3p = self.add_points([
            point_spec("R23 分章点甲", chapter="第1章 分章", code="1.1", weight=2),
            point_spec("R23 分章点乙", chapter="第2章 分章", code="2.1", weight=2),
            point_spec("R23 分章点丙", chapter="第3章 分章", code="3.1", weight=2),
        ], course=cs)
        res_ch_rm = self.course_set({"roadmap": [
            {"chapter": "第1章 分章", "title": "第一章轮", "point_ids": [ch1p], "focus": "一"},
            {"chapter": "第2章 分章", "title": "第二章轮", "point_ids": [ch2p], "focus": "二"},
            {"chapter": "综合", "title": "跨章综合轮", "point_ids": [ch1p, ch3p], "focus": "综合"},
        ]}, course=cs)
        self.assertNotIn("warnings", res_ch_rm, f"all 考内 points are covered: {res_ch_rm!r}")
        st_ch3 = self.status("--chapter", "第3章 分章", course=cs)
        self.assertIs(st_ch3["course"]["has_roadmap"], True,
                      "has_roadmap must still reflect the whole course")
        self.assertEqual([it["label"] for it in st_ch3["roadmap"]], ["R3"],
                         "chapter filter keeps rounds of that chapter or containing its points")
        st_ch3_text = self.ok("status", "--chapter", "第3章 分章", course=cs).stdout
        self.assertIn("轮次纲要：共 1 轮（已清 0 轮）；下一未清：R3 综合 · 跨章综合轮（0/2）", st_ch3_text)
        self.assertNotIn("第一章轮", st_ch3_text)
        st_ch2 = self.status("--chapter", "第2章 分章", course=cs)
        self.assertEqual([it["label"] for it in st_ch2["roadmap"]], ["R2"])
        st_ch2_text = self.ok("status", "--chapter", "第2章 分章", course=cs).stdout
        self.assertIn("轮次纲要：共 1 轮（已清 0 轮）；下一未清：R2 第2章 分章 · 第二章轮（0/1）", st_ch2_text)
        st_ch1 = self.status("--chapter", "第1章 分章", course=cs)
        self.assertEqual([it["label"] for it in st_ch1["roadmap"]], ["R1", "R3"])
        st_ch1_text = self.ok("status", "--chapter", "第1章 分章", course=cs).stdout
        self.assertIn("轮次纲要：共 2 轮（已清 0 轮）；下一未清：R1 第1章 分章 · 第一章轮（0/1）", st_ch1_text)
        self.assertNotIn("第二章轮", st_ch1_text)
        st_full = self.status(course=cs)
        self.assertEqual([it["label"] for it in st_full["roadmap"]], ["R1", "R2", "R3"])
        st_none = self.status("--chapter", "第4章 无轮", course=cs)
        self.assertIs(st_none["course"]["has_roadmap"], True)
        self.assertEqual(st_none["roadmap"], [])
        st_none_text = self.ok("status", "--chapter", "第4章 无轮", course=cs).stdout
        self.assertNotIn("轮次纲要", st_none_text)

        # --- P1-4: legacy v0.3 DB probe fails cleanly with zero mutation and zero Traceback ---
        old_dir = self.tmp / "r23_old_v03"
        old_prep = old_dir / "_agent" / "prep"
        old_prep.mkdir(parents=True)
        old_db = old_prep / "prep.db"
        old_conn = sqlite3.connect(str(old_db))
        try:
            old_conn.executescript(
                "CREATE TABLE course (id INTEGER PRIMARY KEY CHECK (id = 1), name TEXT NOT NULL, "
                "exam_date TEXT, exam_notes TEXT NOT NULL DEFAULT '', preferences_json TEXT NOT NULL DEFAULT '[]', "
                "plan_md TEXT NOT NULL DEFAULT '', updated_at TEXT NOT NULL);"
                "CREATE TABLE points (id INTEGER PRIMARY KEY AUTOINCREMENT, chapter TEXT NOT NULL, "
                "code TEXT NOT NULL DEFAULT '', name TEXT NOT NULL, criteria TEXT NOT NULL DEFAULT '', "
                "scope TEXT NOT NULL DEFAULT '考内', weight INTEGER NOT NULL DEFAULT 2, "
                "scope_note TEXT NOT NULL DEFAULT '', source TEXT NOT NULL DEFAULT '', split_from INTEGER, "
                "status TEXT NOT NULL DEFAULT '有效', created_at TEXT NOT NULL);"
                "INSERT INTO course(id, name, updated_at) VALUES (1, 'R23 旧版课程', '2025-01-01T00:00:00Z');"
                "PRAGMA user_version = 3;"
            )
            old_conn.commit()
        finally:
            old_conn.close()
        old_sha = sha256_file(old_db)
        for old_args in (("status",), ("status", "--json"), ("course", "show"), ("course", "show", "--json")):
            r_old = self.run_cli(*old_args, course=old_dir)
            self.assertEqual(r_old.returncode, 1, fmt_cli(r_old))
            self.assertIn("错误：", r_old.stderr, fmt_cli(r_old))
            self.assertIn("版本不兼容", r_old.stderr, fmt_cli(r_old))
            self.assertNotIn("Traceback", r_old.stderr, fmt_cli(r_old))
            self.assertNotIn("Traceback", r_old.stdout, fmt_cli(r_old))
        r_old_imp = self.run_cli("point", "import", obj=[point_spec("R23 旧库导入点")], course=old_dir)
        self.assertEqual(r_old_imp.returncode, 1, fmt_cli(r_old_imp))
        self.assertIn("错误：", r_old_imp.stderr, fmt_cli(r_old_imp))
        self.assertIn("版本不兼容", r_old_imp.stderr, fmt_cli(r_old_imp))
        self.assertNotIn("Traceback", r_old_imp.stderr, fmt_cli(r_old_imp))
        self.assertEqual(sha256_file(old_db), old_sha, "legacy v0.3 DB must remain byte-identical")
        self.assertEqual(sorted(p.name for p in old_prep.iterdir()), ["prep.db"],
                         "rejected legacy DB must not leave journal/wal sidecar files")

        # --- P2-11: preferences/exam_notes/roadmap-only course set and clue add/resolve skip 练习.html ---
        cr = self.new_course("r23_rootbusy", course_name="R23 根页占用课程", exam_date="2026-12-20")
        rp1, rp2 = self.add_points([
            point_spec("R23 根页占用点甲", chapter="第1章 占用", weight=2),
            point_spec("R23 根页占用点乙", chapter="第1章 占用", weight=2),
        ], course=cr)
        root_busy = self.root_page(cr)
        root_busy.unlink()
        root_busy.mkdir()
        (root_busy / "busy.txt").write_text("R23_ROOT_BUSY", encoding="utf-8")
        try:
            res_busy_pref = self.course_set({"preferences": ["R23 占用偏好"]}, course=cr)
            self.assertEqual(res_busy_pref["course"]["preferences"], ["R23 占用偏好"])
            res_busy_notes = self.course_set({"exam_notes": "R23 占用考情"}, course=cr)
            self.assertEqual(res_busy_notes["course"]["exam_notes"], "R23 占用考情")
            res_busy_rm = self.course_set({"roadmap": [
                {"chapter": "第1章 占用", "title": "占用轮", "point_ids": [rp1, rp2], "focus": "占用"},
            ]}, course=cr)
            self.assertEqual(len(res_busy_rm["course"]["roadmap"]), 1)
            busy_clues = self.clue_add([
                {"content": "R23 占用线索", "chapter": "第1章 占用"},
            ], course=cr)
            self.assertEqual(len(busy_clues), 1)
            self.assertIn("R23 占用线索", (cr / "备考纲要.md").read_text(encoding="utf-8"))
            busy_resolved = self.clue_resolve([
                {"id": busy_clues[0], "resolution": "已核对"},
            ], course=cr)
            self.assertEqual(busy_resolved, busy_clues)
            self.assertTrue(root_busy.is_dir(), "busy root-page directory must be left untouched")
            self.assertTrue((root_busy / "busy.txt").is_file())
            self.assertIn("R23 占用考情", (cr / "备考纲要.md").read_text(encoding="utf-8"))
        finally:
            (root_busy / "busy.txt").unlink()
            root_busy.rmdir()

    # ------------------------------------------------------------------
    # R24
    # ------------------------------------------------------------------
    def test_R24_tabular_points_and_outline_md_escaping(self):
        """R24: 考点.md is tabular (no criteria/quote); 备考纲要.md tables escape pipes and flatten breaks; export points keeps criteria."""
        c = self.new_course("r24", course_name="R24 表格课程", exam_date="2026-12-20")
        CR, LS = chr(13), chr(0x2028)
        inj_chapter = f"R24 章a\\|b|节{CR}换{LS}行"
        inj_name = f"R24 名|字foo\\|{CR}换{LS}行"
        crit = "R24_CRITERIA_SENTINEL_DO_NOT_RENDER_IN_POINTS_MD"
        excl_name = f"R24 排除a~~b|名{CR}换{LS}行"
        excl_note = f"超|纲{CR}注{LS}释"
        p_main, _p_excl = self.add_points([
            point_spec(inj_name, chapter=inj_chapter, code="1.1", weight=3, criteria=crit),
            point_spec(excl_name, chapter="R24 外|章", scope="不考", weight=1,
                       criteria="R24_EXCL_CRITERIA_SENTINEL", scope_note=excl_note),
        ], course=c)
        inj_title = f"R24 标题a\\|b|甲{CR}乙{LS}丙"
        inj_focus = f"R24 侧重|A{CR}B{LS}C"
        self.course_set({
            "exam_notes": "R24_EXAM_NOTES_SENTINEL 闭卷笔试",
            "roadmap": [{
                "chapter": inj_chapter, "title": inj_title,
                "point_ids": [p_main], "focus": inj_focus,
            }],
            "preferences": ["R24_PREF_SENTINEL 每次三问"],
        }, course=c)
        inj_clue = f"R24 线索a~~b|一{CR}二{LS}三"
        inj_clue_ch = f"R24 线索章a\\|b|X{CR}Y{LS}Z"
        inj_src = f"来源|Sfoo\\|T{CR}U{LS}V"
        self.clue_add([{"content": inj_clue, "chapter": inj_clue_ch, "source": inj_src}], course=c)

        points_md_path = c / "考点.md"
        outline_path = c / "备考纲要.md"
        self.assertTrue(points_md_path.is_file())
        self.assertTrue(outline_path.is_file())
        md_bytes = points_md_path.read_bytes()
        outline_bytes = outline_path.read_bytes()
        md = md_bytes.decode("utf-8")
        outline = outline_bytes.decode("utf-8")
        for label, raw_bytes in (("考点.md", md_bytes), ("备考纲要.md", outline_bytes)):
            self.assertNotIn(b"\r", raw_bytes, f"{label}: raw CR found in file")
            decoded = raw_bytes.decode("utf-8")
            self.assertNotIn(chr(0x2028), decoded, f"{label}: raw U+2028 found in file")
            self.assertNotIn(chr(0x2029), decoded, f"{label}: raw U+2029 found in file")

        def table_cells(line):
            """按奇偶反斜杠感知的未转义 | 切分表格行（绝不做朴素 replace）。"""
            s = line.strip()
            if not (s.startswith("|") and s.endswith("|")):
                return None
            cells, buf, bs = [], [], 0
            for ch in s[1:-1]:
                if ch == "|" and bs % 2 == 0:
                    cells.append("".join(buf).strip())
                    buf = []
                    bs = 0
                    continue
                buf.append(ch)
                if ch == "\\":
                    bs += 1
                else:
                    bs = 0
            cells.append("".join(buf).strip())
            return cells

        def md_unescape(cell):
            out, i = [], 0
            while i < len(cell):
                if cell[i] == "\\" and i + 1 < len(cell):
                    out.append(cell[i + 1])
                    i += 2
                else:
                    out.append(cell[i])
                    i += 1
            return "".join(out)

        # --- 考点.md: chapter 4-col table + non-scope 4-col table, no criteria or quote block ---
        self.assertIn("# R24 表格课程 · 考点", md)
        self.assertIn("> 考内总计 1 · 已过 0 · 初步过 0 · 待复测 0 · 未测 1 · 目标考试日：2026-12-20", md)
        self.assertIn("## R24 章a\\|b|节 换 行（已过 0 / 考内 1）", md)
        self.assertIn("| 编号 | 考点 | 状态 | 权重 |", md)
        self.assertIn("| --- | --- | --- | --- |", md)
        self.assertIn(r"| 1.1 | R24 名\|字foo\\\| 换 行 | 未测 | 3 |", md)
        self.assertIn("**非考内条目**", md)
        self.assertIn("| 编号 | 考点 | 范围 | 说明 |", md)
        self.assertIn(r"| — | ~~R24 排除a\~\~b\|名 换 行~~ | 不考 | 超\|纲 注 释 |", md)
        self.assertNotIn(crit, md, "考点.md must not render criteria content")
        self.assertNotIn("R24_EXCL_CRITERIA_SENTINEL", md)
        for line in md.splitlines():
            if line.lstrip().startswith(">"):
                self.assertTrue(line.startswith("> 考内总计 "),
                                f"考点.md must not contain criteria quote blocks: {line!r}")
        md_table_lines = [ln for ln in md.splitlines() if ln.lstrip().startswith("|")]
        self.assertEqual(len(md_table_lines), 6, f"expected 2 header/sep/row tables: {md_table_lines!r}")
        md_rows = []
        for line in md_table_lines:
            cells = table_cells(line)
            self.assertIsNotNone(cells, f"malformed 考点.md table row: {line!r}")
            self.assertEqual(len(cells), 4, f"考点.md table row must have 4 columns: {line!r}")
            md_rows.append(cells)
        self.assertEqual(md_rows[0], ["编号", "考点", "状态", "权重"])
        self.assertEqual(md_rows[1], ["---", "---", "---", "---"])
        self.assertEqual(md_rows[3], ["编号", "考点", "范围", "说明"])
        in_scope_row = next(r for r in md_rows if r[0] == "1.1")
        self.assertEqual(md_unescape(in_scope_row[1]), "R24 名|字foo\\| 换 行")
        self.assertEqual(md_unescape(in_scope_row[2]), "未测")
        excl_row = next(r for r in md_rows if r[0] == "—")
        self.assertEqual(excl_row[1], r"~~R24 排除a\~\~b\|名 换 行~~")
        self.assertTrue(excl_row[1].startswith("~~") and excl_row[1].endswith("~~"))
        self.assertEqual(excl_row[1].count("~~"), 2,
                         "inner ~~ must be escaped so the strikethrough is not split")
        self.assertEqual(md_unescape(excl_row[1][2:-2]), "R24 排除a~~b|名 换 行")
        self.assertEqual(md_unescape(excl_row[2]), "不考")
        self.assertEqual(md_unescape(excl_row[3]), "超|纲 注 释")
        self.assertEqual(md.count(r"R24 名\|字foo\\\| 换 行"), 1)
        self.assertIn(r"\|", md)

        # --- 备考纲要.md: exam info + 6-col roadmap table + 3-col clue table; no practice preferences ---
        self.assertIn("# R24 表格课程 · 备考纲要", outline)
        self.assertIn("> 目标考试日：2026-12-20", outline)
        self.assertIn("## 考情与口径", outline)
        self.assertIn("R24_EXAM_NOTES_SENTINEL 闭卷笔试", outline)
        self.assertIn("## 轮次预安排", outline)
        self.assertIn("| 序 | 章节 | 轮次主题 | 目标考点 | 题型侧重 | 当前进度 |", outline)
        self.assertIn("| --- | --- | --- | --- | --- | --- |", outline)
        self.assertIn(r"| R1 | R24 章a\\\|b\|节 换 行 | R24 标题a\\\|b\|甲 乙 丙 | 1.1 | R24 侧重\|A B C | 已过 0/1（全部未测） |", outline)
        self.assertIn("## 待补疑点", outline)
        self.assertIn("| 章节 | 疑点 | 来源 |", outline)
        self.assertIn("| --- | --- | --- |", outline)
        self.assertIn(r"| R24 线索章a\\\|b\|X Y Z | R24 线索a~~b\|一 二 三 | 来源\|Sfoo\\\|T U V |", outline)
        self.assertNotIn("练习偏好", outline)
        self.assertNotIn("R24_PREF_SENTINEL", outline)
        section = ""
        outline_table_rows = 0
        roadmap_rows, clue_rows = [], []
        for line in outline.splitlines():
            if line.startswith("## "):
                section = line
            if line.lstrip().startswith("|"):
                outline_table_rows += 1
                cells = table_cells(line)
                self.assertIsNotNone(cells, f"malformed 备考纲要.md table row: {line!r}")
                if "轮次预安排" in section:
                    self.assertEqual(len(cells), 6,
                                     f"轮次预安排 row must have 6 columns: {line!r}")
                    roadmap_rows.append(cells)
                elif "待补疑点" in section:
                    self.assertEqual(len(cells), 3,
                                     f"待补疑点 row must have 3 columns: {line!r}")
                    clue_rows.append(cells)
                else:
                    self.fail(f"unexpected table outside roadmap/clue sections: {line!r}")
        self.assertEqual(outline_table_rows, 6,
                         "expected roadmap table (header/sep/row) + clue table (header/sep/row)")
        self.assertEqual(len(roadmap_rows), 3)
        self.assertEqual(len(clue_rows), 3)
        self.assertEqual(roadmap_rows[0], ["序", "章节", "轮次主题", "目标考点", "题型侧重", "当前进度"])
        self.assertEqual(clue_rows[0], ["章节", "疑点", "来源"])
        self.assertEqual([md_unescape(c) for c in roadmap_rows[2]],
                         ["R1", "R24 章a\\|b|节 换 行", "R24 标题a\\|b|甲 乙 丙", "1.1",
                          "R24 侧重|A B C", "已过 0/1（全部未测）"])
        self.assertEqual([md_unescape(c) for c in clue_rows[2]],
                         ["R24 线索章a\\|b|X Y Z", "R24 线索a~~b|一 二 三", "来源|Sfoo\\|T U V"])

        # --- export points still carries full 验收标准 (criteria) ---
        exported = self.export_text("points", course=c)
        self.assertIn("验收标准：", exported)
        self.assertIn(crit, exported)
        self.assertIn("R24_EXCL_CRITERIA_SENTINEL", exported)

    # ------------------------------------------------------------------
    # R26
    # ------------------------------------------------------------------
    def test_R26_catalog_write_commands_begin_immediate_locks(self):
        """R26: catalog write commands acquire BEGIN IMMEDIATE before reading/validating and re-check state under the lock."""
        store, _rounds_mod = load_engine()
        import importlib
        catalog_mod = importlib.import_module("_prep.catalog")

        class _TxProbeConn:
            """Forward to a real connection, signalling when write_tx issues BEGIN IMMEDIATE."""

            def __init__(self, real, reached):
                self._real = real
                self._reached = reached

            def execute(self, sql, parameters=()):
                if sql.strip().upper() == "BEGIN IMMEDIATE":
                    self._reached.set()
                return self._real.execute(sql, parameters)

            def __getattr__(self, name):
                return getattr(self._real, name)

        def run_blocked(worker_call, course, label, mutate_holder):
            reached = threading.Event()
            paths = store.prep_paths(course)
            real_session = catalog_mod.db_session
            results, errors = {}, {}

            @contextlib.contextmanager
            def fake_session(_dir):
                conn = sqlite3.connect(str(db_path(course)), timeout=10.0)
                conn.row_factory = sqlite3.Row
                conn.execute("PRAGMA foreign_keys = ON")
                probe = _TxProbeConn(conn, reached)
                try:
                    yield probe, paths
                finally:
                    with contextlib.suppress(sqlite3.Error):
                        if conn.in_transaction:
                            conn.rollback()
                    conn.close()

            def worker():
                try:
                    with contextlib.redirect_stdout(io.StringIO()):
                        worker_call()
                    results["result"] = "ok"
                except BaseException as exc:
                    results["result"] = "error"
                    errors["exc"] = exc

            holder = sqlite3.connect(str(db_path(course)), timeout=10.0, isolation_level=None)
            holder.row_factory = sqlite3.Row
            try:
                holder.execute("BEGIN IMMEDIATE")
                catalog_mod.db_session = fake_session
                t = threading.Thread(target=worker, name=f"r26-{label}")
                t.start()
                try:
                    self.assertTrue(
                        reached.wait(5.0),
                        f"{label}: worker never issued BEGIN IMMEDIATE (write_tx bypassed)")
                    time.sleep(0.25)
                    self.assertTrue(
                        t.is_alive(),
                        f"{label}: worker finished while another connection held the write lock")
                    mutate_holder(holder)
                    holder.execute("COMMIT")
                finally:
                    with contextlib.suppress(sqlite3.Error):
                        if holder.in_transaction:
                            holder.execute("ROLLBACK")
                t.join(timeout=30)
                self.assertFalse(t.is_alive(), f"{label}: worker thread still alive (lock deadlock?)")
            finally:
                catalog_mod.db_session = real_session
                holder.close()
            return results, errors

        # (a) point update (deactivate) vs concurrent round publish: update must see the committed
        # 待批改 ref after acquiring the write lock and refuse, never bypassing the pending-ref lock.
        c1 = self.new_course("r26_publish", course_name="R26 并发发布课程", exam_date="2026-12-20")
        [p1] = self.add_points([point_spec("R26 待批引用点", chapter="第1章 并发")], course=c1)
        r_draft = norm_id(self.draft(
            single_point_paper("R26 并发发布轮", p1, prompt="R26_PUB"), course=c1)["round_id"])
        update_payload = self.tmp / "r26_point_update.json"
        update_payload.write_text(json.dumps([{"id": p1, "status": "已停用"}], ensure_ascii=False),
                                  encoding="utf-8")
        holder_seen = {}

        def publish_in_holder(holder):
            cur = holder.execute(
                "UPDATE rounds SET state = '待批改', publish_seq = 1, published_at = ? "
                "WHERE id = ? AND state = '草稿'", ("2026-12-20T00:00:00Z", r_draft))
            holder_seen["rowcount"] = cur.rowcount

        results1, errors1 = run_blocked(
            lambda: catalog_mod.cmd_point_update(types.SimpleNamespace(
                dir=str(c1), file=str(update_payload), stdin=False)),
            c1, "point-update-vs-publish", publish_in_holder)
        self.assertEqual(holder_seen.get("rowcount"), 1, "holder must stage exactly one publish")
        self.assertEqual(results1.get("result"), "error",
                         "point update must not bypass the pending-round reference lock")
        self.assertIsInstance(errors1.get("exc"), ValueError)
        self.assertIn("待批改轮次", str(errors1["exc"]))
        self.assertIn("禁止停用", str(errors1["exc"]))
        p1_row = self.point(p1, course=c1)
        self.assertEqual(p1_row["status"], "有效",
                         "point referenced by the newly pending round must remain active")
        self.assertEqual(p1_row["scope"], "考内")
        r_row = self.db_round(r_draft, course=c1)
        self.assertEqual(r_row["state"], "待批改")
        self.assertEqual(r_row["publish_seq"], 1)

        # (b) course set (roadmap) vs concurrent point update moving p out of 考内: course set must
        # re-validate inside the write lock and refuse instead of writing the stale roadmap back.
        c2 = self.new_course("r26_course_set", course_name="R26 并发课程设置", exam_date="2026-12-20")
        [p2] = self.add_points([point_spec("R26 移出考内点", chapter="第1章 并发")], course=c2)
        roadmap_payload = {"roadmap": [
            {"chapter": "第1章 并发", "title": "并发路标轮", "point_ids": [p2], "focus": "并发"},
        ]}
        self.course_set(roadmap_payload, course=c2)
        set_payload = self.tmp / "r26_course_set.json"
        set_payload.write_text(json.dumps(roadmap_payload, ensure_ascii=False), encoding="utf-8")

        def move_out_in_holder(holder):
            holder.execute("UPDATE points SET scope = '了解' WHERE id = ?", (p2,))
            holder.execute("UPDATE course SET roadmap_json = '[]' WHERE id = 1")

        results2, errors2 = run_blocked(
            lambda: catalog_mod.cmd_course_set(types.SimpleNamespace(
                dir=str(c2), file=str(set_payload), stdin=False)),
            c2, "course-set-vs-point-update", move_out_in_holder)
        self.assertEqual(results2.get("result"), "error",
                         "course set must re-validate roadmap against the latest committed points")
        self.assertIsInstance(errors2.get("exc"), ValueError)
        self.assertIn(f"p{p2}", str(errors2["exc"]))
        self.assertIn("考内", str(errors2["exc"]))
        self.assertEqual(self.course_show(course=c2)["course"]["roadmap"], [],
                         "stale course set must not write a non-考内 point back into roadmap")
        p2_row = self.point(p2, course=c2)
        self.assertEqual(p2_row["scope"], "了解")
        self.assertEqual(p2_row["status"], "有效")

    # ------------------------------------------------------------------
    # R30
    # ------------------------------------------------------------------
    def test_R30_python311_syntax_compat_and_fstring_guards(self):
        """R30: every engine .py parses under Python 3.11 grammar; f-string replacement fields contain no backslash; zero raw U+2028/U+2029."""
        scripts_dir = PREP_SCRIPT.parent
        files = sorted(scripts_dir.rglob("*.py"))
        self.assertTrue(files, "engine scripts directory must contain .py files")
        self.assertIn(PREP_SCRIPT.resolve(), {p.resolve() for p in files})
        self.assertTrue(any("_prep" in p.parts for p in files),
                        "guard must cover the _prep package modules too")
        checked_trees = 0
        formatted_values = 0
        for path in files:
            rel = path.relative_to(PREP_SCRIPT.parent.parent.parent.parent).as_posix()
            with self.subTest(file=rel):
                try:
                    src = path.read_bytes().decode("utf-8")
                except UnicodeDecodeError as exc:
                    self.fail(f"{rel}: engine source must be UTF-8: {exc}")
                self.assertNotIn(chr(0x2028), src, f"{rel}: raw U+2028 line separator found")
                self.assertNotIn(chr(0x2029), src, f"{rel}: raw U+2029 paragraph separator found")
                try:
                    tree = ast.parse(src, filename=rel, feature_version=(3, 11))
                except SyntaxError as exc:
                    self.fail(f"{rel}: not valid Python 3.11 grammar (Python 3.12+ only syntax?): {exc}")
                checked_trees += 1
                for node in ast.walk(tree):
                    if isinstance(node, ast.FormattedValue):
                        formatted_values += 1
                        segment = ast.get_source_segment(src, node.value)
                        self.assertIsNotNone(
                            segment, f"{rel}:{node.lineno}: cannot locate f-string replacement field source")
                        self.assertNotIn(
                            "\\", segment,
                            f"{rel}:{node.lineno}: f-string replacement field contains a backslash "
                            f"(PEP 701, Python 3.12+ only): {segment!r}")
        self.assertGreater(checked_trees, 0)
        self.assertGreater(formatted_values, 0,
                           "engine must contain f-strings so the FormattedValue guard is not vacuous")

    # ------------------------------------------------------------------
    # R31
    # ------------------------------------------------------------------
    def test_R31_guide_full_serial_walkthrough_and_point_split(self):
        """R31: guide --json usage_note order drives a real full CLI walkthrough; regraded view has erratum + 主测/辅测 roles; trailing point split 2 works."""
        c = self.tmp / "r31_guide"
        c.mkdir()
        guide = self.ok_json("guide", "--json", course=c)
        self.assertIsInstance(guide, dict)
        self.assertIn("usage_note", guide)
        usage_note = guide["usage_note"]
        self.assertIsInstance(usage_note, str)
        self.assertTrue(usage_note.strip())
        order_tokens = ["point_import", "course_set", "clue_add", "clue_resolve", "point_update",
                        "round_draft", "round_update", "round publish", "round_grade",
                        "round_grade_regrade", "point_split"]
        positions = [usage_note.find(tok) for tok in order_tokens]
        self.assertTrue(all(pos >= 0 for pos in positions),
                        f"usage_note must document serial flow tokens {order_tokens}: {usage_note!r}")
        self.assertEqual(positions, sorted(positions),
                         f"usage_note must state the flow in serial order: {usage_note!r}")
        examples = guide["examples"]
        for key in order_tokens:
            if key == "round publish":
                continue
            self.assertIn(key, examples, f"guide --json missing example {key!r}")

        # round_draft: 3 independent parts, matching the 3-part preference in course_set,
        # public titles must not leak q1.2's "匀变速" judgement, and required fields must list prompt.
        draft_example = examples["round_draft"]
        self.assertNotIn("匀变速", draft_example["title"])
        self.assertNotIn("匀变速", examples["round_update"]["title"])
        self.assertNotIn("匀变速", examples["course_set"]["roadmap"][0]["title"])
        draft_required = " ".join(guide["fields"]["round draft"][1])
        self.assertIn("questions[].parts[].prompt", draft_required)
        draft_parts = [p for q in draft_example["questions"] for p in q["parts"]]
        self.assertEqual(len(draft_parts), 3, f"round_draft must contain 3 independent parts: {draft_parts!r}")
        self.assertEqual(len({p["key"] for p in draft_parts}), 3, "round_draft part keys must be distinct")
        prefs = [str(x) for x in examples["course_set"]["preferences"]]
        pref_counts = [int(m.group(1)) for pref in prefs
                       for m in [re.search(r"(\d+)\s*个?小问", pref)] if m]
        self.assertIn(len(draft_parts), pref_counts,
                      f"round_draft part count must match preferences {prefs!r}")

        # Verify minimal partial updates (course set without name, round update with questions only)
        # and missing prompt rejection on round draft.
        c_min = self.new_course("r31_min", course_name="保留课程名")
        [mpid] = self.add_points([point_spec("最小更新点")], course=c_min)
        cs_min = self.ok_json("course", "set", obj={"exam_notes": "无名称更新"}, course=c_min)
        self.assertEqual(cs_min["course"]["name"], "保留课程名")
        self.assertEqual(cs_min["course"]["exam_notes"], "无名称更新")
        bad_draft = simple_paper("缺正文草稿", [
            {"key": "q1.1", "points": [pt_ref(mpid, main=True)], "answer": "A", "rubric": "R"},
        ])
        bad_r = self.expect_fail("round", "draft", obj=bad_draft, course=c_min)
        self.assertIn("prompt", bad_r.stderr)
        good_draft = simple_paper("原草稿标题", [
            part("q1.1", [pt_ref(mpid, main=True)], prompt="旧设问", answer="A", rubric="R"),
        ])
        mrid = norm_id(self.draft(good_draft, course=c_min)["round_id"])
        upd_q = self.ok_json("round", "update", str(mrid),
                             obj={"questions": simple_paper("忽略", [
                                 part("q1.1", [pt_ref(mpid, main=True)], prompt="新设问", answer="A2", rubric="R2"),
                             ])["questions"]}, course=c_min)
        self.assertEqual(upd_q.get("state"), "草稿")
        self.assertEqual(self.db_round(mrid, course=c_min)["title"], "原草稿标题")

        # 1) init (name / exam_date taken from the guide course_set example).
        course_set_example = examples["course_set"]
        self.ok("init", "--name", course_set_example["name"],
                "--exam-date", course_set_example["exam_date"], course=c)
        # 2) point import
        imported = norm_ids(self.ok_json("point", "import", obj=examples["point_import"], course=c)["imported"])
        self.assertEqual(imported, [1, 2])
        draft_pids = {norm_id(pt["point_id"]) for p in draft_parts for pt in p.get("points", [])}
        self.assertTrue(draft_pids <= set(imported),
                        f"draft references points {draft_pids} outside imported {imported}")
        # 3) course set
        cs = self.ok_json("course", "set", obj=course_set_example, course=c)
        self.assertEqual(cs["course"]["preferences"], course_set_example["preferences"])
        self.assertEqual(cs["course"]["name"], course_set_example["name"])
        # 4) clue add → clue resolve
        added = self.ok_json("clue", "add", obj=examples["clue_add"], course=c)["added"]
        self.assertEqual(norm_ids(added), [1])
        resolved = self.ok_json("clue", "resolve", obj=examples["clue_resolve"], course=c)["resolved"]
        self.assertEqual(norm_ids(resolved), [1])
        self.assertEqual(self.clue_list(course=c)["clues"], [])
        # 5) point update
        upd = self.ok_json("point", "update", obj=examples["point_update"], course=c)
        self.assertEqual(upd.get("updated"), 1)
        self.assertEqual(self.point(2, course=c)["weight"], 3)
        # 6) round draft
        d = self.draft(examples["round_draft"], use_file=False, course=c)
        rid = norm_id(d["round_id"])
        self.assertEqual(rid, 1)
        self.assertEqual(d["parts"], [p["key"] for p in draft_parts])
        # 7) round update
        updated = self.ok_json("round", "update", str(rid), obj=examples["round_update"], course=c)
        self.assertEqual(updated.get("state"), "草稿")
        self.assertEqual(self.db_round(rid, course=c)["title"], examples["round_update"]["title"])
        # 8) round publish 1
        pub = self.publish(rid, course=c)
        self.assertEqual(pub.get("publish_seq"), 1)
        self.assertEqual(pub.get("root_page"), "练习.html")
        # 9) round grade 1 (first)
        g1 = self.ok_json("round", "grade", str(rid), obj=examples["round_grade"], course=c)
        self.assertEqual(g1.get("state"), "已批改")
        self.assertEqual(g1.get("graded_parts"), 3)
        first_rows = db_rows_by_key(self.db_grades(rid, course=c))
        self.assertEqual(first_rows[("q1.3", 2)]["result"], "粗心")
        view_path = self.view_page(rid, c)
        self.assertTrue(view_path.is_file())
        self.assertNotIn("勘误：", view_path.read_text(encoding="utf-8"))
        # 10) round grade 1 (regrade q1.3)
        g2 = self.ok_json("round", "grade", str(rid), obj=examples["round_grade_regrade"], course=c)
        self.assertEqual(g2.get("state"), "已批改")
        self.assertEqual(g2.get("graded_parts"), 1)
        regrade_rows = db_rows_by_key(self.db_grades(rid, course=c))
        self.assertEqual(regrade_rows[("q1.3", 2)]["result"], "全对")
        self.assertEqual(parse_json_col(regrade_rows[("q1.3", 2)]["causes_json"]), [])
        view_raw = view_path.read_text(encoding="utf-8")
        self.assertIn("勘误：", view_raw)
        self.assertIn("复核补充评分说明后确认", view_raw)
        self.assertIn('<span class="v-role">主测</span>', view_raw)
        self.assertIn('<span class="v-role is-aux">辅测</span>', view_raw)
        view_dom = parse_html(view_raw)
        s12_roles = find_part_section(view_dom, "q1.2").find_all(cls="v-role")
        self.assertEqual([r.text().strip() for r in s12_roles], ["主测", "辅测"])
        self.assertEqual([r.has_class("is-aux") for r in s12_roles], [False, True])
        s13_roles = find_part_section(view_dom, "q1.3").find_all(cls="v-role")
        self.assertEqual([r.text().strip() for r in s13_roles], ["辅测"])
        self.assertTrue(s13_roles[0].has_class("is-aux"))
        # 11) point split 2
        split = self.ok_json("point", "split", "2", obj=examples["point_split"], course=c)
        self.assertEqual(norm_id(split["parent_id"]), 2)
        children = norm_ids(split["children"])
        self.assertEqual(children, [3, 4])
        pts = self.points(course=c)
        self.assertEqual(pts[2]["status"], "已拆分")
        for child in children:
            self.assertEqual(pts[child]["status"], "有效")
            self.assertEqual(pts[child]["chapter"], "第1章 力学基础")
            self.assertEqual(pts[child]["weight"], 3, "split children inherit updated parent weight")
        self.assertEqual(self.course_show(course=c)["course"]["roadmap"][0]["point_ids"], [1, 3, 4],
                         "point split must expand the roadmap entry in place")
        outline = (c / "备考纲要.md").read_text(encoding="utf-8")
        self.assertNotIn("1.2", outline, "split parent must no longer be targetable in 备考纲要.md")
        for child_name in (examples["point_split"][0]["name"], examples["point_split"][1]["name"]):
            self.assertIn(child_name, outline)

    # ------------------------------------------------------------------
    # R32
    # ------------------------------------------------------------------
    def test_R32_blank_multipoint_part_strict_validation(self):
        """R32: blank multi-point parts (aux 有错+[] / main 全对+[] or 粗心) are rejected with no pass record; legal blank, pure-image and text mixes pass."""
        def fresh(tag):
            course = self.tmp / f"r32_{tag}"
            course.mkdir()
            self.init_course(course=course)
            p_aux, p_main = self.add_points([
                point_spec("R32 辅测点", chapter="第1章", weight=2),
                point_spec("R32 主测点", chapter="第1章", weight=2),
            ], course=course)
            rid, _, _ = self.draft_and_publish(simple_paper("R32 白卷轮", [
                part("q1.1", [pt_ref(p_aux, main=False), pt_ref(p_main, main=True)],
                     prompt="R32 多考点白卷小问", answer="R32 标答", rubric="R32 采分"),
            ]), course=course)
            return course, p_aux, p_main, rid

        def assert_rejected(course, p_main, rid, parts, label):
            root_before = self.root_page(course).read_bytes()
            r = self.grade_fail(rid, parts, course=course)
            self.assertIn("缺少作答", r.stderr, fmt_cli(r))
            self.assertIn("q1.1", r.stderr, fmt_cli(r))
            self.assertEqual(self.db_grades(rid, course=course), [],
                             f"{label}: rejected grade must not persist any row")
            self.assertEqual(self.db_round(rid, course=course)["state"], "待批改",
                             f"{label}: rejected grade must leave the round 待批改")
            p_main_row = self.point(p_main, course=course)
            self.assertEqual(p_main_row["state"], "未测", f"{label}: main point must not pass")
            self.assertEqual(p_main_row["win_count"], 0, f"{label}: main point must have no pass record")
            self.assertFalse(self.view_page(rid, course).exists(),
                             f"{label}: rejected grade must not write views/r{rid}.html")
            self.assertEqual(self.root_page(course).read_bytes(), root_before,
                             f"{label}: rejected grade must not rewrite 练习.html")

        # (a) empty answer_text + p1 aux 有错(causes=[]) with p2 main 全对 -> rejected, p2 never passes.
        c1, aux1, main1, rid1 = fresh("a")
        assert_rejected(c1, main1, rid1, [gpart(
            "q1.1", [res(aux1, "有错"), res(main1, "全对")],
            answer_text="", answer_refs=[], analysis_md="R32 白卷解析")], "blank+全对")

        # (a2) whitespace-only answer_text behaves the same as empty.
        c2, aux2, main2, rid2 = fresh("a_ws")
        assert_rejected(c2, main2, rid2, [gpart(
            "q1.1", [res(aux2, "有错"), res(main2, "全对")],
            answer_text=" \n\t ", answer_refs=[], analysis_md="R32 空白解析")], "whitespace+全对")

        # (b) empty answer + aux 粗心["计算"] with main 未做 -> rejected.
        c3, aux3, main3, rid3 = fresh("b")
        assert_rejected(c3, main3, rid3, [gpart(
            "q1.1", [res(aux3, "粗心", ["计算"]), res(main3, "未做")],
            answer_text="", answer_refs=[], analysis_md="R32 粗心解析")], "blank+粗心")

        # (c) all-blank legal verdicts: aux 有错(causes=[]) + main 废题 -> allowed.
        c4, aux4, main4, rid4 = fresh("c")
        g4 = self.grade(rid4, [gpart(
            "q1.1", [res(aux4, "有错"), res(main4, "废题")],
            answer_text="", answer_refs=[], analysis_md="R32 全白卷解析")], course=c4)
        self.assertEqual(g4.get("state"), "已批改")
        rows4 = db_rows_by_key(self.db_grades(rid4, course=c4))
        self.assertEqual(rows4[("q1.1", aux4)]["result"], "有错")
        self.assertEqual(parse_json_col(rows4[("q1.1", aux4)]["causes_json"]), [])
        self.assertEqual(rows4[("q1.1", main4)]["result"], "废题")

        # (d) pure-image answer (answer_text="" + valid answer_refs) with 全对 -> allowed.
        c5, aux5, main5, rid5 = fresh("d")
        img5 = write_bytes(self.tmp / "r32_src" / "pure_answer.png", unique_png_bytes(3202))
        g5 = self.grade(rid5, [gpart(
            "q1.1", [res(aux5, "全对"), res(main5, "全对")],
            answer_text="", answer_refs=[img5.as_posix()], analysis_md="R32 纯图解析")], course=c5)
        self.assertEqual(g5.get("state"), "已批改")
        rows5 = db_rows_by_key(self.db_grades(rid5, course=c5))
        refs5 = parse_json_col(rows5[("q1.1", main5)]["answer_refs_json"])
        self.assertEqual(len(refs5), 1)
        self.assertTrue(refs5[0].endswith(".png"))
        self.assertEqual(self.point(main5, course=c5)["state"], "已过")

        # (e) realistic non-empty text answer where main part is solved and aux rationale was left unsolved.
        c6, aux6, main6, rid6 = fresh("e")
        g6 = self.grade(rid6, [gpart(
            "q1.1", [res(aux6, "有错"), res(main6, "全对")],
            answer_text="主问按定义列式并得出正确值，附带理由尝试后仍未写出。",
            answer_refs=[],
            analysis_md="主问列式与结果可核对，附带目标尝试后未写出理由，无法细分错因。")], course=c6)
        self.assertEqual(g6.get("state"), "已批改")
        rows6 = db_rows_by_key(self.db_grades(rid6, course=c6))
        self.assertEqual(rows6[("q1.1", aux6)]["result"], "有错")
        self.assertEqual(rows6[("q1.1", main6)]["result"], "全对")
        self.assertEqual(self.point(main6, course=c6)["state"], "已过")

    # ------------------------------------------------------------------
    # R33
    # ------------------------------------------------------------------
    def test_R33_init_render_failure_recovery_hint(self):
        """R33: init_course render failure raises PageError with recovery hints while prep.db stays committed; round show --html recovers once template is restored."""
        store, _rounds_mod = load_engine()
        import importlib
        render_mod = importlib.import_module("_prep.render")
        catalog_mod = importlib.import_module("_prep.catalog")
        for label, attr in (("template", "TEMPLATE_PATH"), ("katex", "KATEX_PATH")):
            with self.subTest(missing=label):
                course = self.tmp / f"r33_{label}"
                course.mkdir()
                missing = self.tmp / f"r33_missing_{label}"
                args = types.SimpleNamespace(dir=str(course), name=f"R33 课程{label}",
                                             exam_date="2026-12-30")
                with mock.patch.object(render_mod, attr, missing):
                    buf = io.StringIO()
                    with contextlib.redirect_stdout(buf):
                        with self.assertRaises(store.PageError) as cm:
                            catalog_mod.init_course(args)
                self.assertEqual(buf.getvalue(), "", "failed init must not print success JSON")
                self.assertIsInstance(cm.exception, ValueError)
                msg = str(cm.exception)
                for needle in ("课程库已创建", "prep round show --html", "不要重复运行 init"):
                    self.assertIn(needle, msg,
                                  f"init PageError missing recovery hint {needle!r}: {msg!r}")
                self.assertTrue(db_path(course).is_file(),
                                "prep.db must already be committed when render fails after commit")
                self.assertFalse(self.root_page(course).exists(),
                                 "failed render must not leave a stale 练习.html")
                st = self.run_cli("status", "--json", course=course)
                self.assertEqual(st.returncode, 0, fmt_cli(st))
                st_data = st.json()
                self.assertIs(st_data.get("initialized"), True)
                self.assertEqual(st_data["course"]["name"], f"R33 课程{label}")
                self.assertEqual(st_data["course"]["exam_date"], "2026-12-30")
                self.assertEqual(self.ok_json("point", "list", "--json", course=course)["points"], [])
                # Template restored: documented recovery command rebuilds 练习.html.
                rec = self.ok_json("round", "show", "--html", course=course)
                self.assertEqual(rec.get("root_page"), "练习.html")
                self.assertTrue(self.root_page(course).is_file(),
                                "prep round show --html must rebuild 练习.html after init failure")
                self.assertIn("还没有可查看的练习", self.root_page(course).read_text(encoding="utf-8"))

    # ------------------------------------------------------------------
    # R34
    # ------------------------------------------------------------------
    def test_R34_round_grade_outline_sync_without_roadmap_and_prep_sync_root(self):
        """R34: grade rebuilds deleted 备考纲要.md with exam_notes only; regrade while r2 is 待批改 reports root_updated=false; prep sync refreshes 练习.html overview."""
        c = self.new_course("r34", course_name="R34 无路标课程", exam_date="2026-12-20")
        [pid] = self.add_points([point_spec("R34 考点", weight=2)], course=c)
        self.course_set({"exam_notes": "R34_NOTES 闭卷笔试，仅写考情不写轮次纲要"}, course=c)
        outline = c / "备考纲要.md"
        self.assertTrue(outline.is_file(), "course set exam_notes must create 备考纲要.md")
        initial_outline = outline.read_text(encoding="utf-8")
        self.assertIn("R34_NOTES", initial_outline)
        self.assertNotIn("轮次预安排", initial_outline)
        outline.unlink()
        self.assertFalse(outline.exists())

        payload1 = simple_paper("R34 第1轮", [
            part("q1.1", [pt_ref(pid, main=True)], prompt="R34 第一轮设问",
                 answer="R34 标答", rubric="R34 采分"),
        ])
        rid1, _, _ = self.draft_and_publish(payload1, course=c)
        self.assertEqual(norm_id(rid1), 1)
        self.grade(rid1, [gpart("q1.1", [res(pid, "有错", ["原理"])],
                                answer_text="R34 初作答", analysis_md="R34 初解析")], course=c)
        self.assertTrue(outline.is_file(), "round grade must rebuild 备考纲要.md even without roadmap")
        outline_text = outline.read_text(encoding="utf-8")
        self.assertIn("# R34 无路标课程 · 备考纲要", outline_text)
        self.assertIn("## 考情与口径", outline_text)
        self.assertIn("R34_NOTES 闭卷笔试，仅写考情不写轮次纲要", outline_text)
        self.assertNotIn("轮次预安排", outline_text)
        self.assertEqual(outline_text, self.export_text("outline", course=c),
                         "grade-rebuilt 备考纲要.md must match the export/sync rendering from DB")
        outline_hash = sha256_file(outline)

        root = self.root_page(c)
        stale_text = root.read_text(encoding="utf-8")
        stale_dom = parse_html(stale_text)
        self.assertEqual(find_by_id(stale_dom, "overview-btn").find(cls="ov-ratio").text().strip(), "0/1")
        self.assertEqual(find_by_id(stale_dom, "overview-panel").find(cls="ov-pct").text().strip(), "0%")

        payload2 = simple_paper("R34 第2轮", [
            part("q1.1", [pt_ref(pid, main=True)], prompt="R34 第二轮设问",
                 answer="R34_2_ANS_SENTINEL", rubric="R34_2_RUB_SENTINEL"),
        ], stem="R34_2_STEM_SENTINEL")
        rid2, _, _ = self.draft_and_publish(payload2, course=c)
        self.assertEqual(norm_id(rid2), 2)
        root_before_regrade = root.read_text(encoding="utf-8")
        self.assertIn("R34_2_STEM_SENTINEL", root_before_regrade)
        self.assertNotIn("R34_2_ANS_SENTINEL", root_before_regrade)

        reg = self.grade(rid1, [gpart("q1.1", [res(pid, "全对")],
                                      answer_text="R34 初作答", analysis_md="R34 改判解析")], course=c)
        self.assertIs(reg.get("root_updated"), False,
                      "regrading r1 while r2 is 待批改 must report root_updated=false")
        self.assertEqual(root.read_text(encoding="utf-8"), root_before_regrade,
                         "练习.html must stay untouched while r2 is 待批改")
        view1_text = self.view_page(rid1, c).read_text(encoding="utf-8")
        self.assertIn("R34 改判解析", view1_text)
        view1_dom = parse_html(view1_text)
        self.assertEqual(find_by_id(view1_dom, "overview-btn").find(cls="ov-ratio").text().strip(), "1/1",
                         "views/r1.html overview must reflect the regraded pass immediately")
        # root still shows the stale 0/1 overview snapshot from before the regrade
        self.assertEqual(find_by_id(parse_html(root_before_regrade), "overview-btn")
                         .find(cls="ov-ratio").text().strip(), "0/1")

        synced = self.ok_json("sync", course=c)
        self.assertEqual(synced.get("root_page"), "练习.html")
        self.assertTrue(synced.get("outline_md"))
        self.assertEqual(sha256_file(outline), outline_hash,
                         "prep sync must keep 备考纲要.md byte-identical")
        new_root_text = root.read_text(encoding="utf-8")
        self.assertNotEqual(new_root_text, root_before_regrade,
                            "prep sync must refresh 练习.html while r2 remains 待批改")
        new_dom = parse_html(new_root_text)
        self.assertEqual(find_by_id(new_dom, "overview-btn").find(cls="ov-ratio").text().strip(), "1/1",
                         "prep sync must refresh root overview progress to 1/1")
        self.assertEqual(find_by_id(new_dom, "overview-panel").find(cls="ov-pct").text().strip(), "100%")
        self.assertIn("已过 1 / 考内 1", find_by_id(new_dom, "overview-panel").visible_text())
        self.assertIn("R34_2_STEM_SENTINEL", new_root_text)
        self.assertNotIn("R34_2_ANS_SENTINEL", new_root_text)

        # Also verify non-current round regrade when views/r1.html write fails carries BOTH show --html AND prep sync.
        v1 = self.view_page(rid1, c)
        v1.unlink()
        v1.mkdir()
        try:
            err_res = self.expect_fail(
                "round", "grade", str(rid1),
                obj={"parts": [gpart("q1.1", [res(pid, "有错", ["原理"])],
                                     answer_text="R34 二次改判作答", analysis_md="R34 二次改判解析")]},
                course=c)
            self.assertIn("prep round show 1 --html", err_res.stderr)
            self.assertIn("prep sync", err_res.stderr)
            self.assertIn("不要重复批改", err_res.stderr)
        finally:
            v1.rmdir()
        self.ok("round", "show", str(rid1), "--html", course=c)
        self.ok_json("sync", course=c)
        self.assertEqual(
            find_by_id(parse_html(root.read_text(encoding="utf-8")), "overview-btn")
            .find(cls="ov-ratio").text().strip(),
            "0/1",
        )

    # ------------------------------------------------------------------
    # R35
    # ------------------------------------------------------------------
    def test_R35_report_export_copy_and_empty_state_guards(self):
        """R35: feedback/mistakes text exports carry question-image hints, no 发布序 #, 第 N 问 titles without part.key leak; empty mistakes MD and empty 考点.md copy."""
        c = self.new_course("r35", course_name="R35 报表课程", exam_date="2026-12-20")
        [pid] = self.add_points([point_spec("R35 报表考点", weight=2)], course=c)
        qimg = write_bytes(self.tmp / "r35_src" / "question_figure.png", unique_png_bytes(3501))
        secret_key = "internal.part_SECRET_9f3a"
        payload = simple_paper("R35 报表轮", [
            part("q1.part_first", [pt_ref(pid, main=True)], prompt="R35 第一问设问",
                 answer="R35_ANS_1", rubric="R35_RUB_1"),
            part(secret_key, [pt_ref(pid, main=True)], prompt="R35 第二问设问",
                 answer="R35_ANS_2", rubric="R35_RUB_2"),
        ], images=[qimg.as_posix()])
        rid, _, _ = self.draft_and_publish(payload, course=c)
        self.grade(rid, [
            gpart("q1.part_first", [res(pid, "全对")], answer_text="R35 作答一", analysis_md="R35 解析一"),
            gpart(secret_key, [res(pid, "有错", ["方法"])], answer_text="R35 作答二", analysis_md="R35 解析二"),
        ], course=c)

        fb = self.export_text("feedback", "--round", str(rid), course=c)
        mk = self.export_text("mistakes", course=c)
        for label, text in (("feedback", fb), ("mistakes", mk)):
            self.assertIn("题图", text, f"{label} must mention the question image count")
            self.assertIn("文本导出不含图片", text, f"{label} must carry the text-only image hint")
            self.assertNotIn("data:image/", text, f"{label} must not inline images")
        self.assertNotIn("发布序 #", fb)
        self.assertNotIn("发布序", fb)
        self.assertNotIn("q1.part_first", mk, "mistakes export must not leak internal part.key")
        self.assertNotIn(secret_key, mk, "mistakes export must not leak internal part.key")
        title_lines = [ln for ln in mk.splitlines() if ln.startswith("## ")]
        self.assertTrue(title_lines, f"mistakes export has no part heading: {mk[:500]!r}")
        self.assertRegex(title_lines[0], r"^## 第 1 轮 · 第 1 题：.* · 第 2 问$")
        self.assertIn("· 第 2 问", title_lines[0])

        # empty mistakes text export (all-correct round: filter matches nothing).
        c_clean = self.new_course("r35_clean", course_name="R35 清洁课程", exam_date="2026-12-20")
        [pid_clean] = self.add_points([point_spec("R35 全对考点", weight=2)], course=c_clean)
        rid_clean, _, _ = self.draft_and_publish(simple_paper("R35 全对轮", [
            part("q1.1", [pt_ref(pid_clean, main=True)], prompt="R35 全对设问", answer="A", rubric="R"),
        ]), course=c_clean)
        self.grade(rid_clean, [gpart("q1.1", [res(pid_clean, "全对")],
                                     answer_text="全对作答", analysis_md="全对解析")], course=c_clean)
        mk_empty = self.export_text("mistakes", course=c_clean)
        self.assertIn("本次筛选没有找到错题", mk_empty)
        mk_empty_all = self.export_text("mistakes", "--all", course=c_clean)
        self.assertIn("本次筛选没有找到错题", mk_empty_all)

        # Regrading a mistaken part to 全对 must remove it from BOTH default and --all mistakes exports,
        # even when the underlying point is still not passed (weight=3 -> 初步过).
        c_rg = self.new_course("r35_regrade_mistake", course_name="R35 改判错题课程")
        [pid_w3] = self.add_points([point_spec("R35 权重3考点", weight=3)], course=c_rg)
        rid_rg, _, _ = self.draft_and_publish(simple_paper("R35 改判轮", [
            part("q1.1", [pt_ref(pid_w3, main=True)], prompt="R35 改判设问", answer="A", rubric="R"),
        ]), course=c_rg)
        self.grade(rid_rg, [gpart("q1.1", [res(pid_w3, "粗心", ["计算"])],
                                  answer_text="初答", analysis_md="初判粗心")], course=c_rg)
        self.assertNotIn("本次筛选没有找到错题", self.export_text("mistakes", course=c_rg))
        self.grade(rid_rg, [gpart("q1.1", [res(pid_w3, "全对")],
                                  answer_text="初答", analysis_md="改判全对")], course=c_rg)
        self.assertEqual(self.point(pid_w3, course=c_rg)["state"], "初步过")
        self.assertIn("本次筛选没有找到错题", self.export_text("mistakes", course=c_rg))
        self.assertIn("本次筛选没有找到错题", self.export_text("mistakes", "--all", course=c_rg))

        # empty point library 考点.md copy must not advertise CLI commands.
        c_pts = self.new_course("r35_points_empty", course_name="R35 空考点课程")
        [tmp_pid] = self.add_points([point_spec("R35 临时考点")], course=c_pts)
        points_md = c_pts / "考点.md"
        self.assertTrue(points_md.is_file())
        self.ok_json("point", "delete", str(tmp_pid), course=c_pts)
        empty_points_md = points_md.read_text(encoding="utf-8")
        self.assertIn("当前还没有考点", empty_points_md)
        self.assertNotIn("prep point import", empty_points_md)
        self.assertNotIn("prep ", empty_points_md)

