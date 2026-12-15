"""exam-prep v0.3 模块化引擎·进度状态与导出命令。"""
import json
import sys
from pathlib import Path

from .derive import derive_all, point_view
from .render import fmt_time, order_part_rows, render_mistakes_html, write_page
from .store import (
    clue_view,
    course_dict,
    load_round_rows,
    open_db,
    parse_id,
    points_map,
    prep_paths,
    round_view,
)


def cmd_status(args):
    paths = prep_paths(args.dir)
    if not paths["db"].is_file():
        if args.json:
            print(json.dumps({"initialized": False, "next": "prep init --name <课程名>"}, ensure_ascii=False))
        else:
            print("未初始化：未找到 _agent/prep/prep.db。下一步：prep init --name <课程名>")
        return 0
    conn, paths = open_db(args.dir)
    course = course_dict(conn)
    derived = derive_all(conn)
    active = conn.execute("SELECT * FROM rounds WHERE state = '待批改' LIMIT 1").fetchone()
    drafts = [round_view(r) for r in conn.execute("SELECT * FROM rounds WHERE state = '草稿' ORDER BY id")]
    clues = [clue_view(r) for r in conn.execute("SELECT * FROM clues WHERE resolved = 0 ORDER BY id")]
    if args.chapter is not None:
        clues = [c for c in clues if c["chapter"] == args.chapter or (
            c["point_id"] in derived and derived[c["point_id"]][0]["chapter"] == args.chapter)]
    pts = [(pd, d) for pd, d in derived.values() if args.chapter is None or pd["chapter"] == args.chapter]
    active_pts = [(pd, d) for pd, d in pts if pd["status"] == "有效" and pd["scope"] == "考内"]
    total = len(active_pts)
    passed = sum(1 for _, d in active_pts if d["state"] == "已过")
    by_weight = {str(w): {"passed": 0, "total": 0} for w in (3, 2, 1)}
    by_ch = {}
    for pd, d in active_pts:
        w = by_weight[str(pd["weight"])]
        w["total"] += 1
        entry = by_ch.setdefault(pd["chapter"], {"chapter": pd["chapter"], "passed": 0, "total": 0})
        entry["total"] += 1
        if d["state"] == "已过":
            w["passed"] += 1
            entry["passed"] += 1
    coverage = {"passed": passed, "total": total, "ratio": (passed / total) if total else None,
                "by_weight": by_weight, "by_chapter": list(by_ch.values())}
    buckets = {"retest": [], "preliminary": [], "untested": [], "passed_with_slip": []}
    passed_points = []
    for pd, d in active_pts:
        item = point_view(pd, d)
        if d["state"] == "待复测":
            buckets["retest"].append(item)
        elif d["state"] == "初步过":
            buckets["preliminary"].append(item)
        elif d["state"] == "未测":
            buckets["untested"].append(item)
        elif d["state"] == "已过":
            passed_points.append(item)
            if d["slip_count"] == 1:
                buckets["passed_with_slip"].append(item)

    def sort_key(it):
        seq = it["last_activity_seq"]
        return (-it["weight"], -it["rounds_since_activity"], (seq is not None, seq or 0), it["id"])

    for key in buckets:
        buckets[key].sort(key=sort_key)
    passed_points.sort(key=lambda it: it["id"])
    out = {"initialized": True, "reminder": "默认高标准闭卷验收（不主动提议放弃或降难）",
           "course": {"name": course["name"], "exam_date": course["exam_date"], "exam_notes": course["exam_notes"],
                      "preferences": course["preferences"], "has_plan": bool(course["plan_md"].strip())},
           "coverage": coverage, "queues": buckets, "passed_points": passed_points, "open_clues": clues,
           "active_round": round_view(active) if active is not None else None, "draft_rounds": drafts}
    if args.json:
        print(json.dumps(out, ensure_ascii=False))
        return 0
    lines = [f"【{course['name']}】 考试日期：{course['exam_date'] or '未设置'}　默认高标准闭卷验收（不主动提议放弃或降难）"]
    if course["preferences"]:
        lines.append("偏好：" + "；".join(course["preferences"]))
    notes = " ".join(course["exam_notes"].split())
    if notes:
        lines.append("考情：" + (notes[:100] + "…" if len(notes) > 100 else notes))
    ratio_txt = f"{passed}/{total}（{passed / total:.0%}）" if total else "0/0"
    lines.append("覆盖：" + ratio_txt + "　" + "　".join(
        f"权重{w} {by_weight[str(w)]['passed']}/{by_weight[str(w)]['total']}" for w in (3, 2, 1)))
    for ch in coverage["by_chapter"]:
        lines.append(f"  {ch['chapter']}：{ch['passed']}/{ch['total']}")
    labels = (("待复测", "retest"), ("初步过", "preliminary"), ("未测", "untested"), ("已过含粗心", "passed_with_slip"))
    for label, key in labels:
        items = buckets[key]
        shown = "；".join(f"p{it['id']} {it['name']}({it['state']})" for it in items[:5]) or "无"
        lines.append(f"{label}（{len(items)}）：{shown}")
        if len(items) > 5:
            lines.append(f"  … 另有 {len(items) - 5} 项（执行 status --json 查看全量）")
    lines.append(f"未关闭线索（{len(clues)}）：" + ("；".join(f"c{c['id']} {c['content']}" for c in clues[:5]) or "无"))
    if len(clues) > 5:
        lines.append(f"  … 另有 {len(clues) - 5} 项（执行 status --json 查看全量）")
    lines.append("活跃轮：" + (f"第 {active['id']} 轮：{active['title']}（待批改）" if active is not None else "无"))
    lines.append("草稿轮：" + ("、".join(f"r{d['id']} {d['title']}" for d in drafts) or "无"))
    print("\n".join(lines))
    return 0


def guard_out_path(course_root, out_arg):
    target = Path(out_arg)
    if not target.is_absolute():
        target = Path.cwd() / target
    target = target.resolve()
    root = Path(course_root).resolve()
    try:
        rel = target.relative_to(root)
    except ValueError:
        rel = None
    if rel is not None:
        parts = [p.lower() for p in rel.parts]
        forbidden = (
            (bool(parts) and parts[0] == "raw")
            or parts == ["练习.html"]
            or parts == ["_agent", "prep", "prep.db"]
            or (len(parts) >= 3 and parts[:2] == ["_agent", "prep"] and parts[2] in ("assets", "views"))
        )
        if forbidden:
            raise ValueError(f"--out 目标 {out_arg} 指向受保护路径（raw/、练习.html、prep.db、assets/、views/），已拒绝")
    return target


def output_text(text, out_arg, paths):
    if out_arg:
        target = guard_out_path(paths["root"], out_arg)
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(text, encoding="utf-8")
        print(json.dumps({"out": str(target), "chars": len(text)}, ensure_ascii=False))
    else:
        sys.stdout.write(text if text.endswith("\n") else text + "\n")
    return 0


def build_points_md(conn):
    course = course_dict(conn)
    derived = derive_all(conn)
    lines = [f"# {course['name']} · 考点清单", ""]
    chapters = {}
    for pd, d in derived.values():
        chapters.setdefault(pd["chapter"], []).append((pd, d))
    for ch, items in chapters.items():
        lines += [f"## {ch}", ""]
        for pd, d in items:
            code = f" {pd['code']}" if pd["code"] else ""
            lines.append(f"- **p{pd['id']}{code} {pd['name']}** ｜状态：{pd['status']}｜范围：{pd['scope']}｜"
                         f"权重：{pd['weight']}｜掌握：{d['state']}")
            lines.append(f"  - 验收标准：{pd['criteria'] or '（未填写）'}")
            if pd["source"]:
                lines.append(f"  - 来源：{pd['source']}")
            if pd["scope_note"]:
                lines.append(f"  - 说明：{pd['scope_note']}")
        lines.append("")
    return "\n".join(lines).rstrip() + "\n"


def part_feedback_lines(pmap, part, rows):
    sample = rows[0]
    lines = ["**你的作答**", "", sample["answer_text"] or "（无文字作答）", ""]
    if sample["answer_refs"]:
        lines += ["答卷附件：" + "、".join(sample["answer_refs"]), ""]
    lines += ["**判定**", ""]
    for r in rows:
        name = pmap.get(r["point_id"], {}).get("name", f"p{r['point_id']}")
        role = "主测" if r["is_main"] else "辅测"
        causes = ("｜错因：" + "、".join(r["causes"])) if r["causes"] else ""
        lines.append(f"- {name}（{role}）：{r['result']}{causes}")
    lines.append("")
    corr = part.get("correction") or {}
    eff_a = corr.get("answer", part.get("answer", ""))
    eff_r = corr.get("rubric", part.get("rubric", ""))
    lines += ["**标准答案**", ""]
    if corr.get("erratum"):
        lines += [f"> 勘误：{corr['erratum']}", ""]
    lines += [eff_a or "（无）", ""]
    if eff_r.strip():
        lines += [f"**采分点**：{eff_r}", ""]
    lines += ["**解析**", "", sample["analysis_md"], ""]
    return lines


def build_feedback_md(conn, rid):
    course = course_dict(conn)
    row = conn.execute("SELECT * FROM rounds WHERE id = ?", (rid,)).fetchone()
    if row is None:
        raise ValueError(f"轮次 r{rid} 不存在")
    if row["state"] != "已批改":
        raise ValueError(f"轮次 r{rid} 状态为 {row['state']}，仅已批改轮可导出 feedback")
    paper = json.loads(row["paper_json"])
    rows_by_part = load_round_rows(conn, rid)
    pmap = points_map(conn)
    lines = [f"# {course['name']} · 第 {rid} 轮：{row['title']}", "",
             f"> 批改时间：{fmt_time(row['graded_at'])}｜发布序 #{row['publish_seq']}", ""]
    for qi, q in enumerate(paper.get("questions", []), 1):
        lines.append(f"## 第 {qi} 题" + (f"：{q['title']}" if q.get("title") else ""))
        lines.append("")
        if q.get("stem"):
            lines += [q["stem"], ""]
        for pi, part in enumerate(q.get("parts", []), 1):
            lines += [f"### ({pi})", ""]
            if part.get("prompt"):
                lines += [part["prompt"], ""]
            rows = order_part_rows(part, rows_by_part.get(part["key"], []))
            if rows:
                lines += part_feedback_lines(pmap, part, rows)
    return "\n".join(lines).rstrip() + "\n"


def collect_mistakes(conn, include_all):
    derived = derive_all(conn)
    out = []
    for r in conn.execute("SELECT * FROM rounds WHERE state = '已批改' ORDER BY publish_seq DESC"):
        paper = json.loads(r["paper_json"])
        rows_by_part = load_round_rows(conn, r["id"])
        for qi, q in enumerate(paper.get("questions", []), 1):
            for part_index, part in enumerate(q.get("parts", []), 1):
                rows = order_part_rows(part, rows_by_part.get(part["key"], []))
                if not any(x["result"] in ("有错", "粗心") for x in rows):
                    continue
                if not include_all:
                    unresolved = False
                    for x in rows:
                        d = derived.get(x["point_id"], (None, None))[1]
                        if d and (d["state"] != "已过" or d["active_causes"] or d["slip_count"] > 0):
                            unresolved = True
                            break
                    if not unresolved:
                        continue
                out.append({"round": dict(r), "qi": qi, "question": q, "part": part, "rows": rows,
                            "part_index": part_index})
    return out


def build_mistakes_md(conn, items):
    course = course_dict(conn)
    pmap = points_map(conn)
    lines = [f"# {course['name']} · 错题汇总", ""]
    if not items:
        lines += ["（当前没有未消缺口或活跃粗心的错题）", ""]
    for it in items:
        r, q, part, rows = it["round"], it["question"], it["part"], it["rows"]
        title = f"## 第 {r['id']} 轮 · 第 {it['qi']} 题" + (f"：{q['title']}" if q.get("title") else "") + f" · 小问 {part['key']}"
        lines += [title, ""]
        if q.get("stem"):
            lines += [q["stem"], ""]
        if part.get("prompt"):
            lines += [part["prompt"], ""]
        lines += part_feedback_lines(pmap, part, rows)
    return "\n".join(lines).rstrip() + "\n"


def cmd_export(args):
    kind = args.export_kind
    if kind == "mistakes" and args.html and args.out:
        raise ValueError("export mistakes 的 --html 与 --out 互斥")
    if kind == "mistakes" and args.html:
        conn, paths = open_db(args.dir)
        items = collect_mistakes(conn, args.all)
        write_page(paths["views"] / "mistakes.html", render_mistakes_html(conn, paths, items))
        print(json.dumps({"html": "_agent/prep/views/mistakes.html", "count": len(items)}, ensure_ascii=False))
        return 0
    conn, paths = open_db(args.dir)
    if kind == "points":
        text = build_points_md(conn)
    elif kind == "plan":
        text = course_dict(conn)["plan_md"]
    elif kind == "feedback":
        if not args.round:
            raise ValueError("export feedback 必须提供 --round <id>")
        text = build_feedback_md(conn, parse_id(args.round, "轮次 ID"))
    else:
        items = collect_mistakes(conn, args.all)
        text = build_mistakes_md(conn, items)
    return output_text(text, args.out, paths)
