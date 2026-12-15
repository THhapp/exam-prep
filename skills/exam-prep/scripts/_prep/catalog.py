"""exam-prep v0.4 模块化引擎·课程、考点与线索命令。"""
import json
import sqlite3

from .derive import derive_all, last_error_for, point_view, recent_questions_for
from .render import render_root_html, write_page
from .reports import post_commit_sync
from .store import (
    DDL,
    SCOPES,
    PageError,
    active_round_refs,
    as_choice,
    as_text,
    as_weight,
    check_control_chars,
    clue_view,
    course_dict,
    db_session,
    now_utc,
    open_db,
    paper_point_refs,
    parse_exam_date,
    parse_id,
    parse_id_list,
    point_has_published_history,
    prep_paths,
    prune_points_from_roadmap,
    read_payload,
    reject_unknown,
    replace_point_in_roadmap,
    scan_math_warnings,
    validate_roadmap,
    write_tx,
)


def init_course(args):
    paths = prep_paths(args.dir)
    if paths["db"].exists():
        raise ValueError(f"库已存在：{paths['db']}，拒绝覆盖")
    name = as_text(args.name, "--name", required=True)
    check_control_chars(name, "name")
    exam_date = parse_exam_date(args.exam_date, "--exam-date") if args.exam_date is not None else None
    paths["assets"].mkdir(parents=True, exist_ok=True)
    paths["views"].mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(str(paths["db"]))
    conn.row_factory = sqlite3.Row
    page = None
    try:
        conn.executescript(DDL)
        conn.execute("PRAGMA user_version = 4")
        conn.execute("INSERT INTO course(id, name, exam_date, updated_at) VALUES (1, ?, ?, ?)",
                     (name, exam_date, now_utc()))
        conn.commit()
        try:
            page = render_root_html(conn, paths)
        except (OSError, ValueError) as exc:
            raise PageError(
                f"课程库已创建，但练习页生成失败（{exc}）。修复后请执行 `prep round show --html` "
                "重建根页，不要重复运行 init。"
            ) from None
    finally:
        conn.close()
    try:
        write_page(paths["root_page"], page)
    except (OSError, ValueError) as exc:
        raise PageError(
            f"课程库已创建，但练习页写入失败（{exc}）。修复后请执行 `prep round show --html` "
            "重建根页，不要重复运行 init。"
        ) from None
    print(json.dumps({"ok": True, "db": "_agent/prep/prep.db",
                      "course": {"name": name, "exam_date": exam_date}}, ensure_ascii=False))
    return 0


def cmd_course_show(args):
    conn, _ = open_db(args.dir)
    data = course_dict(conn)
    if args.json:
        print(json.dumps({"course": data}, ensure_ascii=False))
    else:
        prefs = "；".join(data["preferences"]) or "（无）"
        print(f"课程：{data['name']}　考试日期：{data['exam_date'] or '未设置'}")
        print(f"偏好：{prefs}")
        print(f"考情：{data['exam_notes'] or '（无）'}")
        roadmap = data["roadmap"]
        if roadmap:
            print("轮次纲要：")
            for i, item in enumerate(roadmap, 1):
                print(f"R{i} [{item['chapter']}] {item['title']}（{len(item['point_ids'])} 点）— {item['focus']}")
        else:
            print("轮次纲要：\n（无）")
    return 0


def cmd_course_set(args):
    payload = read_payload(args)
    reject_unknown(payload, ("name", "exam_date", "exam_notes", "roadmap", "preferences"), "course set")
    warnings = []
    with db_session(args.dir) as (conn, paths):
        with write_tx(conn):
            current = course_dict(conn)
            updates = {}
            if "name" in payload:
                updates["name"] = as_text(payload["name"], "name", required=True)
            if "exam_date" in payload:
                v = payload["exam_date"]
                updates["exam_date"] = None if v in (None, "") else parse_exam_date(as_text(v, "exam_date"), "exam_date")
            if "exam_notes" in payload:
                v = payload["exam_notes"]
                updates["exam_notes"] = "" if v is None else as_text(v, "exam_notes")
            for field in ("name", "exam_notes"):
                if field in updates:
                    scan_math_warnings(updates[field], field, warnings)
            if "roadmap" in payload:
                norm = validate_roadmap(conn, payload["roadmap"], warnings)
                updates["roadmap_json"] = json.dumps(norm, ensure_ascii=False)
            if "preferences" in payload:
                v = payload["preferences"]
                cur_txt = json.dumps(current["preferences"], ensure_ascii=False)
                if not isinstance(v, list):
                    raise ValueError(f"preferences 必须为字符串数组；当前偏好：{cur_txt}")
                bad = f"preferences 最多 8 条，收到 {len(v)} 条" if len(v) > 8 else None
                for i, item in enumerate(v):
                    if bad:
                        break
                    if not isinstance(item, str) or not item.strip():
                        bad = f"preferences[{i}] 必须为非空字符串"
                    elif len(item) > 60:
                        bad = f"preferences[{i}] 超过 60 字"
                    else:
                        scan_math_warnings(item, f"preferences[{i}]", warnings)
                if bad:
                    raise ValueError(f"{bad}；当前偏好：{cur_txt}")
                updates["preferences_json"] = json.dumps(v, ensure_ascii=False)
            if not updates:
                raise ValueError("course set 未提供任何可更新字段")
            updates["updated_at"] = now_utc()
            cols = ", ".join(f"{k} = ?" for k in updates)
            sqlite3_vals = list(updates.values())
            conn.execute(f"UPDATE course SET {cols} WHERE id = 1", sqlite3_vals)
            points_meta_changed = (
                ("name" in updates and updates["name"] != current["name"])
                or ("exam_date" in updates and updates["exam_date"] != current["exam_date"]))
            has_valid_points = conn.execute("SELECT 1 FROM points WHERE status = '有效' LIMIT 1").fetchone() is not None
            summary_fields = ", ".join("roadmap" if k == "roadmap_json" else k for k in updates if k != "updated_at")
            summary = f"课程已更新（字段：{summary_fields}）"
            outline_changed = any(k in updates for k in ("name", "exam_date", "exam_notes", "roadmap_json"))
        post_commit_sync(conn, paths, "course set", summary,
                         points=points_meta_changed and (paths["points_md"].exists() or has_valid_points),
                         outline=outline_changed, root=points_meta_changed, no_retry_hint="不要重复提交")
        result = {"course": course_dict(conn)}
    if warnings:
        result["warnings"] = warnings
    print(json.dumps(result, ensure_ascii=False))
    return 0


POINT_FIELDS = ("chapter", "code", "name", "criteria", "scope", "weight", "scope_note", "source")
TEXT_POINT_FIELDS = ("chapter", "code", "name", "criteria", "scope_note", "source")
POINT_IMPORT_FIELDS = POINT_FIELDS
POINT_UPDATE_FIELDS = POINT_FIELDS + ("status",)
POINT_IMPORT_DEFAULTS = {"code": "", "criteria": "", "scope": "考内", "weight": 2, "scope_note": "", "source": ""}


def _point_fields(item, where, defaults=None, required=()):
    for req in required:
        if req not in item:
            raise ValueError(f"{where} 缺少必填字段 {req}")
    defaults = defaults or {}
    out = {}
    for field in POINT_FIELDS:
        if field in item:
            val = item[field]
            if field == "scope":
                out[field] = as_choice(val, SCOPES, f"{where}.scope")
            elif field == "weight":
                out[field] = as_weight(val, f"{where}.weight")
            else:
                out[field] = as_text(val, f"{where}.{field}", required=field in ("chapter", "name"))
        elif field in defaults:
            out[field] = defaults[field]
    return out


def _scan_point_warnings(row, where, warnings, only=None):
    for field in TEXT_POINT_FIELDS:
        if field in row and (only is None or field in only):
            scan_math_warnings(row[field], f"{where}.{field}", warnings)


def cmd_point_import(args):
    data = read_payload(args)
    if not isinstance(data, list) or not data:
        raise ValueError("point import 输入必须为非空 JSON 数组")
    now = now_utc()
    rows, ids, warnings = [], [], []
    for i, item in enumerate(data):
        where = f"[{i}]"
        reject_unknown(item, POINT_IMPORT_FIELDS, where)
        row = _point_fields(item, where, POINT_IMPORT_DEFAULTS, required=("chapter", "name"))
        _scan_point_warnings(row, where, warnings)
        rows.append(row)
    with db_session(args.dir) as (conn, paths):
        with write_tx(conn):
            for row in rows:
                cur = conn.execute(
                    "INSERT INTO points(chapter, code, name, criteria, scope, weight, scope_note, source, status, created_at) "
                    "VALUES (?, ?, ?, ?, ?, ?, ?, ?, '有效', ?)",
                    (row["chapter"], row["code"], row["name"], row["criteria"], row["scope"], row["weight"],
                     row["scope_note"], row["source"], now))
                ids.append(cur.lastrowid)
            summary = (f"已导入 {len(ids)} 个考点（p{ids[0]}..p{ids[-1]}）" if len(ids) > 1
                       else f"已导入考点 p{ids[0]}")
        post_commit_sync(conn, paths, "point import", summary, points=True, root=True,
                         no_retry_hint="不要重复执行 point import（可用 `prep point list` 核对已提交 ID）")
    print(json.dumps({"imported": ids, "warnings": warnings}, ensure_ascii=False))
    return 0


def point_detail(conn, pid):
    return {"recent_questions": recent_questions_for(conn, pid), "last_error": last_error_for(conn, pid)}


def cmd_point_list(args):
    conn, _ = open_db(args.dir)
    derived = derive_all(conn)
    wanted_ids = parse_id_list(args.ids, "--ids") if args.ids else None
    if wanted_ids:
        missing = [i for i in wanted_ids if i not in derived]
        if missing:
            raise ValueError(f"--ids 含不存在的考点：{', '.join('p' + str(i) for i in missing)}")
    items = []
    for pid, (pd, d) in derived.items():
        if wanted_ids is not None and pid not in wanted_ids:
            continue
        if args.chapter is not None and pd["chapter"] != args.chapter:
            continue
        if args.state is not None and d["state"] != args.state:
            continue
        item = point_view(pd, d)
        if args.detail:
            item.update(point_detail(conn, pid))
        items.append(item)
    if args.json:
        print(json.dumps({"points": items}, ensure_ascii=False))
    else:
        if not items:
            print("（无匹配考点）")
        for it in items:
            print(f"p{it['id']} [{it['chapter']}{(' ' + it['code']) if it['code'] else ''}] {it['name']} "
                  f"｜{it['state']}｜权重{it['weight']}｜{it['scope']}｜{it['status']}"
                  + (f"｜错因：{','.join(it['active_causes'])}" if it["active_causes"] else ""))
            if args.detail:
                print(f"    criteria: {it['criteria'] or '（未填写）'}")
                if it["source"]:
                    print(f"    source: {it['source']}")
                recent = it["recent_questions"]
                if recent:
                    print("    recent_questions:")
                    for rq in recent:
                        label = rq["question_title"] or rq["question_key"] or f"第{rq['question_index']}题"
                        summary = rq["prompt"] or rq["stem_summary"]
                        print(f"      r{rq['round_id']} {rq['part_key']} {label}：{summary}")
                else:
                    print("    recent_questions: （无）")
                if it["last_error"]:
                    print(f"    last_error: r{it['last_error']['round_id']} {it['last_error']['part_key']} "
                          f"{it['last_error']['result']} {it['last_error']['analysis_md']}")
    return 0


def cmd_point_update(args):
    data = read_payload(args)
    if not isinstance(data, list) or not data:
        raise ValueError("point update 输入必须为非空 JSON 数组")
    warnings = []
    with db_session(args.dir) as (conn, paths):
        with write_tx(conn):
            derived_before = derive_all(conn)
            refs = active_round_refs(conn)
            seen, plans = set(), []
            for i, item in enumerate(data):
                where = f"[{i}]"
                if not isinstance(item, dict):
                    raise ValueError(f"{where} 必须为 JSON 对象")
                if "id" not in item:
                    raise ValueError(f"{where} 缺少必填字段 id")
                pid = parse_id(item["id"], f"{where}.id")
                if pid in seen:
                    raise ValueError(f"{where}.id 重复：{pid}")
                seen.add(pid)
                if pid not in derived_before:
                    raise ValueError(f"{where}.id 考点 p{pid} 不存在")
                reject_unknown(item, ("id",) + POINT_UPDATE_FIELDS, where)
                if len(item) == 1:
                    raise ValueError(f"{where} 只给了 id，未提供任何更新字段")
                pd, _ = derived_before[pid]
                new = {k: pd[k] for k in POINT_UPDATE_FIELDS}
                new.update(_point_fields(item, where, {}))
                _scan_point_warnings(new, where, warnings, only=item)
                if "status" in item:
                    v = item["status"]
                    if v == "已拆分":
                        raise ValueError(f"{where}.status：'已拆分' 仅能由 point split 写入")
                    if pd["status"] == "已拆分":
                        raise ValueError(f"{where}.status：考点 p{pid} 已拆分（终态），禁止修改其状态")
                    new["status"] = as_choice(v, ("有效", "已停用"), f"{where}.status")
                # 待批改引用锁
                if pid in refs:
                    if new["status"] == "已停用":
                        raise ValueError(f"{where}：考点 p{pid} 被待批改轮次 r{refs[pid][0][0]} 引用，禁止停用")
                    if "criteria" in item and new["criteria"] != pd["criteria"]:
                        raise ValueError(f"{where}：考点 p{pid} 被待批改轮次 r{refs[pid][0][0]} 引用，禁止修改或清空 criteria")
                    if new["scope"] != "考内" and any(is_main for _, _, is_main in refs[pid]):
                        raise ValueError(f"{where}：考点 p{pid} 是待批改轮次主测考点，禁止移出 '考内'")
                # 有发布历史的考点不得以空 criteria 处于 '有效'/'考内'（含先停用清空再恢复的绕过）
                if new["status"] == "有效" and new["scope"] == "考内" and not new["criteria"].strip():
                    if point_has_published_history(conn, pid):
                        raise ValueError(f"{where}：考点 p{pid} 已有已发布历史，禁止以空 criteria 处于 '有效'/'考内'（实质变更请停用旧点并新建）")
                plans.append((pid, new))
            removed_pids = [pid for pid, new in plans if new["scope"] != "考内" or new["status"] == "已停用"]
            for pid, new in plans:
                conn.execute(
                    "UPDATE points SET chapter=?, code=?, name=?, criteria=?, scope=?, weight=?, scope_note=?, source=?, status=? "
                    "WHERE id=?",
                    (new["chapter"], new["code"], new["name"], new["criteria"], new["scope"], new["weight"],
                     new["scope_note"], new["source"], new["status"], pid))
            roadmap_changed = prune_points_from_roadmap(conn, removed_pids, warnings)
            derived_after = derive_all(conn)
            changes = {"passed_to_preliminary": [], "preliminary_to_passed": [], "other": []}
            for pid, _ in plans:
                old_state = derived_before[pid][1]["state"]
                new_state = derived_after[pid][1]["state"]
                if old_state == new_state:
                    continue
                if old_state == "已过" and new_state == "初步过":
                    changes["passed_to_preliminary"].append(pid)
                elif old_state == "初步过" and new_state == "已过":
                    changes["preliminary_to_passed"].append(pid)
                else:
                    changes["other"].append({"id": pid, "from": old_state, "to": new_state})
            has_roadmap = bool(course_dict(conn)["roadmap"])
        post_commit_sync(conn, paths, "point update", f"已更新 {len(plans)} 个考点",
                         points=True, outline=roadmap_changed or has_roadmap, root=True,
                         no_retry_hint="不要重复提交")
        result = {"updated": len(plans), "warnings": warnings, "state_changes": changes}
    print(json.dumps(result, ensure_ascii=False))
    return 0


def cmd_point_split(args):
    pid = parse_id(args.id, "考点 ID")
    data = read_payload(args)
    if not isinstance(data, list) or len(data) < 2:
        raise ValueError("point split 输入必须为至少 2 个子点的 JSON 数组")
    warnings = []
    with db_session(args.dir) as (conn, paths):
        with write_tx(conn):
            parent = conn.execute("SELECT * FROM points WHERE id = ?", (pid,)).fetchone()
            if parent is None:
                raise ValueError(f"考点 p{pid} 不存在")
            if parent["status"] != "有效":
                raise ValueError(f"考点 p{pid} 状态为 {parent['status']}，仅 '有效' 源点可拆分")
            refs = active_round_refs(conn)
            if pid in refs:
                r_id, part_key, _ = refs[pid][0]
                raise ValueError(f"考点 p{pid} 被待批改轮次 r{r_id} 的小问 {part_key} 引用，禁止拆分")
            children = []
            defaults = {"chapter": parent["chapter"], "scope": parent["scope"], "weight": parent["weight"],
                        "code": "", "criteria": "", "scope_note": "", "source": ""}
            for i, item in enumerate(data):
                where = f"[{i}]"
                reject_unknown(item, POINT_FIELDS, where)
                child = _point_fields(item, where, defaults, required=("name",))
                _scan_point_warnings(child, where, warnings)
                children.append(child)
            affected = [dict(r) for r in conn.execute(
                "SELECT id, point_id, chapter, content, source, created_at FROM clues WHERE resolved = 0 AND point_id = ? ORDER BY id", (pid,))]
            parent_causes = derive_all(conn)[pid][1]["active_causes"]
            now = now_utc()
            new_ids = []
            for child in children:
                cur = conn.execute(
                    "INSERT INTO points(chapter, code, name, criteria, scope, weight, scope_note, source, split_from, status, created_at) "
                    "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, '有效', ?)",
                    (child["chapter"], child["code"], child["name"], child["criteria"], child["scope"], child["weight"],
                     child["scope_note"], child["source"], pid, now))
                new_ids.append(cur.lastrowid)
            conn.execute("UPDATE points SET status = '已拆分' WHERE id = ?", (pid,))
            in_scope_ids = [cid for cid, ch in zip(new_ids, children) if ch["scope"] == "考内"]
            skipped_ids = [cid for cid, ch in zip(new_ids, children) if ch["scope"] != "考内"]
            roadmap_changed = replace_point_in_roadmap(conn, pid, in_scope_ids, warnings, skipped_ids)
        post_commit_sync(conn, paths, "point split",
                         f"p{pid} 已拆分为 {', '.join('p' + str(i) for i in new_ids)}",
                         points=True, outline=roadmap_changed or bool(affected), root=True,
                         no_retry_hint="不要重复执行 point split")
        result = {"parent_id": pid, "children": new_ids, "affected_clues": affected,
                  "parent_active_causes": parent_causes}
    if warnings:
        result["warnings"] = warnings
    print(json.dumps(result, ensure_ascii=False))
    return 0


def cmd_point_delete(args):
    pid = parse_id(args.id, "考点 ID")
    warnings = []
    with db_session(args.dir) as (conn, paths):
        with write_tx(conn):
            if conn.execute("SELECT 1 FROM points WHERE id = ?", (pid,)).fetchone() is None:
                raise ValueError(f"考点 p{pid} 不存在")
            if conn.execute("SELECT 1 FROM grades WHERE point_id = ? LIMIT 1", (pid,)).fetchone():
                raise ValueError(f"考点 p{pid} 已被 grades 引用，禁止删除")
            if conn.execute("SELECT 1 FROM clues WHERE point_id = ? LIMIT 1", (pid,)).fetchone():
                raise ValueError(f"考点 p{pid} 已被 clues 引用，禁止删除")
            if conn.execute("SELECT 1 FROM points WHERE split_from = ? LIMIT 1", (pid,)).fetchone():
                raise ValueError(f"考点 p{pid} 是拆分父点（被 points.split_from 引用），禁止删除")
            for r in conn.execute("SELECT id, paper_json FROM rounds"):
                if any(p == pid for _, p, _ in paper_point_refs(json.loads(r["paper_json"]))):
                    raise ValueError(f"考点 p{pid} 已被轮次 r{r['id']} 的卷面引用，禁止删除")
            roadmap_changed = prune_points_from_roadmap(conn, [pid], warnings)
            conn.execute("DELETE FROM points WHERE id = ?", (pid,))
        post_commit_sync(conn, paths, "point delete", f"已删除考点 p{pid}",
                         points=True, outline=roadmap_changed, root=True,
                         no_retry_hint="不要重复执行 point delete")
        result = {"deleted": pid}
    if warnings:
        result["warnings"] = warnings
    print(json.dumps(result, ensure_ascii=False))
    return 0


def cmd_clue_add(args):
    data = read_payload(args)
    if not isinstance(data, list) or not data:
        raise ValueError("clue add 输入必须为非空 JSON 数组")
    now = now_utc()
    warnings = []
    with db_session(args.dir) as (conn, paths):
        with write_tx(conn):
            rows, ids = [], []
            for i, item in enumerate(data):
                where = f"[{i}]"
                reject_unknown(item, ("chapter", "point_id", "content", "source"), where)
                if "content" not in item:
                    raise ValueError(f"{where} 缺少必填字段 content")
                content = as_text(item["content"], f"{where}.content", required=True)
                chapter = as_text(item.get("chapter", ""), f"{where}.chapter")
                source = as_text(item.get("source", ""), f"{where}.source")
                for field, value in (("content", content), ("chapter", chapter), ("source", source)):
                    scan_math_warnings(value, f"{where}.{field}", warnings)
                point_id = None
                if item.get("point_id") is not None:
                    point_id = parse_id(item["point_id"], f"{where}.point_id")
                    if conn.execute("SELECT 1 FROM points WHERE id = ?", (point_id,)).fetchone() is None:
                        raise ValueError(f"{where}.point_id 考点 p{point_id} 不存在")
                rows.append((point_id, chapter, content, source, now))
            for row in rows:
                cur = conn.execute(
                    "INSERT INTO clues(point_id, chapter, content, source, resolved, resolution, created_at) "
                    "VALUES (?, ?, ?, ?, 0, '', ?)", row)
                ids.append(cur.lastrowid)
        post_commit_sync(conn, paths, "clue add", f"已新增线索 {', '.join('c' + str(i) for i in ids)}",
                         outline=True, root=False,
                         no_retry_hint="不要重复执行 clue add（可用 `prep clue list` 核对已提交 ID）")
        result = {"added": ids}
    if warnings:
        result["warnings"] = warnings
    print(json.dumps(result, ensure_ascii=False))
    return 0


def cmd_clue_list(args):
    conn, _ = open_db(args.dir)
    sql = "SELECT * FROM clues" + ("" if args.all else " WHERE resolved = 0") + " ORDER BY id"
    clues = [clue_view(r) for r in conn.execute(sql)]
    if args.json:
        print(json.dumps({"clues": clues}, ensure_ascii=False))
    else:
        if not clues:
            print("（无未关闭线索）" if not args.all else "（无线索）")
        for c in clues:
            print(f"c{c['id']} [{'已关闭' if c['resolved'] else '未关闭'}] "
                  f"{('p' + str(c['point_id']) + ' ') if c['point_id'] else ''}{c['chapter']} {c['content']}"
                  + (f"（来源：{c['source']}）" if c["source"] else ""))
    return 0


def cmd_clue_resolve(args):
    data = read_payload(args)
    if not isinstance(data, list) or not data:
        raise ValueError("clue resolve 输入必须为非空 JSON 数组")
    with db_session(args.dir) as (conn, paths):
        with write_tx(conn):
            seen, plans = set(), []
            for i, item in enumerate(data):
                where = f"[{i}]"
                reject_unknown(item, ("id", "resolution"), where)
                if "id" not in item or "resolution" not in item:
                    raise ValueError(f"{where} 必须同时提供 id 与 resolution")
                cid = parse_id(item["id"], f"{where}.id")
                if cid in seen:
                    raise ValueError(f"{where}.id 重复：{cid}")
                seen.add(cid)
                resolution = as_text(item["resolution"], f"{where}.resolution", required=True)
                row = conn.execute("SELECT * FROM clues WHERE id = ?", (cid,)).fetchone()
                if row is None:
                    raise ValueError(f"{where}.id 线索 c{cid} 不存在")
                if row["resolved"]:
                    raise ValueError(f"{where}.id 线索 c{cid} 已关闭")
                plans.append((cid, resolution))
            for cid, resolution in plans:
                conn.execute("UPDATE clues SET resolved = 1, resolution = ? WHERE id = ?", (resolution, cid))
        post_commit_sync(conn, paths, "clue resolve",
                         f"已关闭线索 {', '.join('c' + str(cid) for cid, _ in plans)}",
                         outline=True, root=False, no_retry_hint="不要重复执行 clue resolve")
    print(json.dumps({"resolved": [cid for cid, _ in plans]}, ensure_ascii=False))
    return 0
