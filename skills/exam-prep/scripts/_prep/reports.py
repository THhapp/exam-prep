"""exam-prep v0.4 模块化引擎·进度状态、人读层 Markdown 同步与导出命令。"""
import contextlib
import json
import os
import re
import sys
import tempfile
from pathlib import Path

from .derive import derive_all, point_view
from .render import (
    fmt_time,
    order_part_rows,
    render_mistakes_html,
    render_root_html,
    render_round_html,
    write_page,
)
from .store import (
    PageError,
    clue_view,
    course_dict,
    db_session,
    load_round_rows,
    open_db,
    parse_id,
    points_map,
    prep_paths,
    round_view,
)


def write_text_atomic(path, text):
    """UTF-8 同目录临时文件 + os.replace 原子写（失败清理临时文件，不吞异常）。"""
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=str(path.parent), prefix=".prep-tmp-", suffix=".md")
    try:
        with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as f:
            f.write(text)
        os.replace(tmp, str(path))
    except BaseException:
        with contextlib.suppress(OSError):
            os.unlink(tmp)
        raise


def _one_line(text):
    return re.sub(r"\s+", " ", re.sub("[\r\n\u2028\u2029]+", " ", "" if text is None else str(text))).strip()


def _md_cell(text):
    """表格单元格转义：单行化并先转义反斜杠再把 | 转义为 \\|，避免破坏 Markdown 表格结构。"""
    return _one_line(text).replace("\\", "\\\\").replace("|", "\\|")


_ATX_HEADING = re.compile(r"^( {0,3})(#{1,6})([ \t]+.*)$")
_FENCE_OPEN = re.compile(r"^ {0,3}(`{3,}|~{3,})")


def _shift_headings(md, delta=2):
    """将 Markdown 中的 ATX 标题整体降级 delta 级（上限 ######），跳过 fenced code block。"""
    out, fence = [], None
    for line in str(md).splitlines():
        if fence is not None:
            out.append(line)
            char, length = fence
            if re.match(r"^ {0,3}" + re.escape(char) + "{" + str(length) + r",}\s*$", line):
                fence = None
            continue
        m_open = _FENCE_OPEN.match(line)
        if m_open:
            run = m_open.group(1)
            fence = (run[0], len(run))
            out.append(line)
            continue
        m = _ATX_HEADING.match(line)
        if m:
            level = min(len(m.group(2)) + delta, 6)
            line = m.group(1) + "#" * level + m.group(3)
        out.append(line)
    return "\n".join(out)


PRELIM_REASON_LABELS = {"核心二验": "重点需再过一轮", "客观二验": "客观题需再验"}


def _point_state_label(d):
    if d["state"] == "已过":
        return "✅ 已过"
    prelim = [PRELIM_REASON_LABELS.get(r, r) for r in d["preliminary_reasons"]]
    notes = list(d["active_causes"]) + prelim
    return f"{d['state']}（{'、'.join(notes)}）" if notes else d["state"]


def render_points_md(conn):
    """生成 <课程_dir>/考点.md 文本：分章 4 列表（不含 criteria）。"""
    course = course_dict(conn)
    derived = derive_all(conn)
    lines = [f"# {_one_line(course['name'])} · 考点", ""]
    valid = [(pd, d) for pd, d in derived.values() if pd["status"] == "有效"]
    if not valid:
        if not derived:
            lines.append("（当前还没有考点，请让 Agent 根据课程材料整理考点；导入后本文件会自动更新。）")
        else:
            lines.append(f"（当前库内无有效考点；共有 {len(derived)} 个已停用或已拆分考点。）")
        return "\n".join(lines) + "\n"
    in_scope_all = [(pd, d) for pd, d in valid if pd["scope"] == "考内"]
    counts = {"已过": 0, "初步过": 0, "待复测": 0, "未测": 0}
    for pd, d in in_scope_all:
        counts[d["state"]] = counts.get(d["state"], 0) + 1
    stats = (f"> 考内总计 {len(in_scope_all)} · 已过 {counts['已过']} · 初步过 {counts['初步过']} · "
             f"待复测 {counts['待复测']} · 未测 {counts['未测']}")
    if course.get("exam_date"):
        stats += f" · 目标考试日：{course['exam_date']}"
    lines += [stats, ""]
    chapters = {}
    for pd, d in valid:
        chapters.setdefault(_one_line(pd["chapter"]), []).append((pd, d))
    for ch, items in chapters.items():
        in_scope = [(pd, d) for pd, d in items if pd["scope"] == "考内"]
        excluded = [(pd, d) for pd, d in items if pd["scope"] in ("不考", "了解")]
        passed = sum(1 for _, d in in_scope if d["state"] == "已过")
        lines += [f"## {ch}（已过 {passed} / 考内 {len(in_scope)}）", ""]
        if in_scope:
            lines += ["| 编号 | 考点 | 状态 | 权重 |", "| --- | --- | --- | --- |"]
            for pd, d in in_scope:
                code = _md_cell(pd["code"]) or "—"
                name = _md_cell(pd["name"])
                state = _md_cell(_point_state_label(d))
                lines.append(f"| {code} | {name} | {state} | {pd['weight']} |")
            lines.append("")
        if excluded:
            lines += ["**非考内条目**", "",
                      "| 编号 | 考点 | 范围 | 说明 |",
                      "| --- | --- | --- | --- |"]
            for pd, d in excluded:
                code = _md_cell(pd["code"]) or "—"
                name_cell = _md_cell(pd["name"]).replace("~", "\\~")
                name = f"~~{name_cell}~~"
                scope = _md_cell(pd["scope"])
                note = _md_cell(pd["scope_note"]) or "—"
                lines.append(f"| {code} | {name} | {scope} | {note} |")
            lines.append("")
    return "\n".join(lines).rstrip() + "\n"


def enrich_roadmap(conn, derived=None):
    """为 course roadmap 每项附加序号、短标签与当前进度。"""
    derived = derived if derived is not None else derive_all(conn)
    roadmap = course_dict(conn)["roadmap"]
    out = []
    for idx, item in enumerate(roadmap, 1):
        total = passed = preliminary = retest = untested = 0
        labels = []
        for pid in item.get("point_ids", []):
            entry = derived.get(pid)
            if entry is None:
                continue
            pd, d = entry
            if pd["status"] != "有效" or pd["scope"] != "考内":
                continue
            total += 1
            state = d["state"]
            if state == "已过":
                passed += 1
            elif state == "初步过":
                preliminary += 1
            elif state == "待复测":
                retest += 1
            elif state == "未测":
                untested += 1
            code = (pd["code"] or "").strip()
            labels.append(code if code else pd["name"])
        out.append({
            "index": idx,
            "label": f"R{idx}",
            "chapter": item.get("chapter", ""),
            "title": item.get("title", ""),
            "point_ids": list(item.get("point_ids", [])),
            "point_labels": labels,
            "focus": item.get("focus", ""),
            "progress": {"passed": passed, "preliminary": preliminary, "retest": retest,
                         "untested": untested, "total": total},
        })
    return out


def _roadmap_cleared(item):
    progress = item["progress"]
    return progress["total"] > 0 and progress["passed"] == progress["total"]


def _roadmap_progress_text(progress):
    total, passed = progress["total"], progress["passed"]
    if total > 0 and passed == total:
        return f"✅ {passed}/{total} 已过"
    parts = []
    if progress["retest"]:
        parts.append(f"{progress['retest']} 待复测")
    if progress["preliminary"]:
        parts.append(f"{progress['preliminary']} 初步过")
    if parts:
        return f"已过 {passed}/{total}（{' · '.join(parts)}）"
    if total > 0 and progress["untested"] == total:
        return f"已过 0/{total}（全部未测）"
    return f"已过 {passed}/{total}"


def render_outline_md(conn):
    """生成 <课程_dir>/备考纲要.md 文本：考情口径、轮次预安排表与待补疑点表。"""
    course = course_dict(conn)
    clues = [clue_view(r) for r in conn.execute("SELECT * FROM clues WHERE resolved = 0 ORDER BY id")]
    lines = [f"# {_one_line(course['name'])} · 备考纲要"]
    if course.get("exam_date"):
        lines += ["", f"> 目标考试日：{course['exam_date']}"]
    lines.append("")
    if course["exam_notes"].strip():
        lines += ["## 考情与口径", "", _shift_headings(course["exam_notes"].strip(), 2), ""]
    roadmap = enrich_roadmap(conn) if course["roadmap"] else []
    if roadmap:
        lines += ["## 轮次预安排", "",
                  "| 序 | 章节 | 轮次主题 | 目标考点 | 题型侧重 | 当前进度 |",
                  "| --- | --- | --- | --- | --- | --- |"]
        for item in roadmap:
            chapter = _md_cell(item["chapter"]) or "—"
            title = _md_cell(item["title"])
            targets = "、".join(_md_cell(lb) for lb in item["point_labels"])
            focus = _md_cell(item["focus"]) or "—"
            progress = _roadmap_progress_text(item["progress"])
            lines.append(f"| {item['label']} | {chapter} | {title} | {targets} | {focus} | {progress} |")
        lines.append("")
    if clues:
        lines += ["## 待补疑点", "",
                  "| 章节 | 疑点 | 来源 |",
                  "| --- | --- | --- |"]
        for c in clues:
            chapter = _md_cell(c["chapter"]) or "—"
            content = _md_cell(c["content"])
            source = _md_cell(c["source"]) or "—"
            lines.append(f"| {chapter} | {content} | {source} |")
        lines.append("")
    return "\n".join(lines).rstrip() + "\n"


def sync_points_md(conn, paths):
    write_text_atomic(paths["points_md"], render_points_md(conn))


def sync_outline_md(conn, paths):
    course = course_dict(conn)
    clues = conn.execute("SELECT 1 FROM clues WHERE resolved = 0 LIMIT 1").fetchone()
    has_content = bool(course["exam_notes"].strip() or course["roadmap"] or clues)
    target = paths["outline_md"]
    if not has_content and not Path(target).exists():
        return False
    write_text_atomic(target, render_outline_md(conn))
    return True


def refresh_root_if_exists(conn, paths):
    if not Path(paths["root_page"]).exists():
        return False
    write_page(paths["root_page"], render_root_html(conn, paths))
    return True


def post_commit_sync(conn, paths, action, committed_summary, *, points=False, outline=False, root=True,
                     no_retry_hint="不要重复提交"):
    """数据库提交后的派生文件同步：各目标独立尝试，任一失败不阻断其余；全部尝试后统一抛出 PageError。"""
    failures = []
    if points:
        try:
            sync_points_md(conn, paths)
        except (OSError, ValueError) as exc:
            failures.append(("考点.md", str(exc)))
    if outline:
        try:
            sync_outline_md(conn, paths)
        except (OSError, ValueError) as exc:
            failures.append(("备考纲要.md", str(exc)))
    if root:
        try:
            refresh_root_if_exists(conn, paths)
        except (OSError, ValueError) as exc:
            failures.append(("练习.html", str(exc)))
    if failures:
        detail = "；".join(f"{name}：{msg}" for name, msg in failures)
        raise PageError(f"{action} 数据库已提交（{committed_summary}），但派生文件同步失败（{detail}）；"
                        f"请解除占用后运行 `prep sync` 重建派生文件，{no_retry_hint}")


def cmd_sync(args):
    """只读 DB，按库内状态重建全部派生文件：考点.md / 备考纲要.md / 根页，可选全部已批改历史视图。"""
    with db_session(args.dir) as (conn, paths):
        has_valid = conn.execute("SELECT 1 FROM points WHERE status = '有效' LIMIT 1").fetchone() is not None
        points_synced = False
        if has_valid or Path(paths["points_md"]).exists():
            sync_points_md(conn, paths)
            points_synced = True
        outline_synced = sync_outline_md(conn, paths)
        write_page(paths["root_page"], render_root_html(conn, paths))
        rebuilt_views = []
        if getattr(args, "all_views", False):
            for row in conn.execute("SELECT id FROM rounds WHERE state = '已批改' ORDER BY id").fetchall():
                rid = row["id"]
                write_page(paths["views"] / f"r{rid}.html", render_round_html(conn, paths, rid))
                rebuilt_views.append(rid)
    print(json.dumps({"root_page": "练习.html", "points_md": points_synced, "outline_md": outline_synced,
                      "views": rebuilt_views}, ensure_ascii=False))
    return 0


def cmd_status(args):
    paths = prep_paths(args.dir)
    if not paths["db"].is_file():
        if args.json:
            print(json.dumps({"initialized": False, "next": "prep init --name <课程名>"}, ensure_ascii=False))
        else:
            print("尚未建库（未找到 _agent/prep/prep.db）。默认先核对材料与考试范围，获确认或明确授权后再初始化。")
        return 0
    conn, paths = open_db(args.dir)
    course = course_dict(conn)
    derived = derive_all(conn)
    all_roadmap = enrich_roadmap(conn, derived)
    if args.chapter is not None:
        enriched_roadmap = [
            item for item in all_roadmap
            if item["chapter"] == args.chapter
            or any(pid in derived and derived[pid][0]["chapter"] == args.chapter
                   for pid in item["point_ids"])]
    else:
        enriched_roadmap = all_roadmap
    has_study_plan_file = paths["study_plan_md"].is_file()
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
                      "preferences": course["preferences"], "has_roadmap": bool(all_roadmap)},
           "roadmap": enriched_roadmap, "has_study_plan_file": has_study_plan_file,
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
    lines.append("已过 / 考内：" + ratio_txt + "　" + "　".join(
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
    if enriched_roadmap:
        cleared = sum(1 for item in enriched_roadmap if _roadmap_cleared(item))
        roadmap_line = f"轮次纲要：共 {len(enriched_roadmap)} 轮（已清 {cleared} 轮）"
        nxt = next((item for item in enriched_roadmap if not _roadmap_cleared(item)), None)
        if nxt is not None:
            prog = nxt["progress"]
            chapter = nxt["chapter"].strip()
            head = f"{nxt['label']} {chapter} · {nxt['title']}" if chapter else f"{nxt['label']} {nxt['title']}"
            roadmap_line += f"；下一未清：{head}（{prog['passed']}/{prog['total']}）"
        lines.append(roadmap_line)
    if has_study_plan_file:
        lines.append("按天计划：复习计划.md（已建立）")
    print("\n".join(lines))
    return 0


def _norm_path(p):
    resolved = os.path.realpath(os.path.abspath(str(p)))
    low = resolved.lower()
    if low.startswith("\\\\?\\unc\\"):
        resolved = "\\\\" + resolved[8:]
    elif low.startswith("\\\\?\\"):
        resolved = resolved[4:]
    return os.path.normcase(resolved)


def _is_drive_part(part):
    return len(part) == 2 and part[0].isalpha() and part[1] == ":"


def guard_out_path(course_root, out_arg):
    raw_out = str(out_arg)
    raw_slash = raw_out.replace("\\", "/")
    if raw_slash.startswith("//?/") or raw_slash.startswith("//./"):
        raise ValueError(f"--out 目标 {out_arg} 使用设备/扩展路径前缀，属于受保护路径边界限制，已拒绝")
    for idx, part in enumerate(raw_slash.split("/")):
        if not part:
            continue
        drive = _is_drive_part(part)
        if ":" in part and not (idx == 0 and drive):
            raise ValueError(f"--out 目标 {out_arg} 含盘符/备用数据流写法，属于受保护路径边界限制，已拒绝")
        if part not in (".", "..") and not drive and (part.endswith(".") or part != part.rstrip()):
            raise ValueError(f"--out 目标 {out_arg} 含 Windows 尾点/尾空白组件，属于受保护路径边界限制，已拒绝")

    target = Path(out_arg)
    if not target.is_absolute():
        target = Path.cwd() / target
    norm_root = _norm_path(course_root)
    norm_target = _norm_path(target)
    protected_hit = False
    try:
        same_tree = os.path.commonpath([norm_root, norm_target]) == norm_root
    except ValueError:
        same_tree = False
    if same_tree:
        rel_parts = [p.lower() for p in Path(os.path.relpath(norm_target, norm_root)).parts]
        if rel_parts and (
            rel_parts[0] == "raw"
            or rel_parts in (["练习.html"], ["考点.md"], ["备考纲要.md"], ["复习计划.md"])
            or (len(rel_parts) >= 3 and rel_parts[:2] == ["_agent", "prep"]
                and (rel_parts[2] in ("assets", "views") or rel_parts[2].startswith("prep.db")))
        ):
            protected_hit = True

    root = Path(course_root)
    prep_dir = root / "_agent" / "prep"
    protected_files = [
        root / "练习.html", root / "考点.md", root / "备考纲要.md", root / "复习计划.md",
        prep_dir / "prep.db", prep_dir / "prep.db-wal", prep_dir / "prep.db-shm", prep_dir / "prep.db-journal",
    ]
    if not protected_hit and target.exists():
        for p in protected_files:
            if p.exists():
                try:
                    if os.path.samefile(target, p):
                        protected_hit = True
                        break
                except OSError:
                    pass
    if not protected_hit and target.exists():
        try:
            st = os.stat(target)
        except OSError:
            st = None
        if st is not None and st.st_nlink > 1:
            t_id = (st.st_dev, st.st_ino)
            for protected_dir in (root / "raw", prep_dir / "assets", prep_dir / "views"):
                if protected_hit or not protected_dir.exists():
                    continue
                for dirpath, _dirnames, filenames in os.walk(str(protected_dir)):
                    for fname in filenames:
                        fp = os.path.join(dirpath, fname)
                        try:
                            if os.path.samefile(target, fp):
                                protected_hit = True
                                break
                            fst = os.stat(fp)
                            if (fst.st_dev, fst.st_ino) == t_id:
                                protected_hit = True
                                break
                        except OSError:
                            continue
                    if protected_hit:
                        break
    cur = target.parent
    while not cur.exists() and cur.parent != cur:
        cur = cur.parent
    if cur.exists():
        protected_dirs = [root / "raw", prep_dir / "assets", prep_dir / "views"]
        chain = []
        while True:
            chain.append(cur)
            if cur.parent == cur:
                break
            cur = cur.parent
        for d in protected_dirs:
            if not d.exists():
                continue
            for anc in chain:
                try:
                    if os.path.samefile(anc, d):
                        protected_hit = True
                        break
                except OSError:
                    pass
            if protected_hit:
                break

    if protected_hit:
        raise ValueError(f"--out 目标 {out_arg} 指向受保护路径（raw/、练习.html、考点.md、备考纲要.md、"
                         "复习计划.md、prep.db、assets/、views/），已拒绝")
    return target.resolve()


def output_text(text, out_arg, paths):
    if out_arg:
        target = guard_out_path(paths["root"], out_arg)
        write_text_atomic(target, text)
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
    if sample["answer_text"].strip():
        answer_shown = sample["answer_text"]
    elif sample["answer_refs"]:
        answer_shown = "（见答卷附件）"
    else:
        answer_shown = "（本问没有作答记录）"
    lines = ["**你的作答**", "", answer_shown, ""]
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
    lines += [eff_a if eff_a.strip() else "（本问未附标准答案）", ""]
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
             f"> 批改时间：{fmt_time(row['graded_at'])}", ""]
    for qi, q in enumerate(paper.get("questions", []), 1):
        lines.append(f"## 第 {qi} 题" + (f"：{q['title']}" if q.get("title") else ""))
        lines.append("")
        if q.get("stem"):
            lines += [q["stem"], ""]
        if q.get("images"):
            lines += [f"> 本题含 {len(q['images'])} 张题图（文本导出不含图片，请查看对应轮次网页或原始附件）。", ""]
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
        lines += ["（本次筛选没有找到错题。）", ""]
    for it in items:
        r, q, part, rows = it["round"], it["question"], it["part"], it["rows"]
        title = f"## 第 {r['id']} 轮 · 第 {it['qi']} 题" + (f"：{q['title']}" if q.get("title") else "") + f" · 第 {it['part_index']} 问"
        lines += [title, ""]
        if q.get("stem"):
            lines += [q["stem"], ""]
        if q.get("images"):
            lines += [f"> 本题含 {len(q['images'])} 张题图（文本导出不含图片，请查看对应轮次网页或原始附件）。", ""]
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
    elif kind == "outline":
        text = render_outline_md(conn)
    elif kind == "feedback":
        if not args.round:
            raise ValueError("export feedback 必须提供 --round <id>")
        text = build_feedback_md(conn, parse_id(args.round, "轮次 ID"))
    else:
        items = collect_mistakes(conn, args.all)
        text = build_mistakes_md(conn, items)
    return output_text(text, args.out, paths)
