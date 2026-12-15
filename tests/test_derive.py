"""T01-T09, T18 and A03-A08: state machine, derivation and CLI validation."""
from __future__ import annotations

import itertools
import json

try:
    from .helpers import (
        PrepTestCase, norm_id, norm_ids, set_round_times, local_noon_days_ago_utc,
        expected_days_since, point_spec, pt_ref, part, simple_paper,
        single_point_paper, res, gpart, contains_marker, ids_of_queue,
    )
except ImportError:  # direct execution / discover -s tests
    from helpers import (
        PrepTestCase, norm_id, norm_ids, set_round_times, local_noon_days_ago_utc,
        expected_days_since, point_spec, pt_ref, part, simple_paper,
        single_point_paper, res, gpart, contains_marker, ids_of_queue,
    )


def find_queue_item(queue, pid):
    for item in queue or []:
        try:
            if norm_id(item) == norm_id(pid):
                return item
        except AssertionError:
            continue
    return None


def causes_from_db_row(row):
    raw = row.get("causes_json")
    if raw is None:
        return []
    try:
        return list(json.loads(raw))
    except Exception:
        return list(raw)


class DeriveTests(PrepTestCase):

    # ------------------------------------------------------------------
    # T01
    # ------------------------------------------------------------------
    def test_T01_same_round_main_ok_aux_error_order_independent(self):
        """T01: same-round main 全对 + aux 有错 -> 待复测 with causes, any order."""
        part_keys = ["q1.1", "q1.2", "q1.3"]
        for idx, order in enumerate(itertools.permutations(part_keys)):
            course = self.tmp / f"t01_{idx}"
            course.mkdir()
            self.init_course(course=course)
            [pid] = self.add_points([point_spec("主辅同轮考点")], course=course)
            payload = simple_paper("T01 轮", [
                part("q1.1", [pt_ref(pid, main=True)], prompt="P1", answer="A1", rubric="R1"),
                part("q1.2", [pt_ref(pid, main=False)], prompt="P2", answer="A2", rubric="R2"),
                part("q1.3", [pt_ref(pid, main=False)], prompt="P3", answer="A3", rubric="R3"),
            ])
            rid, _, _ = self.draft_and_publish(payload, course=course)
            by_part = {
                "q1.1": gpart("q1.1", [res(pid, "全对")], answer_text="a1", analysis_md="ok1"),
                "q1.2": gpart("q1.2", [res(pid, "有错", ["方法"])], answer_text="a2", analysis_md="err2"),
                "q1.3": gpart("q1.3", [res(pid, "全对")], answer_text="a3", analysis_md="ok3"),
            }
            self.grade(rid, [by_part[k] for k in order], course=course)
            p = self.assert_point(
                pid, course=course,
                state="待复测", slip_count=0, active_causes={"方法"},
            )
            self.assertEqual(set(p.get("active_causes") or []), {"方法"})

    # ------------------------------------------------------------------
    # T02
    # ------------------------------------------------------------------
    def test_T02_normal_weight_objective_and_generative_order_independent(self):
        """T02: weight 2 objective win + generative win -> 已过 in any order; never downgrades."""
        part_keys = ["q1.1", "q1.2", "q1.3"]
        for idx, order in enumerate(itertools.permutations(part_keys)):
            course = self.tmp / f"t02_{idx}"
            course.mkdir()
            self.init_course(course=course)
            [pid] = self.add_points([point_spec("普通权重考点", weight=2)], course=course)
            payload = simple_paper("T02 轮", [
                part("q1.1", [pt_ref(pid, main=True, objective=True)],
                     prompt="客观问", answer="A1", rubric="R1"),
                part("q1.2", [pt_ref(pid, main=True, objective=False)],
                     prompt="生成问", answer="A2", rubric="R2"),
                part("q1.3", [pt_ref(pid, main=True, objective=True)],
                     prompt="客观问二", answer="A3", rubric="R3"),
            ])
            rid, _, _ = self.draft_and_publish(payload, course=course)
            by_part = {
                "q1.1": gpart("q1.1", [res(pid, "全对")], answer_text="a1", analysis_md="ok"),
                "q1.2": gpart("q1.2", [res(pid, "全对")], answer_text="a2", analysis_md="ok"),
                "q1.3": gpart("q1.3", [res(pid, "全对")], answer_text="a3", analysis_md="ok"),
            }
            self.grade(rid, [by_part[k] for k in order], course=course)
            self.assert_point(pid, course=course, state="已过", slip_count=0, active_causes=[])
            if idx == 0:
                # 新增全对永不降级
                r2_payload = single_point_paper(
                    "T02 第二轮", pid, main=True, objective=True,
                    prompt="再加一胜", answer="A2", rubric="R2",
                )
                rid2, _, _ = self.draft_and_publish(r2_payload, course=course)
                self.grade(rid2, [gpart("q1.1", [res(pid, "全对")],
                                        answer_text="again", analysis_md="ok")], course=course)
                self.assert_point(pid, course=course, state="已过", slip_count=0, active_causes=[])

    # ------------------------------------------------------------------
    # T03
    # ------------------------------------------------------------------
    def test_T03_weight3_same_round_two_wins_counts_once(self):
        """T03: weight=3 counts one win per round; only a second round reaches 已过."""
        self.init_course()
        [pid] = self.add_points([point_spec("核心二验考点", weight=3)])
        payload = simple_paper("T03 第1轮", [
            part("q1.1", [pt_ref(pid, main=True, objective=False)], prompt="主测一", answer="A", rubric="R"),
            part("q1.2", [pt_ref(pid, main=True, objective=False)], prompt="主测二", answer="B", rubric="R"),
        ])
        rid1, _, _ = self.draft_and_publish(payload)
        self.grade(rid1, [
            gpart("q1.1", [res(pid, "全对")], answer_text="a1", analysis_md="ok"),
            gpart("q1.2", [res(pid, "全对")], answer_text="a2", analysis_md="ok"),
        ])
        p = self.assert_point(pid, state="初步过", slip_count=0, active_causes=[])
        self.assertEqual(list(p.get("preliminary_reasons") or []), ["核心二验"])

        rid2 = norm_id(self.draft_and_publish(
            single_point_paper("T03 第2轮", pid, main=True, objective=False,
                               prompt="跨轮再胜", answer="C", rubric="R"),
        )[0])
        self.grade(rid2, [gpart("q1.1", [res(pid, "全对")], answer_text="a3", analysis_md="ok")])
        self.assert_point(pid, state="已过", slip_count=0, active_causes=[])

    # ------------------------------------------------------------------
    # T04
    # ------------------------------------------------------------------
    def test_T04_slip_same_round_once_cross_round_degrades(self):
        """T04: same-round two 粗心 counts once; another round of 粗心 degrades."""
        self.init_course()
        [pid] = self.add_points([point_spec("粗心升级考点", weight=2)])
        rid1, _, _ = self.draft_and_publish(
            single_point_paper("T04 第1轮", pid, main=True, objective=False))
        self.grade(rid1, [gpart("q1.1", [res(pid, "全对")], answer_text="ok", analysis_md="ok")])
        self.assert_point(pid, state="已过", slip_count=0)

        rid2, _, _ = self.draft_and_publish(simple_paper("T04 第2轮", [
            part("q1.1", [pt_ref(pid, main=True)], prompt="粗心一", answer="A", rubric="R"),
            part("q1.2", [pt_ref(pid, main=True)], prompt="粗心二", answer="B", rubric="R"),
        ]))
        self.grade(rid2, [
            gpart("q1.1", [res(pid, "粗心", ["计算"])], answer_text="a1", analysis_md="计算错"),
            gpart("q1.2", [res(pid, "粗心", ["计算"])], answer_text="a2", analysis_md="计算错"),
        ])
        self.assert_point(pid, state="已过", slip_count=1, active_causes={"计算"})
        st = self.status()
        self.assertIn(pid, ids_of_queue(st["queues"]["passed_with_slip"]))
        self.assertNotIn(pid, ids_of_queue(st["queues"]["retest"]))

        rid3, _, _ = self.draft_and_publish(
            single_point_paper("T04 第3轮", pid, main=True, objective=False))
        self.grade(rid3, [gpart("q1.1", [res(pid, "粗心", ["审题"])], answer_text="a3", analysis_md="审题错")])
        self.assert_point(pid, state="待复测", slip_count=2, active_causes={"计算", "审题"})
        st = self.status()
        self.assertIn(pid, ids_of_queue(st["queues"]["retest"]))
        self.assertNotIn(pid, ids_of_queue(st["queues"]["passed_with_slip"]))

    # ------------------------------------------------------------------
    # T05
    # ------------------------------------------------------------------
    def test_T05_main_win_clears_slip_and_causes(self):
        """T05: independent main win clears slip_count and active_causes."""
        # Path 1: 初步过 + main win -> 已过
        c1 = self.new_course("t05_a")
        [p1] = self.add_points([point_spec("初步过胜场考点", weight=3)], course=c1)
        r1, _, _ = self.draft_and_publish(
            single_point_paper("P1 R1", p1, main=True, objective=False), course=c1)
        self.grade(r1, [gpart("q1.1", [res(p1, "全对")], answer_text="a", analysis_md="ok")], course=c1)
        self.assert_point(p1, course=c1, state="初步过")
        r2, _, _ = self.draft_and_publish(
            single_point_paper("P1 R2", p1, main=True, objective=False), course=c1)
        self.grade(r2, [gpart("q1.1", [res(p1, "全对")], answer_text="a", analysis_md="ok")], course=c1)
        self.assert_point(p1, course=c1, state="已过", slip_count=0, active_causes=[])

        # Path 2: 初步过 + 粗心 -> still 初步过 with slip 1; then win clears everything
        c2 = self.new_course("t05_b")
        [p2] = self.add_points([point_spec("初步过带粗心考点", weight=3)], course=c2)
        r1, _, _ = self.draft_and_publish(
            single_point_paper("P2 R1", p2, main=True, objective=False), course=c2)
        self.grade(r1, [gpart("q1.1", [res(p2, "全对")], answer_text="a", analysis_md="ok")], course=c2)
        r2, _, _ = self.draft_and_publish(
            single_point_paper("P2 R2", p2, main=True, objective=False), course=c2)
        self.grade(r2, [gpart("q1.1", [res(p2, "粗心", ["计算"])], answer_text="a", analysis_md="slip")], course=c2)
        self.assert_point(p2, course=c2, state="初步过", slip_count=1, active_causes={"计算"})
        r3, _, _ = self.draft_and_publish(
            single_point_paper("P2 R3", p2, main=True, objective=False), course=c2)
        self.grade(r3, [gpart("q1.1", [res(p2, "全对")], answer_text="a", analysis_md="ok")], course=c2)
        self.assert_point(p2, course=c2, state="已过", slip_count=0, active_causes=[])

        # Path 3: 先粗心后主测胜场
        c3 = self.new_course("t05_c")
        [p3] = self.add_points([point_spec("粗心后胜场考点", weight=2)], course=c3)
        r1, _, _ = self.draft_and_publish(
            single_point_paper("P3 R1", p3, main=True, objective=False), course=c3)
        self.grade(r1, [gpart("q1.1", [res(p3, "粗心", ["计算"])], answer_text="a", analysis_md="slip")], course=c3)
        self.assert_point(p3, course=c3, state="待复测", slip_count=1, active_causes={"计算"})
        r2, _, _ = self.draft_and_publish(
            single_point_paper("P3 R2", p3, main=True, objective=False), course=c3)
        self.grade(r2, [gpart("q1.1", [res(p3, "全对")], answer_text="a", analysis_md="ok")], course=c3)
        self.assert_point(p3, course=c3, state="已过", slip_count=0, active_causes=[])

    # ------------------------------------------------------------------
    # T06
    # ------------------------------------------------------------------
    def test_T06_aux_win_after_main_error_does_not_change_clock(self):
        """T06: aux 全对 after a main 有错 neither promotes nor clears causes nor refreshes clock."""
        c = self.new_course("t06")
        ids = self.add_points([point_spec("甲考点"), point_spec("乙考点")], course=c)
        a, b = ids
        r1, _, _ = self.draft_and_publish(
            single_point_paper("T06 R1", a, main=True, objective=False), course=c)
        self.grade(r1, [gpart("q1.1", [res(a, "有错", ["原理"])], answer_text="a", analysis_md="err")], course=c)
        p1 = self.assert_point(a, course=c, state="待复测", slip_count=0, active_causes={"原理"},
                               rounds_since_activity=0)

        r2_payload = simple_paper("T06 R2", [
            part("q1.1", [pt_ref(a, main=False), pt_ref(b, main=True)],
                 prompt="辅测甲并主测乙", answer="A", rubric="R"),
        ])
        r2, _, pub2 = self.draft_and_publish(r2_payload, course=c)
        self.grade(r2, [gpart("q1.1", [res(a, "全对"), res(b, "全对")],
                              answer_text="a", analysis_md="ok")], course=c)
        p2 = self.assert_point(a, course=c, state="待复测", slip_count=0, active_causes={"原理"},
                               rounds_since_activity=1)
        self.assert_point(b, course=c, state="已过", slip_count=0, active_causes=[])
        if "last_activity_seq" in p1:
            self.assertEqual(p2.get("last_activity_seq"), p1.get("last_activity_seq"))
        if "last_activity_at" in p1:
            self.assertEqual(p2.get("last_activity_at"), p1.get("last_activity_at"))
        # r2 graded round exists with larger publish_seq, so round-distance is 1.
        rounds = {r["id"]: r for r in self.db_rounds(course=c)}
        self.assertEqual(rounds[r2]["publish_seq"], rounds[r1]["publish_seq"] + 1)
        self.assertEqual(pub2["publish_seq"], rounds[r2]["publish_seq"])

    # ------------------------------------------------------------------
    # T07
    # ------------------------------------------------------------------
    def test_T07_regrade_after_later_rounds_preserves_seq_and_times(self):
        """T07: regrading r1 after r2/r3 keeps publish_seq/published_at/graded_at; replay stays in seq order."""
        c = self.new_course("t07")
        [pid] = self.add_points([point_spec("改判重放考点", weight=3)], course=c)

        r1, _, _ = self.draft_and_publish(
            single_point_paper("T07 R1", pid, main=True), course=c)
        self.grade(r1, [gpart("q1.1", [res(pid, "有错", ["原理"])],
                              answer_text="r1作答", analysis_md="r1解析")], course=c)
        self.assert_point(pid, course=c, state="待复测", active_causes={"原理"})

        r2, _, _ = self.draft_and_publish(
            single_point_paper("T07 R2", pid, main=True), course=c)
        self.grade(r2, [gpart("q1.1", [res(pid, "全对")], answer_text="r2作答", analysis_md="ok")], course=c)
        self.assert_point(pid, course=c, state="初步过", active_causes=[])

        r3, _, _ = self.draft_and_publish(
            single_point_paper("T07 R3", pid, main=True), course=c)
        self.grade(r3, [gpart("q1.1", [res(pid, "有错", ["方法"])],
                              answer_text="r3作答", analysis_md="r3解析")], course=c)
        self.assert_point(pid, course=c, state="待复测", active_causes={"方法"})

        before_rounds = {
            r["id"]: dict(r) for r in self.db_rounds(course=c)
        }
        self.assertEqual(len(before_rounds), 3)

        # Regrade r1: 有错 -> 全对. Correct replay r1,r2,r3 ends 待复测 {方法};
        # a naive append/regrade-time ordering would end at 初步过/已过 with cleared causes.
        # Omit answer_text in the patch so the original "r1作答" must be preserved.
        self.grade(r1, [{"part": "q1.1", "analysis_md": "改判为全对",
                         "results": [res(pid, "全对")]}], course=c)
        self.assert_point(pid, course=c, state="待复测", slip_count=0, active_causes={"方法"})
        grades = self.db_grades(r1, course=c)
        self.assertEqual(len(grades), 1)
        self.assertEqual(grades[0]["answer_text"], "r1作答")
        self.assertEqual(grades[0]["result"], "全对")
        self.assertEqual(grades[0]["analysis_md"], "改判为全对")

        # Analysis-only regrade of r1 must also preserve state and timestamps.
        self.grade(r1, [{"part": "q1.1", "analysis_md": "仅补充解析说明"}], course=c)
        self.assert_point(pid, course=c, state="待复测", slip_count=0, active_causes={"方法"})
        grades = self.db_grades(r1, course=c)
        self.assertEqual(grades[0]["analysis_md"], "仅补充解析说明")
        self.assertEqual(grades[0]["answer_text"], "r1作答")
        self.assertEqual(grades[0]["result"], "全对")

        after_rounds = {r["id"]: dict(r) for r in self.db_rounds(course=c)}
        for rid in before_rounds:
            for col in ("publish_seq", "published_at", "graded_at", "created_at"):
                self.assertEqual(after_rounds[rid][col], before_rounds[rid][col],
                                 f"round {rid} {col} drifted after regrade")
        listed = {norm_id(r["id"]): r for r in self.ok_json("round", "list", "--json", course=c)["rounds"]}
        for rid in before_rounds:
            for col in ("publish_seq", "published_at", "graded_at"):
                self.assertEqual(listed[rid][col], before_rounds[rid][col])

    # ------------------------------------------------------------------
    # T08
    # ------------------------------------------------------------------
    def test_T08_reverse_publish_order_follows_publish_seq(self):
        """T08: r1 drafted first, r2 second; publish r2 then r1 -> seq(r2) < seq(r1)."""
        c = self.new_course("t08")
        [pid] = self.add_points([point_spec("逆序发布考点", weight=2)], course=c)
        d1 = self.draft(single_point_paper("T08 R1", pid, main=True), course=c)
        d2 = self.draft(single_point_paper("T08 R2", pid, main=True), course=c)
        r1 = norm_id(d1["round_id"])
        r2 = norm_id(d2["round_id"])
        self.assertLess(r1, r2)

        p2 = self.publish(r2, course=c)
        self.assertEqual(p2["publish_seq"], 1)
        self.grade(r2, [gpart("q1.1", [res(pid, "全对")], answer_text="r2", analysis_md="ok")], course=c)
        self.assert_point(pid, course=c, state="已过")

        p1 = self.publish(r1, course=c)
        self.assertEqual(p1["publish_seq"], 2)
        self.grade(r1, [gpart("q1.1", [res(pid, "有错", ["原理"])], answer_text="r1", analysis_md="err")], course=c)
        # Replay r2(全对) -> r1(有错) => 待复测; id order r1 -> r2 would be 已过.
        self.assert_point(pid, course=c, state="待复测", slip_count=0, active_causes={"原理"})
        rows = {r["id"]: r for r in self.db_rounds(course=c)}
        self.assertLess(rows[r2]["publish_seq"], rows[r1]["publish_seq"])

    # ------------------------------------------------------------------
    # T09
    # ------------------------------------------------------------------
    def test_T09_weight_roundtrip_state_changes_diff(self):
        """T09: weight 2 -> 3 -> 2 yields accurate state_changes diffs; grades unchanged."""
        self.init_course()
        [pid] = self.add_points([point_spec("权重往返考点", weight=2)])
        rid, _, _ = self.draft_and_publish(
            single_point_paper("T09 轮", pid, main=True, objective=False))
        self.grade(rid, [gpart("q1.1", [res(pid, "全对")], answer_text="a", analysis_md="ok")])
        self.assert_point(pid, state="已过", slip_count=0)

        grades_before = [dict(r) for r in self.db_grades()]
        up = self.update_points([{"id": pid, "weight": 3}])
        self.assertEqual(up.get("updated"), 1)
        self.assertIn("warnings", up)
        sc = up.get("state_changes") or {}
        self.assertIn(pid, norm_ids(sc.get("passed_to_preliminary") or []))
        self.assertNotIn(pid, norm_ids(sc.get("preliminary_to_passed") or []))
        self.assertIn("other", sc)
        self.assert_point(pid, state="初步过")
        self.assertEqual([dict(r) for r in self.db_grades()], grades_before)

        down = self.update_points([{"id": f"p{pid}", "weight": 2}])
        self.assertEqual(down.get("updated"), 1)
        sc2 = down.get("state_changes") or {}
        self.assertIn(pid, norm_ids(sc2.get("preliminary_to_passed") or []))
        self.assertNotIn(pid, norm_ids(sc2.get("passed_to_preliminary") or []))
        self.assert_point(pid, state="已过")
        self.assertEqual([dict(r) for r in self.db_grades()], grades_before)

    # ------------------------------------------------------------------
    # T18
    # ------------------------------------------------------------------
    def test_T18_objective_preliminary_reason_status_queue(self):
        """T18: normal-weight purely objective first win -> 初步过 with 客观二验 in status queue."""
        c = self.new_course("t18")
        [pid] = self.add_points([point_spec("纯客观考点", weight=2)], course=c)
        rid, _, _ = self.draft_and_publish(
            single_point_paper("T18 轮", pid, main=True, objective=True), course=c)
        self.grade(rid, [gpart("q1.1", [res(pid, "全对")], answer_text="objective", analysis_md="ok")], course=c)
        p = self.assert_point(pid, course=c, state="初步过", slip_count=0, active_causes=[])
        self.assertEqual(list(p.get("preliminary_reasons") or []), ["客观二验"])
        st = self.status(course=c)
        item = find_queue_item(st["queues"]["preliminary"], pid)
        self.assertIsNotNone(item, f"point {pid} missing from status preliminary queue: {st['queues']}")
        self.assertEqual(list(item.get("preliminary_reasons") or []), ["客观二验"])
        self.assertNotIn(pid, ids_of_queue(st["queues"]["retest"]))
        self.assertNotIn(pid, ids_of_queue(st["queues"]["untested"]))
        self.assertNotIn(pid, ids_of_queue(st["queues"]["passed_with_slip"]))

    # ------------------------------------------------------------------
    # A03
    # ------------------------------------------------------------------
    def test_A03_criteria_evidence_applicability_boundaries(self):
        """A03: synonym polish keeps wins; substantive upgrade stops old/starts new; boundaries."""
        # 1) 同义润色 criteria 保留胜场 (weight 3 needs two rounds)
        c = self.new_course("a03_main")
        [pid] = self.add_points([point_spec("证据边界考点", weight=3)], course=c)
        r1, _, _ = self.draft_and_publish(
            single_point_paper("A03 R1", pid, main=True), course=c)
        self.grade(r1, [gpart("q1.1", [res(pid, "全对")], answer_text="a", analysis_md="ok")], course=c)
        self.assert_point(pid, course=c, state="初步过")
        upd = self.update_points([{"id": pid, "criteria": "能独立完成「证据边界考点」的验收任务并给出可验证结果（同义润色）"}], course=c)
        self.assertEqual(upd.get("updated"), 1)
        self.assert_point(pid, course=c, state="初步过")
        self.assertEqual(self.point(pid, course=c)["criteria"],
                         "能独立完成「证据边界考点」的验收任务并给出可验证结果（同义润色）")
        r2, _, _ = self.draft_and_publish(
            single_point_paper("A03 R2", pid, main=True), course=c)
        self.grade(r2, [gpart("q1.1", [res(pid, "全对")], answer_text="a", analysis_md="ok")], course=c)
        self.assert_point(pid, course=c, state="已过")

        # 2) 实质升级目标走停旧建新不得继承胜场
        self.update_points([{"id": pid, "status": "已停用"}], course=c)
        [new_pid] = self.add_points([point_spec(
            "证据边界考点（升级目标）", weight=3,
            criteria="能独立完成升级后的全新验收任务并给出可验证结果。",
        )], course=c)
        self.assert_point(new_pid, course=c, state="未测", slip_count=0, active_causes=[])
        self.assertEqual(self.point(pid, course=c)["status"], "已停用")
        st = self.status(course=c)
        self.assertEqual(st["coverage"]["total"], 1)
        self.assertEqual(st["coverage"]["passed"], 0)
        self.assertIn(new_pid, ids_of_queue(st["queues"]["untested"]))
        for qname in ("retest", "preliminary", "untested", "passed_with_slip"):
            self.assertNotIn(pid, ids_of_queue(st["queues"][qname]))
        self.assertNotIn(pid, norm_ids([p["id"] for p in st.get("passed_points", [])]))

        # 3) 待批期间禁改引用点 criteria
        c2 = self.new_course("a03_pending")
        [qid] = self.add_points([point_spec("待批引用考点")], course=c2)
        self.draft_and_publish(single_point_paper("A03 待批", qid, main=True), course=c2)
        before_q = dict(self.point(qid, course=c2))
        r = self.expect_fail("point", "update", obj=[{"id": qid, "criteria": "待批期间试图修改验收标准"}], course=c2)
        self.assert_mentions(r.combined, str(qid), f"p{qid}", "criteria", "待批")
        self.assertEqual(self.point(qid, course=c2)["criteria"], before_q["criteria"])

        # 4) 有历史有效考内点禁清空 criteria
        c3 = self.new_course("a03_history")
        [hid] = self.add_points([point_spec("历史考点")], course=c3)
        r1, _, _ = self.draft_and_publish(single_point_paper("A03 历史", hid, main=True), course=c3)
        self.grade(r1, [gpart("q1.1", [res(hid, "全对")], answer_text="a", analysis_md="ok")], course=c3)
        orig = self.point(hid, course=c3)["criteria"]
        for blank in ("", "   "):
            r = self.expect_fail("point", "update", obj=[{"id": hid, "criteria": blank}], course=c3)
            self.assert_mentions(r.combined, str(hid), f"p{hid}", "criteria", "验收")
            self.assertEqual(self.point(hid, course=c3)["criteria"], orig)

    # ------------------------------------------------------------------
    # A05
    # ------------------------------------------------------------------
    def test_A05_publish_seq_clock_tie_and_rollback(self):
        """A05: same-second tie and rolled-back clock still follow publish_seq everywhere."""
        c = self.new_course("a05")
        [pid] = self.add_points([point_spec("时钟顺序考点", weight=2)], course=c)

        d1 = self.draft(simple_paper("第1轮 T1", [
            part("q1.1", [pt_ref(pid, main=True)], prompt="PROMPT_R1", answer="ANS_R1", rubric="RUB_R1"),
        ], stem="STEM_R1"), course=c)
        d2 = self.draft(simple_paper("第2轮 T2", [
            part("q1.1", [pt_ref(pid, main=True)], prompt="PROMPT_R2", answer="ANS_R2", rubric="RUB_R2"),
        ], stem="STEM_R2"), course=c)
        r1, r2 = norm_id(d1["round_id"]), norm_id(d2["round_id"])
        self.assertLess(r1, r2)

        p2 = self.publish(r2, course=c)
        self.assertEqual(p2["publish_seq"], 1)
        self.grade(r2, [gpart("q1.1", [res(pid, "有错", ["原理"])],
                              answer_text="R2答", analysis_md="r2 解析")], course=c)
        self.assert_point(pid, course=c, state="待复测", active_causes={"原理"})

        p1 = self.publish(r1, course=c)
        self.assertEqual(p1["publish_seq"], 2)
        self.grade(r1, [gpart("q1.1", [res(pid, "全对")], answer_text="R1答", analysis_md="r1 解析")], course=c)
        self.assert_point(pid, course=c, state="已过", slip_count=0, active_causes=[])

        # Frozen clock: both graded rounds get the exact same timestamps.
        frozen = "2026-12-15T10:00:00Z"
        set_round_times(c, r1, published_at=frozen, graded_at=frozen)
        set_round_times(c, r2, published_at=frozen, graded_at=frozen)
        # Same-second tie must still replay r2(seq1) -> r1(seq2) => 已过.
        self.assert_point(pid, course=c, state="已过", slip_count=0, active_causes=[])
        # Root page uses max publish_seq (r1, lower id) not max id.
        self.assertEqual(self.ok_json("round", "show", "--html", course=c).get("round_id"), r1)
        root_txt = self.root_page(c).read_text(encoding="utf-8")
        self.assertIn("第1轮 T1", root_txt)
        self.assertIn("R1答", root_txt)
        self.assertNotIn("R2答", root_txt)

        # Clock rollback: existing rounds appear to be in the future; new publish gets real now.
        future = "2099-01-01T00:00:00Z"
        set_round_times(c, r1, published_at=future, graded_at=future)
        set_round_times(c, r2, published_at=future, graded_at=future)
        d3 = self.draft(simple_paper("第3轮 T3", [
            part("q1.1", [pt_ref(pid, main=True)], prompt="PROMPT_R3", answer="ANS_R3", rubric="RUB_R3"),
        ], stem="STEM_R3"), course=c)
        r3 = norm_id(d3["round_id"])
        p3 = self.publish(r3, course=c)
        self.assertEqual(p3["publish_seq"], 3)
        self.assertRegex(p3["published_at"], r"^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}Z$")
        # r3's wall timestamp is earlier than r1/r2's stored future timestamps, yet seq is monotonic.
        self.assertLess(p3["published_at"], future)
        self.grade(r3, [gpart("q1.1", [res(pid, "有错", ["方法"])],
                              answer_text="R3答", analysis_md="r3 解析")], course=c)
        # Correct seq replay: r2 err -> r1 win clears -> r3 err => 待复测 {方法}.
        self.assert_point(pid, course=c, state="待复测", slip_count=0, active_causes={"方法"})

        rows = {r["id"]: r for r in self.db_rounds(course=c)}
        self.assertEqual(rows[r2]["publish_seq"], 1)
        self.assertEqual(rows[r1]["publish_seq"], 2)
        self.assertEqual(rows[r3]["publish_seq"], 3)

        # Recent question summary points at latest publish_seq (r3).
        detail = self.ok_json("point", "list", "--detail", "--json", course=c)
        item = next(p for p in detail["points"] if norm_id(p["id"]) == pid)
        recent = item.get("recent_questions")
        self.assertIsNotNone(recent, f"recent_questions missing in detail: {item!r}")
        self.assertTrue(contains_marker(recent, "PROMPT_R3"),
                        f"latest published question prompt missing: {recent!r}")

        # Root page follows r3 (max publish_seq).
        root_hash = self.root_page(c).read_bytes()
        self.assertIn("第3轮 T3", self.root_page(c).read_text(encoding="utf-8"))
        self.assertIn("R3答", self.root_page(c).read_text(encoding="utf-8"))
        self.assertTrue(self.view_page(r3, c).is_file())
        self.assertTrue(root_hash)

    # ------------------------------------------------------------------
    # A06
    # ------------------------------------------------------------------
    def test_A06_cascade_error_five_branches_and_void_filter(self):
        """A06: five cascade branches; 废题 preserves old wins/causes and never refreshes clock."""
        c = self.new_course("a06")
        ids = self.add_points([
            point_spec("A正常沿用"), point_spec("B沿用全对"), point_spec("C退化废题"),
            point_spec("D独立新错"), point_spec("E非独立沿用"), point_spec("F废题保错因"),
        ], course=c)
        pa, pb, pc, pd, pe, pf = ids

        # Prior round: C gets a win (已过); F gets an active mistake.
        r1, _, _ = self.draft_and_publish(simple_paper("A06 前置轮", [
            part("q1.1", [pt_ref(pc, main=True)], prompt="C 前轮", answer="AC", rubric="RC"),
            part("q1.2", [pt_ref(pf, main=True)], prompt="F 前轮", answer="AF", rubric="RF"),
        ]), course=c)
        self.grade(r1, [
            gpart("q1.1", [res(pc, "全对")], answer_text="c1", analysis_md="ok"),
            gpart("q1.2", [res(pf, "有错", ["记忆"])], answer_text="f1", analysis_md="记忆错"),
        ], course=c)
        self.assert_point(pc, course=c, state="已过", slip_count=0, active_causes=[])
        p_f_before = self.assert_point(pf, course=c, state="待复测", slip_count=0,
                                       active_causes={"记忆"}, rounds_since_activity=0)
        p_c_before = self.point(pc, course=c)

        # Comprehensive question, five cascade branches.
        r2_payload = simple_paper("A06 综合大题", [
            part("q1.1", [pt_ref(pa, main=True)], prompt="第一问", answer="AA", rubric="RA"),
            part("q1.2", [pt_ref(pb, main=True)], prompt="第二问沿用第一问正确结果", answer="AB", rubric="RB"),
            part("q1.3", [pt_ref(pc, main=True)], prompt="第三问因前问连带退化", answer="AC", rubric="RC"),
            part("q1.4", [pt_ref(pd, main=True)], prompt="第四问独立新错", answer="AD", rubric="RD"),
            part("q1.5", [pt_ref(pe, main=True)], prompt="第五问沿用前问结果", answer="AE", rubric="RE"),
            part("q1.6", [pt_ref(pf, main=True)], prompt="第六问连带退化", answer="AF", rubric="RF"),
        ], stem="A06 综合题干")
        r2, _, _ = self.draft_and_publish(r2_payload, course=c)
        self.grade(r2, [
            gpart("q1.1", [res(pa, "全对")], answer_text="a1", analysis_md="独立全对"),
            gpart("q1.2", [res(pb, "全对")], answer_text="a2", analysis_md="正常沿用第一问正确结果，独立全对"),
            gpart("q1.3", [res(pc, "废题")], answer_text="a3",
                  analysis_md="前问连带错误导致本问退化，未能有效考查，判废题（无效证据）"),
            gpart("q1.4", [res(pd, "有错", ["原理"])], answer_text="a4", analysis_md="新增独立原理错误"),
            gpart("q1.5", [res(pe, "非独立")], answer_text="a5", analysis_md="沿用前问结果，不独立"),
            gpart("q1.6", [res(pf, "废题")], answer_text="a6",
                  analysis_md="前问连带错误导致本问退化，判废题（无效证据）"),
        ], course=c)

        # Stored results / is_main / causes per point.
        rows = {(r["part_key"], norm_id(r["point_id"])): r for r in self.db_grades(r2, course=c)}
        expected = {
            ("q1.1", pa): ("全对", []), ("q1.2", pb): ("全对", []),
            ("q1.3", pc): ("废题", []), ("q1.4", pd): ("有错", ["原理"]),
            ("q1.5", pe): ("非独立", []), ("q1.6", pf): ("废题", []),
        }
        self.assertEqual(len(rows), 6)
        for key, (want_result, want_causes) in expected.items():
            row = rows[key]
            self.assertEqual(row["result"], want_result, f"{key} result")
            self.assertEqual(int(row["is_main"]), 1, f"{key} is_main")
            self.assertEqual(int(row["is_objective"]), 0, f"{key} is_objective")
            self.assertEqual(causes_from_db_row(row), want_causes, f"{key} causes")

        # Derived states, wins, causes and clocks.
        self.assert_point(pa, course=c, state="已过", slip_count=0, active_causes=[])
        self.assert_point(pb, course=c, state="已过", slip_count=0, active_causes=[])
        p_c = self.assert_point(pc, course=c, state="已过", slip_count=0, active_causes=[],
                                rounds_since_activity=1)
        self.assert_point(pd, course=c, state="待复测", slip_count=0, active_causes={"原理"},
                          rounds_since_activity=0)
        self.assert_point(pe, course=c, state="待复测", slip_count=0, active_causes=[],
                          rounds_since_activity=0)
        p_f = self.assert_point(pf, course=c, state="待复测", slip_count=0, active_causes={"记忆"},
                                rounds_since_activity=1)
        if "last_activity_seq" in p_c_before:
            self.assertEqual(p_c.get("last_activity_seq"), p_c_before.get("last_activity_seq"))
        if "last_activity_at" in p_c_before:
            self.assertEqual(p_c.get("last_activity_at"), p_c_before.get("last_activity_at"))
        if "last_activity_seq" in p_f_before:
            self.assertEqual(p_f.get("last_activity_seq"), p_f_before.get("last_activity_seq"))
        if "last_activity_at" in p_f_before:
            self.assertEqual(p_f.get("last_activity_at"), p_f_before.get("last_activity_at"))

        # Branch 5: local regrade of the first question only touches that row; no auto-cascade.
        before_r2 = {r["id"]: dict(r) for r in self.db_rounds(course=c)}
        others_before = {
            k: dict(v) for k, v in rows.items() if k[0] != "q1.1"
        }
        self.grade(r2, [gpart("q1.1", [res(pa, "有错", ["方法"])],
                              answer_text="a1", analysis_md="改判首问：新增独立方法错误")], course=c)
        rows_after = {(r["part_key"], norm_id(r["point_id"])): r for r in self.db_grades(r2, course=c)}
        a_row = rows_after[("q1.1", pa)]
        self.assertEqual(a_row["result"], "有错")
        self.assertEqual(causes_from_db_row(a_row), ["方法"])
        for k, old in others_before.items():
            self.assertEqual(rows_after[k], old, f"regrade first question changed {k}")
        self.assert_point(pa, course=c, state="待复测", slip_count=0, active_causes={"方法"})
        self.assert_point(pb, course=c, state="已过", slip_count=0, active_causes=[])
        self.assert_point(pc, course=c, state="已过", rounds_since_activity=1)
        after_r2 = {r["id"]: dict(r) for r in self.db_rounds(course=c)}
        for col in ("publish_seq", "published_at", "graded_at"):
            self.assertEqual(after_r2[r2][col], before_r2[r2][col])

    # ------------------------------------------------------------------
    # A07
    # ------------------------------------------------------------------
    def test_A07_non_independent_and_white_paper_boundaries(self):
        """A07: 非独立+粗心 same round; non-independent validation; white-paper branch; rejected blanks."""
        c = self.new_course("a07")
        ids = self.add_points([point_spec("甲考点"), point_spec("乙考点")], course=c)
        pa, pb = ids
        r_payload = simple_paper("A07 轮", [
            part("q1.1", [pt_ref(pa, main=True)], prompt="主测甲", answer="AA", rubric="RA"),
            part("q1.2", [pt_ref(pa, main=False)], prompt="辅测甲", answer="AA2", rubric="RA2"),
            part("q1.3", [pt_ref(pb, main=True)], prompt="主测乙", answer="AB", rubric="RB"),
        ])
        rid, _, _ = self.draft_and_publish(r_payload, course=c)

        def valid_parts():
            return [
                gpart("q1.1", [res(pa, "非独立")], answer_text="甲答1", analysis_md="依赖提示完成，非独立。"),
                gpart("q1.2", [res(pa, "粗心", ["计算"])], answer_text="甲答2", analysis_md="计算抄录失误。"),
                gpart("q1.3", [res(pb, "有错", [])], answer_text="",
                      analysis_md="白卷：完全未作答，无法进一步细分错因，依据不足说明。"),
            ]

        # Invalid submissions must be rejected with no partial write.
        invalids = []
        p = valid_parts(); p[0]["results"] = [res(pa, "非独立", ["方法"])]
        invalids.append(("非独立带非空错因", p, ("causes", "错因", "非独立")))

        p = valid_parts(); p[2]["analysis_md"] = ""
        invalids.append(("白卷有错空解析", p, ("analysis", "解析", "analysis_md")))

        p = valid_parts(); p[2]["answer_text"] = "有作答"; p[2]["analysis_md"] = "有过程但归因不明"
        p[2]["results"] = [res(pb, "有错", ["计算"])]
        invalids.append(("有错缺能力类错因", p, ("causes", "错因", "能力")))

        p = valid_parts(); p[0]["results"] = [res(pa, "全对")]; p[0]["answer_text"] = ""
        invalids.append(("非白卷空原答", p, ("answer", "原答", "作答", "answer_text")))

        p = valid_parts(); p[0]["results"] = [res(pa, "全对")]; p[0]["analysis_md"] = "   "
        invalids.append(("全对空解析", p, ("analysis", "解析", "analysis_md")))

        p = valid_parts(); p[0]["results"] = [res(pa, "全对", ["计算"])]
        invalids.append(("全对带错因", p, ("causes", "错因", "全对")))

        for name, parts_payload, needles in invalids:
            with self.subTest(case=name):
                r = self.grade_fail(rid, parts_payload, course=c)
                self.assert_mentions(r.combined, *needles)
                self.assertEqual(self.db_grades(rid, course=c), [],
                                 f"partial write after rejected grade ({name})")
                self.assertEqual(self.db_round(rid, course=c)["state"], "待批改",
                                 f"round state changed after rejected grade ({name})")
                self.assertFalse(self.view_page(rid, c).exists(),
                                 f"view page written despite rejected grade ({name})")

        self.grade(rid, valid_parts(), course=c)
        rows = {(r["part_key"], norm_id(r["point_id"])): r for r in self.db_grades(rid, course=c)}
        self.assertEqual(len(rows), 3)
        self.assertEqual(int(rows[("q1.1", pa)]["is_main"]), 1)
        self.assertEqual(int(rows[("q1.2", pa)]["is_main"]), 0)
        self.assertEqual(rows[("q1.1", pa)]["result"], "非独立")
        self.assertEqual(causes_from_db_row(rows[("q1.1", pa)]), [])
        self.assertEqual(rows[("q1.2", pa)]["result"], "粗心")
        self.assertEqual(causes_from_db_row(rows[("q1.2", pa)]), ["计算"])
        self.assertEqual(rows[("q1.3", pb)]["result"], "有错")
        self.assertEqual(causes_from_db_row(rows[("q1.3", pb)]), [])
        self.assertEqual(rows[("q1.3", pb)]["answer_text"], "")

        # Same point: 非独立 (main) + 粗心 (aux). Slip branch applies; 非独立 never pollutes causes.
        self.assert_point(pa, course=c, state="待复测", slip_count=1, active_causes={"计算"})
        # 白卷 有错 + causes=[] + non-empty explanation is legal.
        self.assert_point(pb, course=c, state="待复测", slip_count=0, active_causes=[])

    # ------------------------------------------------------------------
    # A08
    # ------------------------------------------------------------------
    def test_A08_clock_queue_round_interval_and_reasons(self):
        """A08: day clocks, reverse-publish/delete intervals, passed_with_slip, double reasons, 0/0, mixed 未做."""
        # -- zero denominator -------------------------------------------------
        cz = self.new_course("a08_zero")
        self.add_points([
            point_spec("了解点", scope="了解", weight=1),
            point_spec("不考点", scope="不考", weight=2),
        ], course=cz)
        st = self.status(course=cz)
        self.assertTrue(st.get("initialized"))
        cov = st["coverage"]
        self.assertEqual(cov["passed"], 0)
        self.assertEqual(cov["total"], 0)
        self.assertIsNone(cov["ratio"])
        for w in ("3", "2", "1"):
            self.assertEqual(cov["by_weight"][w], {"passed": 0, "total": 0})
        self.assertEqual(cov["by_chapter"], [])
        self.assertEqual(st["queues"]["untested"], [])
        self.assertEqual(st["queues"]["retest"], [])
        self.assertEqual(st["queues"]["preliminary"], [])
        self.assertEqual(st["queues"]["passed_with_slip"], [])

        # -- cross-day late grading + days_since_pass -------------------------
        cd = self.new_course("a08_days")
        [pd] = self.add_points([point_spec("跨日考点", weight=2)], course=cd)
        r1, _, _ = self.draft_and_publish(
            single_point_paper("A08 迟批", pd, main=True, objective=False), course=cd)
        # Published 4 days ago, graded today: activity proxy must use graded_at (today).
        four_days = local_noon_days_ago_utc(4)
        set_round_times(cd, r1, published_at=four_days)
        self.grade(r1, [gpart("q1.1", [res(pd, "全对")], answer_text="a", analysis_md="ok")], course=cd)
        rrow = self.db_round(r1, course=cd)
        self.assertIsNotNone(rrow["graded_at"])
        p_day0 = self.assert_point(pd, course=cd, state="已过", days_since_pass=0)
        if "days_since_activity" in p_day0:
            self.assertEqual(p_day0["days_since_activity"], 0)
        # Age graded_at to local 3 days ago; days_since_pass must track graded_at.
        three_days = local_noon_days_ago_utc(3)
        five_days = local_noon_days_ago_utc(5)
        set_round_times(cd, r1, published_at=five_days, graded_at=three_days)
        expect = expected_days_since(three_days)
        self.assertEqual(expect, 3)
        p_day3 = self.assert_point(pd, course=cd, state="已过", days_since_pass=expect)
        if "days_since_activity" in p_day3:
            self.assertEqual(p_day3["days_since_activity"], expect)
        if "last_activity_at" in p_day3:
            self.assertEqual(p_day3["last_activity_at"], three_days)

        # -- reverse publish / delete intervals -------------------------------
        ci = self.new_course("a08_interval")
        ia, ib = self.add_points([point_spec("轮间隔甲"), point_spec("轮间隔乙")], course=ci)
        d_r1 = self.draft(single_point_paper("A08 R1", ia, main=True, objective=False), course=ci)
        d_r2 = self.draft(simple_paper("A08 R2", [
            part("q1.1", [pt_ref(ia, main=True)], prompt="甲", answer="A", rubric="R"),
            part("q1.2", [pt_ref(ib, main=True)], prompt="乙", answer="B", rubric="R"),
        ]), course=ci)
        ri1, ri2 = norm_id(d_r1["round_id"]), norm_id(d_r2["round_id"])
        p_seq = self.publish(ri2, course=ci)   # seq 1
        self.assertEqual(p_seq["publish_seq"], 1)
        self.grade(ri2, [
            gpart("q1.1", [res(ia, "全对")], answer_text="a", analysis_md="ok"),
            gpart("q1.2", [res(ib, "粗心", ["计算"])], answer_text="b", analysis_md="slip"),
        ], course=ci)
        self.assert_point(ib, course=ci, state="待复测", slip_count=1, active_causes={"计算"},
                          rounds_since_activity=0)
        self.assert_point(ia, course=ci, state="已过", rounds_since_activity=0)
        p_seq2 = self.publish(ri1, course=ci)  # seq 2
        self.assertEqual(p_seq2["publish_seq"], 2)
        self.grade(ri1, [gpart("q1.1", [res(ia, "全对")], answer_text="a", analysis_md="ok")], course=ci)
        self.assert_point(ia, course=ci, state="已过", rounds_since_activity=0)
        self.assert_point(ib, course=ci, state="待复测", slip_count=1, active_causes={"计算"},
                          rounds_since_activity=1)

        # Pending round with seq 3 must not count until graded; deleting it changes nothing.
        r3_payload = single_point_paper("A08 R3", ia, main=True, objective=False)
        ri3, _, pub3 = self.draft_and_publish(r3_payload, course=ci)
        self.assertEqual(pub3["publish_seq"], 3)
        self.assert_point(ib, course=ci, rounds_since_activity=1)
        self.assert_point(ia, course=ci, rounds_since_activity=0)
        del_data = self.delete_round(ri3, course=ci)
        self.assertEqual(norm_id(del_data["deleted"]), ri3)
        self.assertNotIn(ri3, [r["id"] for r in self.db_rounds(course=ci)])
        self.assert_point(ib, course=ci, rounds_since_activity=1)
        self.assert_point(ia, course=ci, rounds_since_activity=0)
        # A draft round cannot affect interval either.
        self.draft(single_point_paper("A08 R4 草稿", ia, main=True, objective=False), course=ci)
        self.assert_point(ib, course=ci, rounds_since_activity=1)

        # -- queues, double reasons, mixed 未做 -------------------------------
        cq = self.new_course("a08_queue")
        pw, ps, pm1, pm2 = self.add_points([
            point_spec("核心客观考点", weight=3),
            point_spec("粗心已过考点", weight=2),
            point_spec("混合全对考点", weight=2),
            point_spec("混合未做考点", weight=2),
        ], course=cq)
        r1_payload = simple_paper("A08 队列轮1", [
            part("q1.1", [pt_ref(pw, main=True, objective=True)], prompt="核心客观", answer="W", rubric="R"),
            part("q1.2", [pt_ref(ps, main=True, objective=False)], prompt="生成全对", answer="S", rubric="R"),
            part("q1.3", [pt_ref(pm1, main=True, objective=False)], prompt="混合全对", answer="M1", rubric="R"),
            part("q1.4", [pt_ref(pm2, main=True, objective=False)], prompt="混合未做", answer="M2", rubric="R"),
        ])
        rq1, _, _ = self.draft_and_publish(r1_payload, course=cq)
        self.grade(rq1, [
            gpart("q1.1", [res(pw, "全对")], answer_text="w", analysis_md="ok"),
            gpart("q1.2", [res(ps, "全对")], answer_text="s", analysis_md="ok"),
            gpart("q1.3", [res(pm1, "全对")], answer_text="m1", analysis_md="ok"),
            gpart("q1.4", [res(pm2, "未做")], answer_text="", analysis_md="本问未作答。"),
        ], course=cq)
        p_w = self.assert_point(pw, course=cq, state="初步过", slip_count=0, active_causes=[])
        self.assertEqual(list(p_w.get("preliminary_reasons") or []), ["核心二验", "客观二验"])
        self.assert_point(ps, course=cq, state="已过", slip_count=0)
        self.assert_point(pm1, course=cq, state="已过", slip_count=0)
        self.assert_point(pm2, course=cq, state="未测", slip_count=0, active_causes=[])

        st1 = self.status(course=cq)
        w_item = find_queue_item(st1["queues"]["preliminary"], pw)
        self.assertIsNotNone(w_item, f"weight=3 objective point missing from preliminary: {st1['queues']}")
        self.assertEqual(list(w_item.get("preliminary_reasons") or []), ["核心二验", "客观二验"])
        self.assertIn(pm2, ids_of_queue(st1["queues"]["untested"]))
        self.assertNotIn(pm2, ids_of_queue(st1["queues"]["retest"]))
        self.assertNotIn(pm2, ids_of_queue(st1["queues"]["preliminary"]))
        self.assertEqual(st1["coverage"]["total"], 4)
        self.assertEqual(st1["coverage"]["passed"], 2)
        self.assertEqual(st1["coverage"]["by_weight"]["3"], {"passed": 0, "total": 1})
        self.assertEqual(st1["coverage"]["by_weight"]["2"], {"passed": 2, "total": 3})

        # Second round: S gets one 粗心 -> stays 已过, appears in passed_with_slip.
        rq2, _, _ = self.draft_and_publish(
            single_point_paper("A08 队列轮2", ps, main=True, objective=False), course=cq)
        self.grade(rq2, [gpart("q1.1", [res(ps, "粗心", ["计算"])],
                               answer_text="s2", analysis_md="计算失误")], course=cq)
        self.assert_point(ps, course=cq, state="已过", slip_count=1, active_causes={"计算"})
        st2 = self.status(course=cq)
        self.assertIn(ps, ids_of_queue(st2["queues"]["passed_with_slip"]))
        self.assertNotIn(ps, ids_of_queue(st2["queues"]["retest"]))
        self.assertNotIn(ps, ids_of_queue(st2["queues"]["preliminary"]))
        self.assertIn(pw, ids_of_queue(st2["queues"]["preliminary"]))
        self.assertIn(pm2, ids_of_queue(st2["queues"]["untested"]))
        self.assertNotIn(pm1, ids_of_queue(st2["queues"]["retest"]))
        self.assertNotIn(pm1, ids_of_queue(st2["queues"]["untested"]))
