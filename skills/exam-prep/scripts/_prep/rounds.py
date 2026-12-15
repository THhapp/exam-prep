"""exam-prep v0.4 模块化引擎·轮次卷面、发布与批改命令。"""
import json

from .render import _write_or_raise, render_root_html, render_round_html, write_page
from .reports import sync_outline_md, sync_points_md
from .store import (
    ABILITY,
    CAUSES,
    EXECUTION,
    RESULTS,
    PageError,
    _cleanup_assets,
    as_bool,
    as_choice,
    as_text,
    cleanup_unreferenced_assets,
    db_session,
    load_round_rows,
    now_utc,
    open_db,
    parse_id,
    pick_root_round,
    points_map,
    process_refs,
    read_payload,
    reject_unknown,
    round_view,
    scan_math_warnings,
    store_asset,
    write_tx,
)


def normalize_questions(paths, raw_questions, warnings, created=None):
    if not isinstance(raw_questions, list) or not raw_questions:
        raise ValueError("questions 必须为非空数组")
    q_keys, questions = set(), []
    for qi, raw_q in enumerate(raw_questions):
        qw = f"questions[{qi}]"
        reject_unknown(raw_q, ("key", "title", "stem", "images", "parts"), qw)
        if "key" not in raw_q:
            raise ValueError(f"{qw} 缺少必填字段 key")
        qkey = as_text(raw_q["key"], f"{qw}.key", required=True)
        if qkey in q_keys:
            raise ValueError(f"{qw}.key 与大题键 '{qkey}' 重复")
        q_keys.add(qkey)
        title = as_text(raw_q.get("title", ""), f"{qw}.title")
        scan_math_warnings(title, f"{qw}.title", warnings)
        stem = as_text(raw_q.get("stem", ""), f"{qw}.stem")
        scan_math_warnings(stem, f"{qw}.stem", warnings)
        raw_images = raw_q.get("images", [])
        if not isinstance(raw_images, list):
            raise ValueError(f"{qw}.images 必须为字符串数组")
        images = [store_asset(paths, img, f"{qw}.images[{k}]", created) for k, img in enumerate(raw_images)]
        raw_parts = raw_q.get("parts")
        if not isinstance(raw_parts, list) or not raw_parts:
            raise ValueError(f"{qw}.parts 必须为非空数组")
        parts = []
        for pi, raw_p in enumerate(raw_parts):
            pw = f"{qw}.parts[{pi}]"
            reject_unknown(raw_p, ("key", "prompt", "points", "answer", "rubric"), pw)
            if "key" not in raw_p:
                raise ValueError(f"{pw} 缺少必填字段 key")
            pkey = as_text(raw_p["key"], f"{pw}.key", required=True)
            loc = f"{pw}（小问 {pkey}）"
            prompt = as_text(raw_p.get("prompt", ""), f"{pw}.prompt", required=True)
            scan_math_warnings(prompt, f"{pw}.prompt", warnings)
            answer = as_text(raw_p.get("answer", ""), f"{pw}.answer")
            scan_math_warnings(answer, f"{pw}.answer", warnings)
            rubric = as_text(raw_p.get("rubric", ""), f"{pw}.rubric")
            scan_math_warnings(rubric, f"{pw}.rubric", warnings)
            raw_points = raw_p.get("points")
            if not isinstance(raw_points, list) or not raw_points:
                raise ValueError(f"{loc}.points 不能为空（每问至少关联 1 个考点）")
            points, seen_pts = [], set()
            for ki, raw_pt in enumerate(raw_points):
                kw = f"{pw}.points[{ki}]"
                reject_unknown(raw_pt, ("point_id", "is_main", "is_objective"), kw)
                if "point_id" not in raw_pt:
                    raise ValueError(f"{kw} 缺少必填字段 point_id")
                pid = parse_id(raw_pt["point_id"], f"{kw}.point_id")
                if pid in seen_pts:
                    raise ValueError(f"{kw}.point_id 在同问内重复：p{pid}")
                seen_pts.add(pid)
                points.append({"point_id": pid,
                               "is_main": as_bool(raw_pt.get("is_main", True), f"{kw}.is_main"),
                               "is_objective": as_bool(raw_pt.get("is_objective", False), f"{kw}.is_objective")})
            parts.append({"key": pkey, "prompt": prompt, "points": points, "answer": answer, "rubric": rubric})
        questions.append({"key": qkey, "title": title, "stem": stem, "images": images, "parts": parts})
    return {"questions": questions}


def validate_paper(conn, paper):
    """卷面原列表完整性门禁：小问键唯一、全量有效引用、主测考内非空 criteria、至少 1 主测。"""
    part_locations, all_main = {}, 0
    for qi, q in enumerate(paper.get("questions", [])):
        qw = f"questions[{qi}]"
        for pi, part in enumerate(q.get("parts", [])):
            pkey = part.get("key")
            loc = f"{qw}.parts[{pi}]（小问 {pkey}）"
            if pkey in part_locations:
                raise ValueError(f"小问键 '{pkey}' 重复：{part_locations[pkey]} 与 {loc}")
            part_locations[pkey] = loc
            pts = part.get("points")
            if not isinstance(pts, list) or not pts:
                raise ValueError(f"{loc}.points 不能为空（每问至少关联 1 个考点）")
            for ki, pt in enumerate(pts):
                pid = parse_id(pt["point_id"], f"{loc}.points[{ki}].point_id")
                prow = conn.execute("SELECT * FROM points WHERE id = ?", (pid,)).fetchone()
                if prow is None:
                    raise ValueError(f"卷面引用考点 p{pid} 不存在（{loc}）")
                if prow["status"] != "有效":
                    raise ValueError(f"卷面引用考点 p{pid} 状态为 {prow['status']}，不可引用（{loc}）")
                if pt.get("is_main"):
                    all_main += 1
                    if prow["scope"] != "考内":
                        raise ValueError(f"主测考点 p{pid} 的 scope 为 {prow['scope']}，须为 '考内'（{loc}）")
                    if not (prow["criteria"] or "").strip():
                        raise ValueError(f"主测考点 p{pid} 的 criteria 为空，须先填写验收标准（{loc}）")
    if all_main == 0:
        raise ValueError("草稿和发布卷都须至少有一个主测考点（is_main=true）")


def paper_part_keys(paper):
    return [part["key"] for q in paper.get("questions", []) for part in q.get("parts", [])]


def draft_reminder(part_keys):
    return (f"本卷小问键：{', '.join(part_keys)}（共 {len(part_keys)} 个）。请对计算/算法/代码类小问独立验算；"
            "修改草稿后须重新验算。发布前核对全部引用考点有效、主测考点为 '考内' 且 criteria 非空。")


def _draft_response(rid, paper, warnings):
    keys = paper_part_keys(paper)
    return {"round_id": rid, "state": "草稿", "parts": keys, "warnings": warnings, "reminder": draft_reminder(keys)}


def _asset_cleanup_on_error(conn, created):
    def on_error(in_tx):
        if in_tx:
            _cleanup_assets(created)
        else:
            cleanup_unreferenced_assets(conn, created)
    return on_error


def cmd_round_draft(args):
    payload = read_payload(args)
    reject_unknown(payload, ("title", "questions"), "round draft")
    if "title" not in payload or "questions" not in payload:
        raise ValueError("round draft 必须提供 title 与 questions")
    title = as_text(payload["title"], "title", required=True)
    warnings, created = [], []
    scan_math_warnings(title, "title", warnings)
    with db_session(args.dir) as (conn, paths):
        with write_tx(conn, on_error=_asset_cleanup_on_error(conn, created)):
            paper = normalize_questions(paths, payload["questions"], warnings, created)
            validate_paper(conn, paper)
            cur = conn.execute("INSERT INTO rounds(title, state, paper_json, created_at) VALUES (?, '草稿', ?, ?)",
                               (title, json.dumps(paper, ensure_ascii=False), now_utc()))
            rid = cur.lastrowid
    print(json.dumps(_draft_response(rid, paper, warnings), ensure_ascii=False))
    return 0


def cmd_round_update(args):
    rid = parse_id(args.id, "轮次 ID")
    payload = read_payload(args)
    reject_unknown(payload, ("title", "questions"), "round update")
    if "title" not in payload and "questions" not in payload:
        raise ValueError("round update 至少提供 title 或 questions 之一")
    warnings, created = [], []
    title_in = None
    if "title" in payload:
        title_in = as_text(payload["title"], "title", required=True)
        scan_math_warnings(title_in, "title", warnings)
    with db_session(args.dir) as (conn, paths):
        with write_tx(conn, on_error=_asset_cleanup_on_error(conn, created)):
            row = conn.execute("SELECT * FROM rounds WHERE id = ?", (rid,)).fetchone()
            if row is None:
                raise ValueError(f"轮次 r{rid} 不存在")
            if row["state"] != "草稿":
                raise ValueError(f"轮次 r{rid} 状态为 {row['state']}，仅草稿可修改")
            new_paper = None
            if "questions" in payload:
                new_paper = normalize_questions(paths, payload["questions"], warnings, created)
            title = title_in if title_in is not None else row["title"]
            paper = new_paper if new_paper is not None else json.loads(row["paper_json"])
            if new_paper is not None:
                validate_paper(conn, paper)
            cur = conn.execute(
                "UPDATE rounds SET title = ?, paper_json = ? WHERE id = ? AND state = '草稿'",
                (title, json.dumps(paper, ensure_ascii=False), rid))
            if cur.rowcount != 1:
                raise ValueError(f"轮次 r{rid} 已不存在或状态已变化，无法改稿")
    print(json.dumps(_draft_response(rid, paper, warnings), ensure_ascii=False))
    return 0


def _page_failure(action, exc, round_id=None):
    if round_id is not None:
        return PageError(
            f"{action}已提交，但页面写入失败（{exc}）。请排除写入障碍后执行 prep round show {round_id} --html 重建页面，"
            "不要重复批改")
    return PageError(
        f"{action}已提交，但页面写入失败（{exc}）。请排除写入障碍后执行 prep round show --html 重建根页，"
        "不要重复提交")


def refresh_root(conn, paths, action, round_id=None):
    try:
        page = render_root_html(conn, paths)
        write_page(paths["root_page"], page)
    except (OSError, ValueError) as exc:
        raise _page_failure(action, exc, round_id)


def cmd_round_publish(args):
    rid = parse_id(args.id, "轮次 ID")
    conn, paths = open_db(args.dir)
    warnings = []
    with write_tx(conn):
        row = conn.execute("SELECT * FROM rounds WHERE id = ?", (rid,)).fetchone()
        if row is None:
            raise ValueError(f"轮次 r{rid} 不存在")
        if row["state"] != "草稿":
            raise ValueError(f"轮次 r{rid} 状态为 {row['state']}，仅草稿可发布")
        paper = json.loads(row["paper_json"])
        other = conn.execute("SELECT id FROM rounds WHERE state = '待批改' AND id != ?", (rid,)).fetchone()
        if other is not None:
            raise ValueError(f"已存在待批改轮次 r{other['id']}，同时最多 1 份待批改（请先完成该轮批改或撤回）")
        validate_paper(conn, paper)
        seq = conn.execute("SELECT COALESCE(MAX(publish_seq), 0) + 1 FROM rounds").fetchone()[0]
        now = now_utc()
        cur = conn.execute(
            "UPDATE rounds SET state = '待批改', publish_seq = ?, published_at = ? WHERE id = ? AND state = '草稿'",
            (seq, now, rid))
        if cur.rowcount != 1:
            raise ValueError(f"轮次 r{rid} 已不存在或状态已变化，请重新查看")
    scan_paper_warnings(paper, warnings)
    refresh_root(conn, paths, f"round publish r{rid}")
    print(json.dumps({"round_id": rid, "state": "待批改", "publish_seq": seq, "published_at": now,
                      "root_page": "练习.html", "warnings": warnings}, ensure_ascii=False))
    return 0


def scan_paper_warnings(paper, warnings):
    for qi, q in enumerate(paper.get("questions", [])):
        scan_math_warnings(q.get("title", ""), f"questions[{qi}].title", warnings)
        scan_math_warnings(q.get("stem", ""), f"questions[{qi}].stem", warnings)
        for pi, part in enumerate(q.get("parts", [])):
            pw = f"questions[{qi}].parts[{pi}]"
            scan_math_warnings(part.get("prompt", ""), f"{pw}.prompt", warnings)
            scan_math_warnings(part.get("answer", ""), f"{pw}.answer", warnings)
            scan_math_warnings(part.get("rubric", ""), f"{pw}.rubric", warnings)
            corr = part.get("correction") or {}
            for k in ("answer", "rubric", "erratum"):
                scan_math_warnings(corr.get(k, ""), f"{pw}.correction.{k}", warnings)


def cmd_round_list(args):
    conn, _ = open_db(args.dir)
    rounds = [round_view(r) for r in conn.execute("SELECT * FROM rounds ORDER BY id")]
    if args.json:
        print(json.dumps({"rounds": rounds}, ensure_ascii=False))
    else:
        if not rounds:
            print("（尚无轮次）")
        for r in rounds:
            print(f"r{r['id']} [{r['state']}] 第 {r['id']} 轮：{r['title']}｜publish_seq={r['publish_seq']}"
                  f"｜发布 {r['published_at'] or '-'}｜批改 {r['graded_at'] or '-'}")
    return 0


def cmd_round_delete(args):
    rid = parse_id(args.id, "轮次 ID")
    conn, paths = open_db(args.dir)
    with write_tx(conn):
        row = conn.execute("SELECT * FROM rounds WHERE id = ?", (rid,)).fetchone()
        if row is None:
            raise ValueError(f"轮次 r{rid} 不存在")
        if row["state"] == "已批改":
            raise ValueError(f"轮次 r{rid} 已批改，禁止删除（已批改历史须永久保留）")
        cur = conn.execute("DELETE FROM rounds WHERE id = ? AND state IN ('草稿', '待批改')", (rid,))
        if cur.rowcount != 1:
            raise ValueError(f"轮次 r{rid} 已不存在或状态已变化，请重新查看")
    refresh_root(conn, paths, f"round delete r{rid}")
    nxt = pick_root_round(conn)
    print(json.dumps({"deleted": rid, "root_round_id": nxt["id"] if nxt is not None else None}, ensure_ascii=False))
    return 0


GRADE_PART_KEYS = ("part", "answer_text", "answer_refs", "analysis_md", "results", "result", "causes",
                   "correction", "point_id", "is_main", "is_objective")
RESULT_ENTRY_KEYS = ("point_id", "result", "causes", "is_main", "is_objective")


def paper_part_map(paper):
    out = {}
    for q in paper.get("questions", []):
        for part in q.get("parts", []):
            out[part["key"]] = part
    return out


def parse_causes(value, where):
    if not isinstance(value, list):
        raise ValueError(f"{where} 必须为字符串数组")
    for k, c in enumerate(value):
        if not isinstance(c, str) or c not in CAUSES:
            raise ValueError(f"{where}[{k}] 非法错因 {c!r}（允许：{' / '.join(CAUSES)}）")
    if len(set(value)) != len(value):
        raise ValueError(f"{where} 含重复错因")
    return list(value)


def validate_judgement(result, causes, analysis_md, where):
    as_choice(result, RESULTS, f"{where}.result")
    if result == "粗心":
        if not causes or any(c not in EXECUTION for c in causes):
            raise ValueError(f"{where}：result='粗心' 需要 ≥1 项执行类错因（审题/计算/漏写），严禁能力类错因")
    elif result == "有错":
        if causes and not any(c in ABILITY for c in causes):
            raise ValueError(f"{where}：result='有错' 常规作答须含 ≥1 项能力类错因（记忆/原理/方法）；白卷须 causes=[] 并在 analysis_md 说明")
    elif causes:
        raise ValueError(f"{where}：result='{result}' 时 causes 必须为空 []")
    as_text(analysis_md, f"{where}.analysis_md", required=True)


def parse_correction(value, where, existing=None):
    reject_unknown(value, ("answer", "rubric", "erratum"), where)
    if "erratum" not in value:
        raise ValueError(f"{where}.erratum 必填")
    corr = dict(existing or {})
    if "erratum" in value:
        corr["erratum"] = as_text(value["erratum"], f"{where}.erratum", required=True)
    for key in ("answer", "rubric"):
        if key in value:
            corr[key] = as_text(value[key], f"{where}.{key}", required=True)
    return corr


def validate_round_state(paper, rows_by_part):
    parts = paper_part_map(paper)
    if set(rows_by_part) != set(parts):
        raise ValueError("grades 小问键与冻结卷面不一致")
    for pkey, part in parts.items():
        rows = rows_by_part[pkey]
        expected = [pt["point_id"] for pt in part["points"]]
        got = [r["point_id"] for r in rows]
        if len(got) != len(set(got)) or set(got) != set(expected):
            raise ValueError(f"小问 {pkey} 的考点判定集合与卷面不一致（期望 {expected}，实际 {got}）")
        for field in ("answer_text", "answer_refs", "analysis_md"):
            vals = {json.dumps(r[field], ensure_ascii=False, sort_keys=True) if isinstance(r[field], list) else r[field] for r in rows}
            if len(vals) > 1:
                raise ValueError(f"小问 {pkey} 共享字段 {field} 在各考点行间不一致")
        sample = rows[0]
        corr = part.get("correction")
        if corr is not None:
            reject_unknown(corr, ("answer", "rubric", "erratum"), f"小问 {pkey}.correction")
            if not isinstance(corr.get("erratum"), str) or not corr["erratum"].strip():
                raise ValueError(f"小问 {pkey}.correction.erratum 必填非空")
        for r in rows:
            where = f"小问 {pkey} 考点 p{r['point_id']}"
            validate_judgement(r["result"], r["causes"], sample["analysis_md"], where)
            if r["is_main"] not in (0, 1) or r["is_objective"] not in (0, 1):
                raise ValueError(f"{where}：is_main/is_objective 必须为 0 或 1")
        if not sample["answer_text"].strip() and not sample["answer_refs"]:
            valid_blank = all(
                r["result"] in ("未做", "废题") or (r["result"] == "有错" and not r["causes"])
                for r in rows
            )
            if not valid_blank:
                raise ValueError(
                    f"小问 {pkey} 缺少作答：answer_text 或 answer_refs 至少一项非空"
                    "（无作答且无附件时，全问所有考点仅可判 未做 / 废题 或白卷 有错 causes=[]）"
                )


def _resolve_entry_point(raw_entry, pkey, allowed_points, where, default_single=True):
    if "point_id" in raw_entry:
        pid = parse_id(raw_entry["point_id"], f"{where}.point_id")
    elif default_single and len(allowed_points) == 1:
        pid = allowed_points[0]
    else:
        raise ValueError(f"{where}.point_id 必填（小问 {pkey} 关联多个考点）")
    if pid not in allowed_points:
        raise ValueError(f"{where}.point_id 考点 p{pid} 不属于小问 {pkey} 的既有判定键")
    return pid


def _change_is_main(want, current, pid, where):
    if want == bool(current):
        return int(want)
    if want:
        raise ValueError(f"{where}.is_main：辅测考点 p{pid} 严禁升为主测（is_main 仅允许单向主降辅 true→false）")
    return 0


def submit_grade(conn, paths, row, paper, parts_in, warnings, created):
    rid = row["id"]
    if row["state"] == "草稿":
        raise ValueError(f"轮次 r{rid} 为草稿，拒绝批改；请先执行 round publish")
    if row["state"] not in ("待批改", "已批改"):
        raise ValueError(f"轮次 r{rid} 状态为 {row['state']}，无法批改")
    is_first = row["state"] == "待批改"
    parts = paper_part_map(paper)
    rows_by_part = {} if is_first else load_round_rows(conn, rid)
    touched, seen_parts = 0, set()
    for i, item in enumerate(parts_in):
        where = f"parts[{i}]"
        reject_unknown(item, GRADE_PART_KEYS, where)
        if "part" not in item:
            raise ValueError(f"{where} 缺少必填字段 part")
        pkey = as_text(item["part"], f"{where}.part", required=True)
        if pkey in seen_parts:
            raise ValueError(f"{where}.part {'重复' if is_first else '重复提交'}：{pkey}")
        seen_parts.add(pkey)
        if is_first:
            if pkey not in parts:
                raise ValueError(f"{where}.part 小问 {pkey} 不存在于卷面（多余项）")
            expected = [pt["point_id"] for pt in parts[pkey]["points"]]
            rows = []
        else:
            if pkey not in rows_by_part:
                raise ValueError(f"{where}.part 小问 {pkey} 不存在于本轮的既有 grades 行（禁止补插）")
            if pkey not in parts:
                raise ValueError(f"{where}.part 小问 {pkey} 不存在于冻结卷面")
            rows = rows_by_part[pkey]
            expected = [r["point_id"] for r in rows]
        touched_flag = False
        if is_first:
            answer_text = as_text(item.get("answer_text", ""), f"{where}.answer_text")
            scan_math_warnings(answer_text, f"{where}.answer_text", warnings)
            refs = process_refs(paths, item.get("answer_refs", []), f"{where}.answer_refs", created)
            analysis_md = as_text(item.get("analysis_md", ""), f"{where}.analysis_md")
            scan_math_warnings(analysis_md, f"{where}.analysis_md", warnings)
        else:
            shared = {}
            for field in ("answer_text", "analysis_md"):
                if field in item:
                    shared[field] = as_text(item[field], f"{where}.{field}")
                    scan_math_warnings(shared[field], f"{where}.{field}", warnings)
            if "answer_refs" in item:
                shared["answer_refs"] = process_refs(paths, item["answer_refs"], f"{where}.answer_refs", created)
            if shared:
                for r in rows:
                    r.update(shared)
                touched_flag = True
        if "correction" in item:
            corr = parse_correction(item["correction"], f"{where}.correction", parts[pkey].get("correction"))
            for k in ("answer", "rubric", "erratum"):
                scan_math_warnings(corr.get(k, ""), f"{where}.correction.{k}", warnings)
            parts[pkey]["correction"] = corr
            touched_flag = True
        if "results" in item and "result" in item:
            raise ValueError(f"{where} 不能同时提供 result 与 results")
        if "results" in item:
            if any(k in item for k in ("causes", "point_id", "is_main", "is_objective")):
                raise ValueError(f"{where} 使用 results 数组时不要在 part 层写 causes/point_id/is_main/is_objective")
            raw_results = item["results"]
            if not isinstance(raw_results, list) or not raw_results:
                raise ValueError(f"{where}.results 必须为非空数组")
            entries = raw_results
        else:
            single_keys = ("result", "causes", "is_main", "is_objective")
            if is_first:
                if "result" not in item:
                    raise ValueError(f"{where} 首次批改缺少 result 或 results（须覆盖小问 {pkey} 全部考点：{expected}）")
                entries = [{"result": item["result"]}]
                entries[0].update({k: item[k] for k in single_keys[1:] if k in item})
            elif any(k in item for k in single_keys):
                entries = [{k: item[k] for k in single_keys if k in item}]
            elif "point_id" in item:
                raise ValueError(f"{where} 未提供 result/results，无法应用 point_id")
            else:
                entries = []
            if entries:
                if len(expected) != 1:
                    raise ValueError(f"{where} 小问 {pkey} 关联 {len(expected)} 个考点，"
                                     f"须用 results 数组{'逐一判定' if is_first else ''}")
                if "point_id" in item and parse_id(item["point_id"], f"{where}.point_id") != expected[0]:
                    raise ValueError(f"{where}.point_id 与小问 {pkey} 唯一考点 p{expected[0]} 不符")
                entries[0]["point_id"] = expected[0]
        seen_pts = set()
        for k, raw in enumerate(entries):
            ew = f"{where}.results[{k}]" if "results" in item else where
            reject_unknown(raw, RESULT_ENTRY_KEYS, ew)
            pid = _resolve_entry_point(raw, pkey, expected, ew)
            if pid in seen_pts:
                raise ValueError(f"{ew} 考点 p{pid} {'重复判定' if is_first else '重复提交'}")
            seen_pts.add(pid)
            if is_first:
                if "result" not in raw:
                    raise ValueError(f"{ew}.result 必填")
                result = as_choice(raw["result"], RESULTS, f"{ew}.result")
                causes = parse_causes(raw.get("causes", []), f"{ew}.causes")
                paper_pt = next(pt for pt in parts[pkey]["points"] if pt["point_id"] == pid)
                is_main = 1 if paper_pt["is_main"] else 0
                is_objective = 1 if paper_pt["is_objective"] else 0
                if "is_main" in raw:
                    is_main = _change_is_main(as_bool(raw["is_main"], f"{ew}.is_main"), is_main, pid, ew)
                if "is_objective" in raw:
                    want = as_bool(raw["is_objective"], f"{ew}.is_objective")
                    if int(want) != is_objective:
                        raise ValueError(f"{ew}.is_objective 只读，严格继承卷面（{is_objective}）")
                rows.append({"point_id": pid, "is_main": is_main, "is_objective": is_objective,
                             "answer_text": answer_text, "answer_refs": refs, "result": result,
                             "causes": causes, "analysis_md": analysis_md})
            else:
                if not any(key in raw for key in ("result", "causes", "is_main", "is_objective")):
                    raise ValueError(f"{ew} 未提供任何判定变更字段")
                target = next(r for r in rows if r["point_id"] == pid)
                if "is_main" in raw:
                    target["is_main"] = _change_is_main(as_bool(raw["is_main"], f"{ew}.is_main"),
                                                        target["is_main"], pid, ew)
                if "is_objective" in raw:
                    want = as_bool(raw["is_objective"], f"{ew}.is_objective")
                    if int(want) != target["is_objective"]:
                        raise ValueError(f"{ew}.is_objective 只读，严格继承冻结卷面")
                old_result = target["result"]
                if "result" in raw:
                    new_result = as_choice(raw["result"], RESULTS, f"{ew}.result")
                    if new_result != old_result and "causes" not in raw:
                        raise ValueError(f"{ew}：改判 result（{old_result}→{new_result}）必须显式提供新 causes（清空时传 []）")
                    target["result"] = new_result
                if "causes" in raw:
                    target["causes"] = parse_causes(raw["causes"], f"{ew}.causes")
            touched_flag = True
        if is_first:
            missing = [p for p in expected if p not in seen_pts]
            if missing:
                raise ValueError(f"{where}.part 小问 {pkey} 漏评考点：{', '.join('p' + str(m) for m in missing)}")
            rows_by_part[pkey] = rows
        else:
            if not touched_flag:
                raise ValueError(f"{where} 小问 {pkey} 未提供任何更新字段")
            touched += 1
    if is_first:
        missing_parts = [k for k in parts if k not in seen_parts]
        if missing_parts:
            exp = [f"{k}->p{p['point_id']}" for k in missing_parts for p in parts[k]["points"]]
            raise ValueError(f"首次批改漏评：小问 {', '.join(missing_parts)}（预期键：{', '.join(exp)}）")
    validate_round_state(paper, rows_by_part)
    now = now_utc()
    if is_first:
        for pkey, rows in rows_by_part.items():
            for r in rows:
                conn.execute(
                    "INSERT INTO grades(round_id, part_key, point_id, is_main, is_objective, answer_text, "
                    "answer_refs_json, result, causes_json, analysis_md) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                    (rid, pkey, r["point_id"], r["is_main"], r["is_objective"], r["answer_text"],
                     json.dumps(r["answer_refs"], ensure_ascii=False), r["result"],
                     json.dumps(r["causes"], ensure_ascii=False), r["analysis_md"]))
        cur = conn.execute("UPDATE rounds SET state = '已批改', graded_at = ? WHERE id = ? AND state = '待批改'",
                           (now, rid))
        if cur.rowcount != 1:
            raise ValueError(f"轮次 r{rid} 已不存在或状态已变化，无法批改，请重新查看")
    else:
        if row["state"] != "已批改":
            raise ValueError(f"轮次 r{rid} 状态为 {row['state']}，仅已批改轮可改判")
        for pkey, rows in rows_by_part.items():
            for r in rows:
                conn.execute(
                    "UPDATE grades SET is_main=?, answer_text=?, answer_refs_json=?, result=?, causes_json=?, "
                    "analysis_md=? WHERE round_id=? AND part_key=? AND point_id=?",
                    (r["is_main"], r["answer_text"], json.dumps(r["answer_refs"], ensure_ascii=False), r["result"],
                     json.dumps(r["causes"], ensure_ascii=False), r["analysis_md"], rid, pkey, r["point_id"]))
    conn.execute("UPDATE rounds SET paper_json = ? WHERE id = ?", (json.dumps(paper, ensure_ascii=False), rid))
    return len(rows_by_part) if is_first else touched


def cmd_round_grade(args):
    rid = parse_id(args.id, "轮次 ID")
    payload = read_payload(args)
    reject_unknown(payload, ("parts",), "round grade")
    parts_in = payload.get("parts")
    if not isinstance(parts_in, list) or not parts_in:
        raise ValueError("round grade 输入 parts 必须为非空数组")
    warnings, created = [], []
    with db_session(args.dir) as (conn, paths):
        with write_tx(conn, on_error=_asset_cleanup_on_error(conn, created)):
            row = conn.execute("SELECT * FROM rounds WHERE id = ?", (rid,)).fetchone()
            if row is None:
                raise ValueError(f"轮次 r{rid} 不存在")
            if row["state"] == "草稿":
                raise ValueError(f"轮次 r{rid} 为草稿，拒绝批改；请先执行 round publish")
            if row["state"] not in ("待批改", "已批改"):
                raise ValueError(f"轮次 r{rid} 状态为 {row['state']}，无法批改")
            paper = json.loads(row["paper_json"])
            graded_parts = submit_grade(conn, paths, row, paper, parts_in, warnings, created)
        action = f"round grade r{rid}"
        page_failures = []
        try:
            write_page(paths["views"] / f"r{rid}.html", render_round_html(conn, paths, rid))
        except (OSError, ValueError) as exc:
            page_failures.append(f"views/r{rid}.html：{exc}")
        root_updated = False
        root = pick_root_round(conn)
        if root is not None and root["id"] == rid:
            try:
                write_page(paths["root_page"], render_root_html(conn, paths))
                root_updated = True
            except (OSError, ValueError) as exc:
                page_failures.append(f"练习.html：{exc}")
        md_failures = []
        try:
            sync_points_md(conn, paths)
        except (OSError, ValueError) as exc:
            md_failures.append(("考点.md", str(exc)))
        try:
            sync_outline_md(conn, paths)
        except (OSError, ValueError) as exc:
            md_failures.append(("备考纲要.md", str(exc)))
        if page_failures or md_failures:
            page_detail = "；".join(page_failures)
            md_detail = "；".join(f"{name}：{msg}" for name, msg in md_failures)
            if page_failures and md_failures:
                raise PageError(f"{action} 数据库已提交，但页面与 Markdown 写入失败（{page_detail}；{md_detail}）；"
                                f"请解除占用后运行 `prep round show {rid} --html` 与 `prep sync` 重建，不要重复批改")
            if page_failures:
                sync_note = ("；若本次改判改变了总进度，再运行 `prep sync` 刷新根页总览"
                             if (root is not None and root["id"] != rid) else "")
                raise PageError(f"{action} 数据库已提交，但页面写入失败（{page_detail}）；"
                                f"请解除占用后运行 `prep round show {rid} --html` 重建页面{sync_note}，不要重复批改")
            raise PageError(f"{action} 数据库已提交（页面已更新），但 Markdown 同步失败（{md_detail}）；"
                            "请解除占用后运行 `prep sync` 重建派生文件，不要重复批改")
    print(json.dumps({"round_id": rid, "state": "已批改", "graded_parts": graded_parts,
                      "view_page": f"_agent/prep/views/r{rid}.html", "root_updated": root_updated,
                      "warnings": warnings}, ensure_ascii=False))
    return 0


def cmd_round_show(args):
    with db_session(args.dir) as (conn, paths):
        if args.id is None:
            if not args.html:
                raise ValueError("round show 省略轮次 ID 时仅支持 --html（按当前库重建根页）")
            _write_or_raise(paths["root_page"], render_root_html(conn, paths), "重建根页")
            root = pick_root_round(conn)
            print(json.dumps({"root_page": "练习.html", "round_id": root["id"] if root is not None else None},
                             ensure_ascii=False))
            return 0
        rid = parse_id(args.id, "轮次 ID")
        row = conn.execute("SELECT * FROM rounds WHERE id = ?", (rid,)).fetchone()
        if row is None:
            raise ValueError(f"轮次 r{rid} 不存在")
        if args.html:
            if row["state"] == "草稿":
                raise ValueError(f"轮次 r{rid} 为草稿，拒绝重建页面（草稿无页面）")
            if row["state"] == "待批改":
                _write_or_raise(paths["root_page"], render_root_html(conn, paths), "重建无答案根页")
                print(json.dumps({"root_page": "练习.html", "round_id": rid}, ensure_ascii=False))
                return 0
            view_path = paths["views"] / f"r{rid}.html"
            _write_or_raise(view_path, render_round_html(conn, paths, rid), "重建历史页")
            root = pick_root_round(conn)
            root_updated = False
            if root is not None and root["id"] == rid:
                _write_or_raise(paths["root_page"], render_root_html(conn, paths), "重建根页")
                root_updated = True
            print(json.dumps({"round_id": rid, "view_page": f"_agent/prep/views/r{rid}.html",
                              "root_updated": root_updated}, ensure_ascii=False))
            return 0
        paper = json.loads(row["paper_json"])
        pmap = points_map(conn)
        questions_out = []
        for q in paper.get("questions", []):
            parts_out = []
            for part in q.get("parts", []):
                corr = part.get("correction")
                orig_a, orig_r = part.get("answer", ""), part.get("rubric", "")
                eff_a = corr.get("answer", orig_a) if corr else orig_a
                eff_r = corr.get("rubric", orig_r) if corr else orig_r
                parts_out.append({
                    "key": part["key"], "prompt": part.get("prompt", ""), "points": part.get("points", []),
                    "answer": eff_a, "rubric": eff_r, "effective_answer": eff_a, "effective_rubric": eff_r,
                    "original_answer": orig_a, "original_rubric": orig_r, "correction": corr,
                })
            questions_out.append({"key": q.get("key", ""), "title": q.get("title", ""), "stem": q.get("stem", ""),
                                  "images": q.get("images", []), "parts": parts_out})
        existing = []
        if row["state"] == "已批改":
            for r in conn.execute("SELECT * FROM grades WHERE round_id = ? ORDER BY part_key, point_id", (rid,)):
                existing.append({"round_id": r["round_id"], "part_key": r["part_key"], "point_id": r["point_id"],
                                 "is_main": r["is_main"], "is_objective": r["is_objective"],
                                 "answer_text": r["answer_text"], "answer_refs": json.loads(r["answer_refs_json"]),
                                 "result": r["result"], "causes": json.loads(r["causes_json"]),
                                 "analysis_md": r["analysis_md"]})
        used_pids = sorted({pt["point_id"] for q in paper.get("questions", []) for p in q["parts"] for pt in p["points"]})
        key_list = [f"{p['key']}:p{pt['point_id']}" for q in paper.get("questions", []) for p in q["parts"]
                    for pt in p["points"]]
        reminder = (f"预期判分键：{', '.join(key_list)}。"
                    "首次批改须精确覆盖全部预期键；已批改局部改判仅更新既有键（禁补插），改 result 必须显式提供新 causes。")
        out = {"round": round_view(row), "questions": questions_out,
               "points_criteria": {str(pid): pmap[pid]["criteria"] for pid in used_pids},
               "existing_grades": existing, "reminder": reminder}
        print(json.dumps(out, ensure_ascii=False))
        return 0
