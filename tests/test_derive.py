import io
import json
import tempfile
import unittest
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path

from exam_prep.cli import main
from exam_prep.derive import derive_state


def record(round_id, result="独立全对", *, role="主", form="手写", typo=0):
    return {"round_id": round_id, "result": result, "role": role, "q_form": form, "is_typo": typo}


class DeriveTests(unittest.TestCase):
    def test_new_main_streak_after_error(self):
        logs = [record("R1"), record("R2", "错或部分错"), record("R3")]
        self.assertEqual(derive_state("核心重点", "手写输出", logs), ("能独立完成", "已达标"))

    def test_later_error_revokes_mastery(self):
        logs = [record("R1"), record("R2")]
        self.assertEqual(derive_state("一般必考", "手写输出", logs), ("通过变式", "已达标"))
        logs.append(record("R3", "错或部分错"))
        self.assertEqual(derive_state("一般必考", "手写输出", logs), ("有具体缺口", "待攻克"))

    def test_unreached_and_typos_are_skipped_but_blank_is_an_error(self):
        logs = [record("R1"), record("R2", "未触达"), record("R3", "错或部分错", typo=1)]
        self.assertEqual(derive_state("可能考", "手写输出", logs), ("能独立完成", "已达标"))
        logs.append(record("R4", "错或部分错"))
        self.assertEqual(derive_state("可能考", "手写输出", logs), ("有具体缺口", "待攻克"))

    def test_help_guess_and_recognition_cannot_close_written_gap(self):
        for log in (
            record("R2", "受提示完成"), record("R2", "猜对或有疑"), record("R2", form="辨认")
        ):
            with self.subTest(log=log):
                self.assertEqual(derive_state("核心重点", "手写输出", [log]), ("仅辨认或猜对", "待攻克"))
                self.assertEqual(
                    derive_state("核心重点", "手写输出", [record("R1", "错或部分错"), log]),
                    ("有具体缺口", "待攻克"),
                )
        logs = [record("R1"), record("R2", "受提示完成"), record("R3", "猜对或有疑"), record("R4")]
        self.assertEqual(derive_state("核心重点", "手写输出", logs), ("通过变式", "已达标"))

    def test_auxiliary_success_recovers_but_does_not_initially_promote(self):
        aux_successes = [record("R4", role="辅"), record("R4", role="辅")]
        self.assertEqual(derive_state("核心重点", "手写输出", aux_successes), ("未验证", "待攻克"))
        gap = [record("R1"), record("R2"), record("R3", "错或部分错", role="辅")]
        self.assertEqual(derive_state("核心重点", "手写输出", gap + aux_successes[:1]), ("有具体缺口", "待攻克"))
        self.assertEqual(derive_state("核心重点", "手写输出", gap + aux_successes), ("通过变式", "已达标"))
        self.assertEqual(derive_state("核心重点", "手写输出", gap + [record("R4")]), ("能独立完成", "已达标"))

    def test_main_success_after_auxiliary_recovery_keeps_variation_mastery(self):
        logs = [
            record("R1"),
            record("R2"),
            record("R3", "错或部分错", role="辅"),
            record("R4", role="辅"),
            record("R5", role="辅"),
            record("R6"),
        ]
        self.assertEqual(derive_state("核心重点", "辨认", logs[:-1]), ("通过变式", "已达标"))
        self.assertEqual(derive_state("核心重点", "辨认", logs), ("通过变式", "已达标"))

    def test_auxiliary_recovery_requires_consecutive_qualifying_results(self):
        gap = [record("R1"), record("R2", "错或部分错", role="辅")]
        success = record("R3", role="辅")
        for interruption in (
            record("R4", "受提示完成", role="辅"),
            record("R4", "猜对或有疑"),
            record("R4", role="辅", form="辨认"),
            record("R4", form="辨认"),
        ):
            with self.subTest(interruption=interruption):
                logs = gap + [success, interruption, success]
                self.assertEqual(derive_state("核心重点", "手写输出", logs), ("有具体缺口", "待攻克"))
                self.assertEqual(derive_state("核心重点", "手写输出", logs + [success]), ("能独立完成", "已达标"))
        logs = gap + [success, record("R4", "未触达"), record("R4", "错或部分错", typo=1), success]
        self.assertEqual(derive_state("核心重点", "手写输出", logs), ("能独立完成", "已达标"))
        for role in ("主", "辅"):
            logs = gap + [success, record("R4", "错或部分错", role=role), success, success]
            self.assertEqual(derive_state("核心重点", "手写输出", logs), ("有具体缺口", "待攻克"))

    def test_recognition_needs_two_distinct_rounds(self):
        logs = [record("R1", form="辨认"), record("R1", form="辨认")]
        self.assertEqual(derive_state("核心重点", "辨认", logs), ("能独立完成", "待攻克"))
        logs.append(record("R2", form="手写"))
        self.assertEqual(derive_state("核心重点", "辨认", logs), ("通过变式", "已达标"))

    def test_excluded_priorities_stay_outside_learner_counts(self):
        for priority in ("了解", "明确不考"):
            self.assertEqual(derive_state(priority, "辨认", [record("R1")]), ("不纳入主练", "不纳入主练"))


class CliTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.folder = Path(temp.name)
        self.db_path = self.folder / "prep.db"
        self.run_prep("init")

    def run_prep(self, *args, code=0):
        stdout = io.StringIO()
        stderr = io.StringIO()
        with redirect_stdout(stdout), redirect_stderr(stderr):
            try:
                actual_code = main(["--db", str(self.db_path), *args])
            except SystemExit as exc:
                actual_code = exc.code
        self.assertEqual(actual_code, code, stderr.getvalue())
        return stdout.getvalue() if code == 0 else stderr.getvalue()

    def add_topic(self, topic_id):
        self.run_prep(
            "topic", "upsert", "--topic-id", topic_id, "--chapter", "ch6", "--title", "关系代数",
            "--exam-priority", "核心重点", "--target-level", "手写输出",
        )

    def add_log(self, question, result="独立全对", *, role="主", topic="6.1", round_id="R1", note="题设条件"):
        return self.run_prep(
            "log", "add", "--round", round_id, "--question", question, "--topic", topic,
            "--role", role, "--form", "手写", "--result", result, "--note", note,
        )

    def test_init_creates_missing_database_parent_directories(self):
        self.db_path = self.folder / "course" / "_agent" / "prep" / "prep.db"
        self.assertIn("请先运行", self.run_prep("overview", code=1))
        self.assertFalse((self.folder / "course").exists())
        self.run_prep("init")
        self.assertTrue(self.db_path.is_file())
        self.assertIn("高标准全覆盖", self.run_prep("overview"))

    def test_diagnostic_clues_resolve_for_main_or_wrong_evidence(self):
        for topic, clue in (("6.1", "clue-main"), ("6.2", "clue-wrong")):
            self.add_topic(topic)
            self.run_prep(
                "clue", "add", "--clue-id", clue, "--source", "一手薄弱清单", "--topic", topic,
                "--chapter", "ch6", "--detail", "容易用错定义",
            )
        self.add_log("Q1", role="辅")
        self.assertIn("clue-main", self.run_prep("overview"))
        self.add_log("Q1", "未触达")
        self.assertIn("clue-main", self.run_prep("overview"))
        self.add_log("Q2", "猜对或有疑")
        self.assertNotIn("clue-main", self.run_prep("overview"))
        self.assertIn("clue-wrong", self.run_prep("overview"))
        self.add_log("Q2", "错或部分错", role="辅", topic="6.2")
        self.assertNotIn("clue-wrong", self.run_prep("overview"))

    def test_new_clues_ignore_prior_unreached_and_typo_evidence(self):
        self.add_topic("6.1")
        self.add_topic("6.2")
        self.add_log("Q1", "未触达")
        self.add_log("Q2", "错或部分错", topic="6.2")
        self.run_prep("log", "mark-typo", "--log-id", "2", "--reason", "确认笔误")

        for topic, clue in (("6.1", "clue-unreached"), ("6.2", "clue-typo")):
            with self.subTest(clue=clue):
                self.run_prep(
                    "clue", "add", "--clue-id", clue, "--source", "一手薄弱清单", "--topic", topic,
                    "--chapter", "ch6", "--detail", "容易用错定义",
                )
                self.assertIn(clue, self.run_prep("overview"))

    def test_round_close_requires_evidence_for_answered_and_blank_questions(self):
        self.add_topic("6.1")
        questions = (("Q1", "已作答"), ("Q2", "交白卷"), ("Q3", "未触达"), ("Q4", "已改阅读"))
        self.run_prep("round", "open", "--round", "R1", *(arg for q, _ in questions for arg in ("--question", q)))
        for question, state in questions:
            self.run_prep("round", "set-q", "--round", "R1", "--question", question, "--state", state)

        error = self.run_prep("round", "close", "--round", "R1", code=1)
        self.assertIn("Q1、Q2", error)
        self.assertNotIn("Q3", error)
        self.assertNotIn("Q4", error)
        self.add_log("Q1")
        self.add_log("Q2", "错或部分错", round_id="R2")
        error = self.run_prep("round", "close", "--round", "R1", code=1)
        self.assertNotIn("Q1", error)
        self.assertIn("Q2", error)
        self.add_log("Q2", "错或部分错")
        self.assertIn("已结案", self.run_prep("round", "close", "--round", "R1"))

    def test_overview_inspect_and_risk_warning(self):
        source_file = self.folder / "topics.json"
        source_file.write_text(json.dumps([
            {
                "topic_id": "6.1", "chapter": "ch6", "title": "关系代数", "slide_ref": "ch6-1: 4-6",
                "exam_priority": "核心重点", "target_level": "手写输出", "scope_unverified": 1,
                "acceptance_note": "手写表达式", "evidence_sources": ["[师] 期末答疑"],
                "course_conventions": "按课堂符号写", "conflict_note": "以老师最后口径为准", "refs": "作业第3题",
            },
            {
                "topic_id": "6.2", "chapter": "ch6", "title": "扩展符号", "slide_ref": "ch6-10: 1",
                "exam_priority": "了解", "target_level": "辨认",
            },
        ], ensure_ascii=False), encoding="utf-8")
        self.run_prep("topic", "import", str(source_file))
        self.run_prep(
            "manifest", "add", "--doc-id", "ch6-1", "--path", "raw/ch6.pdf", "--format", "pdf",
            "--layer", "原件", "--role", "课程主线", "--tier", "必查", "--state", "已入总表",
            "--extraction-risk", "第5页的公式待复核",
        )
        self.run_prep(
            "status", "set", "--target-standard", "高标准全覆盖，能手写主线", "--exam-date", "2026-12-07",
            "--remaining-budget", "8 小时", "--current-stage", "阶段 3", "--next-action", "讲评练习",
            "--chapter", "ch6", "--chapter-note", "原件已读",
        )
        self.run_prep("profile", "set", "--note", "复查条件", "--note", "手写推导", "--note", "核对符号")

        overview = self.run_prep("overview")
        self.assertEqual(overview.splitlines()[0], "[红线] 默认高标准全覆盖｜学习者未授权降标或放弃范围｜禁主动提切速读")
        for text in ("能手写主线", "2026-12-07", "8 小时", "手写推导", "已达标 0｜待攻克 1", "原件已读"):
            self.assertIn(text, overview)

        export = self.folder / "reports" / "review" / "inspect.txt"
        confirmation = self.run_prep("inspect", "--ch", "ch6", "--only", "todo", "--output", str(export))
        self.assertIn(str(export), confirmation)
        self.assertNotIn("关系代数", confirmation)
        inspection = export.read_text(encoding="utf-8")
        warning = "[注意] 关联材料含未视觉复核的非纯文本高敏页"
        for text in (warning, "课堂符号", "手写表达式", "老师最后口径", "[师] 期末答疑", "未验证"):
            self.assertIn(text, inspection)
        self.assertNotIn("扩展符号", self.run_prep("inspect", "--ch", "ch6", "--only", "core"))
        self.assertNotIn(warning, self.run_prep("inspect", "--topic", "6.2"))
        self.assertIn(warning, self.run_prep("manifest", "list"))

    def test_profile_accepts_one_note(self):
        self.run_prep("profile", "set", "--note", "复查条件")
        self.assertIn("复查条件", self.run_prep("overview"))

    def test_mark_typo_preserves_original_evidence_and_replays(self):
        self.add_topic("6.1")
        self.add_log("Q1")
        diff = self.add_log("Q2", "错或部分错", note="抄错下标")
        self.assertIn("能独立完成 / 已达标 -> 有具体缺口 / 待攻克", diff)
        self.run_prep("log", "mark-typo", "--log-id", "2", "--reason", "审题后确认笔误")

        inspection = self.run_prep("inspect", "--topic", "6.1")
        self.assertIn("能独立完成", inspection)
        logs = [json.loads(line) for line in inspection.splitlines() if line.startswith('{"log_id"')]
        original = logs[0]
        self.assertEqual(original["log_id"], 2)
        self.assertEqual(original["result"], "错或部分错")
        self.assertEqual(original["note"], "抄错下标")
        self.assertEqual(original["is_typo"], 1)
        self.assertEqual(original["typo_reason"], "审题后确认笔误")
        self.assertIn("近 7 天笔误｜1 条", self.run_prep("overview"))


if __name__ == "__main__":
    unittest.main()
