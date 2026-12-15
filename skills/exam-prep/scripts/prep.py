#!/usr/bin/env python3
"""exam-prep v0.3 单文件纯标准库引擎（5 表 SQLite + 按轮聚合派生 + 全内联离线 HTML）。"""
import argparse
import base64
import contextlib
import hashlib
import html
import json
import os
import re
import sqlite3
import sys
import tempfile
from datetime import date, datetime, timezone
from pathlib import Path

SCRIPT_DIR = Path(__file__).resolve().parent
TEMPLATE_PATH = SCRIPT_DIR / "practice.html"
KATEX_PATH = SCRIPT_DIR / "vendor" / "katex.min.js"

SCOPES = ("考内", "了解", "不考")
WEIGHTS = (1, 2, 3)
POINT_STATUS = ("有效", "已拆分", "已停用")
RESULTS = ("全对", "粗心", "有错", "非独立", "未做", "废题")
CAUSES = ("记忆", "原理", "方法", "审题", "计算", "漏写")
ABILITY = ("记忆", "原理", "方法")
EXECUTION = ("审题", "计算", "漏写")
R_CLASS = {"全对": "v-ok", "粗心": "v-slip", "有错": "v-err", "非独立": "v-dep", "未做": "v-skip", "废题": "v-void"}
FILTER_OPTIONS = [("r:有错", "有错"), ("r:粗心", "粗心"), ("r:非独立", "非独立"), ("r:全对", "全对"),
                  ("r:未做", "未做"), ("r:废题", "废题")] + [("c:" + c, c) for c in CAUSES]
MAX_ID = 2 ** 63 - 1
MIME = {".png": "image/png", ".jpg": "image/jpeg", ".jpeg": "image/jpeg", ".webp": "image/webp", ".gif": "image/gif"}
EMPTY_ROOT_HTML = ('<div class="empty-state"><h2>暂无待开练内容</h2>'
                   '<p>当前没有待批改或已批改的练习轮次。请准备并发布一轮练习，本页会自动刷新为试卷。</p></div>')

DDL = """
CREATE TABLE course (
    id               INTEGER PRIMARY KEY CHECK (id = 1),
    name             TEXT    NOT NULL,
    exam_date        TEXT,
    exam_notes       TEXT    NOT NULL DEFAULT '',
    preferences_json TEXT    NOT NULL DEFAULT '[]',
    plan_md          TEXT    NOT NULL DEFAULT '',
    updated_at       TEXT    NOT NULL
);
CREATE TABLE points (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    chapter     TEXT    NOT NULL,
    code        TEXT    NOT NULL DEFAULT '',
    name        TEXT    NOT NULL,
    criteria    TEXT    NOT NULL DEFAULT '',
    scope       TEXT    NOT NULL DEFAULT '考内' CHECK (scope IN ('考内', '了解', '不考')),
    weight      INTEGER NOT NULL DEFAULT 2 CHECK (weight IN (1, 2, 3)),
    scope_note  TEXT    NOT NULL DEFAULT '',
    source      TEXT    NOT NULL DEFAULT '',
    split_from  INTEGER REFERENCES points(id),
    status      TEXT    NOT NULL DEFAULT '有效' CHECK (status IN ('有效', '已拆分', '已停用')),
    created_at  TEXT    NOT NULL
);
CREATE TABLE rounds (
    id           INTEGER PRIMARY KEY AUTOINCREMENT,
    title        TEXT    NOT NULL,
    state        TEXT    NOT NULL DEFAULT '草稿' CHECK (state IN ('草稿', '待批改', '已批改')),
    publish_seq  INTEGER UNIQUE,
    paper_json   TEXT    NOT NULL,
    created_at   TEXT    NOT NULL,
    published_at TEXT,
    graded_at    TEXT
);
CREATE UNIQUE INDEX idx_rounds_one_active ON rounds(state) WHERE state = '待批改';
CREATE TABLE grades (
    round_id         INTEGER NOT NULL REFERENCES rounds(id) ON DELETE CASCADE,
    part_key         TEXT    NOT NULL,
    point_id         INTEGER NOT NULL REFERENCES points(id),
    is_main          INTEGER NOT NULL DEFAULT 1 CHECK (is_main IN (0, 1)),
    is_objective     INTEGER NOT NULL DEFAULT 0 CHECK (is_objective IN (0, 1)),
    answer_text      TEXT    NOT NULL DEFAULT '',
    answer_refs_json TEXT    NOT NULL DEFAULT '[]',
    result           TEXT    NOT NULL CHECK (result IN ('全对', '粗心', '有错', '非独立', '未做', '废题')),
    causes_json      TEXT    NOT NULL DEFAULT '[]',
    analysis_md      TEXT    NOT NULL DEFAULT '',
    PRIMARY KEY (round_id, part_key, point_id)
);
CREATE TABLE clues (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    point_id    INTEGER REFERENCES points(id),
    chapter     TEXT    NOT NULL DEFAULT '',
    content     TEXT    NOT NULL,
    source      TEXT    NOT NULL DEFAULT '',
    resolved    INTEGER NOT NULL DEFAULT 0 CHECK (resolved IN (0, 1)),
    resolution  TEXT    NOT NULL DEFAULT '',
    created_at  TEXT    NOT NULL
);
"""


class PageError(ValueError):
    """数据库已提交但页面写入失败，携带恢复提示。"""


# -------------------- 基础工具：时间、ID、JSON 输入与文本校验 --------------------
def now_utc():
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def today_local():
    return date.today()


def parse_id(value, what="ID"):
    if isinstance(value, bool):
        raise ValueError(f"{what} 不能是布尔值")
    if isinstance(value, str):
        m = re.fullmatch(r"\s*[A-Za-z]?(\d+)\s*", value)
        if not m:
            raise ValueError(f"{what} 不合法：{value!r}（应为正整数或 p12 / r3 形式）")
        value = int(m.group(1))
    if isinstance(value, int):
        if 0 < value <= MAX_ID:
            return value
        if value > MAX_ID:
            raise ValueError(f"{what} 超出范围：{value}（最大 {MAX_ID}）")
    raise ValueError(f"{what} 不合法：{value!r}（应为正整数或 p12 / r3 形式）")


def parse_id_list(text, what="IDS"):
    ids = []
    for tok in str(text).split(","):
        if tok.strip():
            pid = parse_id(tok, what)
            if pid in ids:
                raise ValueError(f"{what} 中重复：{pid}")
            ids.append(pid)
    if not ids:
        raise ValueError(f"{what} 不能为空")
    return ids


def check_control_chars(obj, path=""):
    if isinstance(obj, str):
        for ch in obj:
            o = ord(ch)
            if o <= 8 or o in (11, 12) or 14 <= o <= 31:
                raise ValueError(
                    f"字段 {path or '$'} 含非法控制字符 U+{o:04X}（{ch!r}，值 {obj!r}）。"
                    "多因 JSON 中未双写的单反斜杠 LaTeX（如 \\f、\\b）被解析成控制字符；请改写成双反斜杠 \\\\...")
    elif isinstance(obj, dict):
        for k, v in obj.items():
            key = k if isinstance(k, str) else str(k)
            check_control_chars(key, f"{path}.键 {key!r}" if path else f"键 {key!r}")
            check_control_chars(v, f"{path}.{key}" if path else key)
    elif isinstance(obj, list):
        for i, v in enumerate(obj):
            check_control_chars(v, f"{path}[{i}]")


MATH_PATTERNS = (
    re.compile(r"\$\$(.+?)\$\$", re.S),
    re.compile(r"\\\((.+?)\\\)", re.S),
    re.compile(r"(?<!\\)\$(?!\$)([^\n$]+?)(?<!\\)\$"),
)


def scan_math_warnings(text, path, warnings):
    if not isinstance(text, str):
        return
    for rx in MATH_PATTERNS:
        for m in rx.finditer(text):
            if "\t" in m.group(1) or "\r" in m.group(1):
                warnings.append(f"{path}：数学公式内出现制表符/回车（可能单反斜杠命令如 \\theta/\\times/\\right 被转义），请改为双反斜杠")
                return


def as_text(value, where, required=False):
    if not isinstance(value, str):
        raise ValueError(f"{where} 必须为字符串")
    if required and not value.strip():
        raise ValueError(f"{where} 不能为空")
    return value


def as_bool(value, where):
    if isinstance(value, bool):
        return value
    if isinstance(value, int) and value in (0, 1):
        return bool(value)
    raise ValueError(f"{where} 必须为布尔值 true/false")


def as_weight(value, where):
    if isinstance(value, bool) or not isinstance(value, int) or value not in WEIGHTS:
        raise ValueError(f"{where} 必须为 1 / 2 / 3")
    return value


def as_choice(value, choices, where):
    if not isinstance(value, str) or value not in choices:
        raise ValueError(f"{where} 必须为 {' / '.join(choices)} 之一，收到：{value!r}")
    return value


def parse_exam_date(value, where):
    if not re.fullmatch(r"\d{4}-\d{2}-\d{2}", value):
        raise ValueError(f"{where} 必须为 YYYY-MM-DD")
    try:
        datetime.strptime(value, "%Y-%m-%d")
    except ValueError:
        raise ValueError(f"{where} 不是合法日期")
    return value


def reject_unknown(obj, allowed, where):
    if not isinstance(obj, dict):
        raise ValueError(f"{where} 必须为 JSON 对象")
    extra = [k for k in obj if k not in allowed]
    if extra:
        raise ValueError(f"{where} 含未知字段：{', '.join(repr(k) for k in extra)}（允许：{', '.join(allowed)}）")


def read_payload(args, required=True):
    file_arg = getattr(args, "file", None)
    stdin_arg = getattr(args, "stdin", False)
    if file_arg and stdin_arg:
        raise ValueError("--file 与 --stdin 只能二选一")
    if not file_arg and not stdin_arg:
        if required:
            raise ValueError("需要输入载荷：请使用 --file <path> 或 --stdin")
        return None
    if file_arg:
        try:
            raw = Path(file_arg).read_text(encoding="utf-8")
        except OSError as exc:
            raise ValueError(f"无法读取输入文件 {file_arg}：{exc}")
    else:
        raw = sys.stdin.buffer.read().decode("utf-8")
    try:
        data = json.loads(raw)
    except json.JSONDecodeError as exc:
        raise ValueError(f"JSON 解析失败：{exc}")
    check_control_chars(data)
    return data


# -------------------- 数据库与课程 --------------------
def prep_paths(course):
    root = Path(course).resolve()
    base = root / "_agent" / "prep"
    return {"root": root, "base": base, "db": base / "prep.db", "assets": base / "assets",
            "views": base / "views", "root_page": root / "练习.html"}


_OPEN_DBS = []


def open_db(course):
    paths = prep_paths(course)
    if not paths["db"].is_file():
        raise ValueError(f"课程库未初始化（未找到 {paths['db']}）。请先运行：prep init --name <课程名>")
    conn = sqlite3.connect(str(paths["db"]))
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    _OPEN_DBS.append(conn)
    return conn, paths


@contextlib.contextmanager
def db_session(course):
    conn, paths = open_db(course)
    try:
        yield conn, paths
    finally:
        _OPEN_DBS.remove(conn)
        conn.close()


def close_open_dbs():
    while _OPEN_DBS:
        conn = _OPEN_DBS.pop()
        with contextlib.suppress(sqlite3.Error):
            conn.close()


def _write_or_raise(path, text, label):
    try:
        write_page(path, text)
    except (OSError, ValueError) as exc:
        raise ValueError(f"{label} {path} 失败：{exc}") from None


def init_course(args):
    paths = prep_paths(args.dir)
    if paths["db"].exists():
        raise ValueError(f"库已存在：{paths['db']}，拒绝覆盖")
    name = as_text(args.name, "--name", required=True)
    check_control_chars(name, "name")
    exam_date = parse_exam_date(args.exam_date, "--exam-date") if args.exam_date is not None else None
    page = fill_template(f"{name} · 待开练", f"{name}　待开练", "", "待开练", "", "", EMPTY_ROOT_HTML)
    paths["assets"].mkdir(parents=True, exist_ok=True)
    paths["views"].mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(str(paths["db"]))
    try:
        conn.executescript(DDL)
        conn.execute("PRAGMA user_version = 3")
        conn.execute("INSERT INTO course(id, name, exam_date, updated_at) VALUES (1, ?, ?, ?)",
                     (name, exam_date, now_utc()))
        conn.commit()
    finally:
        conn.close()
    try:
        _write_or_raise(paths["root_page"], page, "写入根页")
    except ValueError as exc:
        raise ValueError(f"init 已创建数据库，但{exc}。请执行 `prep round show --html` 重建根页；不要重复运行 init。")
    print(json.dumps({"ok": True, "db": "_agent/prep/prep.db",
                      "course": {"name": name, "exam_date": exam_date}}, ensure_ascii=False))
    return 0


def course_dict(conn):
    row = conn.execute("SELECT * FROM course WHERE id = 1").fetchone()
    if row is None:
        raise ValueError("course 表缺少 id=1 行，数据库损坏")
    return {"name": row["name"], "exam_date": row["exam_date"], "exam_notes": row["exam_notes"],
            "preferences": json.loads(row["preferences_json"]), "plan_md": row["plan_md"],
            "updated_at": row["updated_at"]}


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
        print(f"计划：\n{data['plan_md'] or '（无）'}")
    return 0


def cmd_course_set(args):
    payload = read_payload(args)
    reject_unknown(payload, ("name", "exam_date", "exam_notes", "plan_md", "preferences"), "course set")
    conn, _ = open_db(args.dir)
    warnings = []
    current = course_dict(conn)
    updates = {}
    if "name" in payload:
        updates["name"] = as_text(payload["name"], "name", required=True)
    if "exam_date" in payload:
        v = payload["exam_date"]
        updates["exam_date"] = None if v in (None, "") else parse_exam_date(as_text(v, "exam_date"), "exam_date")
    for field in ("exam_notes", "plan_md"):
        if field in payload:
            v = payload[field]
            updates[field] = "" if v is None else as_text(v, field)
    for field in ("name", "exam_notes", "plan_md"):
        if field in updates:
            scan_math_warnings(updates[field], field, warnings)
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
    with conn:
        conn.execute(f"UPDATE course SET {cols} WHERE id = 1", sqlite3_vals)
    result = {"course": course_dict(conn)}
    if warnings:
        result["warnings"] = warnings
    print(json.dumps(result, ensure_ascii=False))
    return 0


# -------------------- 按轮聚合派生纯函数 --------------------
def _local_date(ts):
    dt = datetime.strptime(ts, "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=timezone.utc).astimezone()
    return dt.date()


def derive_point(point, round_rows, today):
    """按 publish_seq 升序聚合该考点全部已批改证据；同轮行顺序完全无关。"""
    today = today or today_local()
    groups = {}
    for r in round_rows:
        if r["result"] in ("未做", "废题"):
            continue
        groups.setdefault(r["round_id"], []).append(r)
    rounds = sorted(groups.items(), key=lambda kv: (kv[1][0]["publish_seq"], kv[0]))

    state = "未测"
    win_rounds = set()
    has_gen_win = False
    slip_count = 0
    active_causes = set()
    last_pass_at = None
    last_activity_at = None
    last_activity_seq = None

    for round_id, rows in rounds:
        has_mistake = any(r["result"] == "有错" for r in rows)
        has_slip = any(r["result"] == "粗心" for r in rows)
        has_main_dep = any(r["is_main"] and r["result"] == "非独立" for r in rows)
        main_wins = [r for r in rows if r["is_main"] and r["result"] == "全对"]
        err_causes = {c for r in rows if r["result"] in ("有错", "粗心") for c in r["causes"]}
        at = rows[0]["graded_at"] or rows[0]["published_at"]
        seq = rows[0]["publish_seq"]

        if has_mistake:
            win_rounds.clear()
            has_gen_win = False
            slip_count = 0
            active_causes.update(err_causes)
            state = "待复测"
            last_activity_at, last_activity_seq = at, seq
        elif has_slip:
            slip_count += 1
            active_causes.update(err_causes)
            if state in ("已过", "初步过"):
                if slip_count >= 2:
                    win_rounds.clear()
                    has_gen_win = False
                    state = "待复测"
            else:
                state = "待复测"
            last_activity_at, last_activity_seq = at, seq
        elif has_main_dep:
            if state == "未测":
                state = "待复测"
            last_activity_at, last_activity_seq = at, seq
        elif main_wins:
            win_rounds.add(round_id)
            if any(not r["is_objective"] for r in main_wins):
                has_gen_win = True
            slip_count = 0
            active_causes.clear()
            last_pass_at = at
            last_activity_at, last_activity_seq = at, seq
            if len(win_rounds) >= 2 or (point["weight"] != 3 and has_gen_win):
                state = "已过"
            else:
                state = "初步过"
        else:
            continue

    reasons = []
    if state == "初步过":
        if point["weight"] == 3:
            reasons.append("核心二验")
        if not has_gen_win:
            reasons.append("客观二验")

    def days(ts):
        return None if ts is None else (today - _local_date(ts)).days

    return {
        "state": state,
        "win_rounds": sorted(win_rounds),
        "win_count": len(win_rounds),
        "has_gen_win": has_gen_win,
        "slip_count": slip_count,
        "active_causes": sorted(active_causes),
        "preliminary_reasons": reasons,
        "last_pass_at": last_pass_at,
        "last_activity_at": last_activity_at,
        "last_activity_seq": last_activity_seq,
        "days_since_pass": days(last_pass_at),
        "days_since_activity": days(last_activity_at),
    }


def load_graded_evidence(conn):
    seqs = [r["publish_seq"] for r in conn.execute(
        "SELECT publish_seq FROM rounds WHERE state = '已批改' ORDER BY publish_seq")]
    rows = conn.execute(
        "SELECT g.*, r.publish_seq, r.graded_at, r.published_at FROM grades g "
        "JOIN rounds r ON r.id = g.round_id WHERE r.state = '已批改' ORDER BY r.publish_seq, g.part_key, g.point_id"
    ).fetchall()
    by_point = {}
    for r in rows:
        item = {"round_id": r["round_id"], "publish_seq": r["publish_seq"], "graded_at": r["graded_at"],
                "published_at": r["published_at"], "part_key": r["part_key"], "point_id": r["point_id"],
                "is_main": r["is_main"], "is_objective": r["is_objective"], "result": r["result"],
                "causes": json.loads(r["causes_json"])}
        by_point.setdefault(r["point_id"], []).append(item)
    return seqs, by_point


def derive_all(conn):
    seqs, by_point = load_graded_evidence(conn)
    today = today_local()
    out = {}
    for p in conn.execute("SELECT * FROM points ORDER BY id"):
        pd = dict(p)
        d = derive_point(pd, by_point.get(pd["id"], []), today)
        seq = d["last_activity_seq"]
        d["rounds_since_activity"] = sum(1 for s in seqs if s > seq) if seq is not None else 0
        out[pd["id"]] = (pd, d)
    return out


def point_view(pd, d):
    item = {
        "id": pd["id"], "chapter": pd["chapter"], "code": pd["code"], "name": pd["name"],
        "criteria": pd["criteria"], "scope": pd["scope"], "weight": pd["weight"],
        "scope_note": pd["scope_note"], "source": pd["source"], "split_from": pd["split_from"],
        "status": pd["status"], "created_at": pd["created_at"],
    }
    item.update({k: d[k] for k in ("state", "preliminary_reasons", "slip_count", "active_causes",
                                   "win_count", "has_gen_win", "days_since_pass", "days_since_activity",
                                   "rounds_since_activity", "last_pass_at", "last_activity_at", "last_activity_seq")})
    return item


# -------------------- 考点与线索 --------------------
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
    with db_session(args.dir) as (conn, _):
        with conn:
            for row in rows:
                cur = conn.execute(
                    "INSERT INTO points(chapter, code, name, criteria, scope, weight, scope_note, source, status, created_at) "
                    "VALUES (?, ?, ?, ?, ?, ?, ?, ?, '有效', ?)",
                    (row["chapter"], row["code"], row["name"], row["criteria"], row["scope"], row["weight"],
                     row["scope_note"], row["source"], now))
                ids.append(cur.lastrowid)
    print(json.dumps({"imported": ids, "warnings": warnings}, ensure_ascii=False))
    return 0


def paper_point_refs(paper):
    """遍历卷面小问，产出 (part_key, point_id, is_main)。"""
    for q in paper.get("questions", []):
        for part in q.get("parts", []):
            for pt in part.get("points", []):
                pid = pt["point_id"] if isinstance(pt["point_id"], int) else parse_id(pt["point_id"], "point_id")
                yield part["key"], pid, bool(pt.get("is_main", True))


def active_round_refs(conn):
    row = conn.execute("SELECT id, paper_json FROM rounds WHERE state = '待批改'").fetchone()
    refs = {}
    if row is not None:
        for part_key, pid, is_main in paper_point_refs(json.loads(row["paper_json"])):
            refs.setdefault(pid, []).append((row["id"], part_key, is_main))
    return refs


def point_has_published_history(conn, pid):
    for row in conn.execute("SELECT paper_json FROM rounds WHERE publish_seq IS NOT NULL"):
        if any(p == pid for _, p, _ in paper_point_refs(json.loads(row["paper_json"]))):
            return True
    return False


def point_detail(conn, pid):
    recent = []
    rounds = conn.execute(
        "SELECT id, paper_json FROM rounds WHERE publish_seq IS NOT NULL ORDER BY publish_seq DESC").fetchall()
    for r in rounds:
        paper = json.loads(r["paper_json"])
        for qi, q in enumerate(paper.get("questions", []), 1):
            for part in q.get("parts", []):
                if any(p == pid for _, p, _ in [(part["key"], pt["point_id"], pt.get("is_main")) for pt in part.get("points", [])]):
                    stem = (q.get("stem") or "").strip()
                    recent.append({
                        "round_id": r["id"], "question_index": qi, "question_key": q.get("key", ""),
                        "question_title": q.get("title", ""), "part_key": part["key"],
                        "prompt": part.get("prompt", ""), "stem_summary": stem[:120] + ("…" if len(stem) > 120 else ""),
                    })
                    if len(recent) >= 3:
                        break
            if len(recent) >= 3:
                break
        if len(recent) >= 3:
            break
    err = conn.execute(
        "SELECT g.round_id, g.part_key, g.result, g.causes_json, g.analysis_md FROM grades g "
        "JOIN rounds r ON r.id = g.round_id WHERE g.point_id = ? AND g.result IN ('有错', '粗心') "
        "ORDER BY r.publish_seq DESC LIMIT 1", (pid,)).fetchone()
    last_error = None
    if err is not None:
        last_error = {"round_id": err["round_id"], "part_key": err["part_key"], "result": err["result"],
                      "causes": json.loads(err["causes_json"]), "analysis_md": err["analysis_md"]}
    return {"recent_questions": recent, "last_error": last_error}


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
    conn, _ = open_db(args.dir)
    derived_before = derive_all(conn)
    refs = active_round_refs(conn)
    warnings = []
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
    with conn:
        for pid, new in plans:
            conn.execute(
                "UPDATE points SET chapter=?, code=?, name=?, criteria=?, scope=?, weight=?, scope_note=?, source=?, status=? "
                "WHERE id=?",
                (new["chapter"], new["code"], new["name"], new["criteria"], new["scope"], new["weight"],
                 new["scope_note"], new["source"], new["status"], pid))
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
    print(json.dumps({"updated": len(plans), "warnings": warnings, "state_changes": changes}, ensure_ascii=False))
    return 0


def cmd_point_split(args):
    pid = parse_id(args.id, "考点 ID")
    data = read_payload(args)
    if not isinstance(data, list) or len(data) < 2:
        raise ValueError("point split 输入必须为至少 2 个子点的 JSON 数组")
    conn, _ = open_db(args.dir)
    parent = conn.execute("SELECT * FROM points WHERE id = ?", (pid,)).fetchone()
    if parent is None:
        raise ValueError(f"考点 p{pid} 不存在")
    if parent["status"] != "有效":
        raise ValueError(f"考点 p{pid} 状态为 {parent['status']}，仅 '有效' 源点可拆分")
    refs = active_round_refs(conn)
    if pid in refs:
        r_id, part_key, _ = refs[pid][0]
        raise ValueError(f"考点 p{pid} 被待批改轮次 r{r_id} 的小问 {part_key} 引用，禁止拆分")
    warnings, children = [], []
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
    with conn:
        for child in children:
            cur = conn.execute(
                "INSERT INTO points(chapter, code, name, criteria, scope, weight, scope_note, source, split_from, status, created_at) "
                "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, '有效', ?)",
                (child["chapter"], child["code"], child["name"], child["criteria"], child["scope"], child["weight"],
                 child["scope_note"], child["source"], pid, now))
            new_ids.append(cur.lastrowid)
        conn.execute("UPDATE points SET status = '已拆分' WHERE id = ?", (pid,))
    result = {"parent_id": pid, "children": new_ids, "affected_clues": affected, "parent_active_causes": parent_causes}
    if warnings:
        result["warnings"] = warnings
    print(json.dumps(result, ensure_ascii=False))
    return 0


def cmd_point_delete(args):
    pid = parse_id(args.id, "考点 ID")
    conn, _ = open_db(args.dir)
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
    with conn:
        conn.execute("DELETE FROM points WHERE id = ?", (pid,))
    print(json.dumps({"deleted": pid}, ensure_ascii=False))
    return 0


def cmd_clue_add(args):
    data = read_payload(args)
    if not isinstance(data, list) or not data:
        raise ValueError("clue add 输入必须为非空 JSON 数组")
    conn, _ = open_db(args.dir)
    now = now_utc()
    rows, warnings = [], []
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
    ids = []
    with conn:
        for row in rows:
            cur = conn.execute(
                "INSERT INTO clues(point_id, chapter, content, source, resolved, resolution, created_at) "
                "VALUES (?, ?, ?, ?, 0, '', ?)", row)
            ids.append(cur.lastrowid)
    result = {"added": ids}
    if warnings:
        result["warnings"] = warnings
    print(json.dumps(result, ensure_ascii=False))
    return 0


def clue_view(row):
    return {"id": row["id"], "point_id": row["point_id"], "chapter": row["chapter"], "content": row["content"],
            "source": row["source"], "resolved": row["resolved"], "resolution": row["resolution"],
            "created_at": row["created_at"]}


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
    conn, _ = open_db(args.dir)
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
    with conn:
        for cid, resolution in plans:
            conn.execute("UPDATE clues SET resolved = 1, resolution = ? WHERE id = ?", (resolution, cid))
    print(json.dumps({"resolved": [cid for cid, _ in plans]}, ensure_ascii=False))
    return 0


# -------------------- 轮次卷面：资产、规范化、原列表门禁 --------------------
def _check_image_suffix(path, where):
    if path.suffix.lower() not in MIME:
        raise ValueError(
            f"{where} 图片格式不受支持：{path.suffix or '(无扩展名)'}（支持 .png/.jpg/.jpeg/.webp/.gif）")


def _cleanup_assets(created):
    for p in created:
        with contextlib.suppress(OSError):
            p.unlink()


def store_asset(paths, raw, where="图片", created=None):
    if not isinstance(raw, str) or not raw.strip():
        raise ValueError(f"{where} 路径必须为非空字符串")
    p = Path(raw)
    if not p.is_absolute():
        candidate = p if p.is_file() else paths["root"] / p
        if candidate.is_file():
            p = candidate
    if p.is_file():
        _check_image_suffix(p, where)
        data = p.read_bytes()
        fname = hashlib.sha256(data).hexdigest()[:16] + p.suffix.lower()
        dest = paths["assets"] / fname
        if not dest.exists():
            paths["assets"].mkdir(parents=True, exist_ok=True)
            dest.write_bytes(data)
            if created is not None:
                created.append(dest)
        return fname
    if Path(raw).name == raw and (paths["assets"] / raw).is_file():
        _check_image_suffix(Path(raw), where)
        return raw
    raise ValueError(f"{where} 文件不存在：{raw}")


def process_refs(paths, value, where, created=None):
    if value is None:
        return []
    if isinstance(value, str):
        items = [value]
    elif isinstance(value, list):
        items = value
    else:
        raise ValueError(f"{where} 必须为字符串或字符串数组")
    return [store_asset(paths, item, f"{where}[{k}]", created) for k, item in enumerate(items)]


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
        raise ValueError("整卷发布至少需要 1 个 is_main=true 的主测考点")


def paper_part_keys(paper):
    return [part["key"] for q in paper.get("questions", []) for part in q.get("parts", [])]


def draft_reminder(part_keys):
    return (f"本卷小问键：{', '.join(part_keys)}（共 {len(part_keys)} 个）。请对计算/算法/代码类小问独立验算；"
            "修改草稿后须重新验算。发布前核对全部引用考点有效、主测考点为 '考内' 且 criteria 非空。")


def _draft_response(rid, paper, warnings):
    keys = paper_part_keys(paper)
    return {"round_id": rid, "state": "草稿", "parts": keys, "warnings": warnings, "reminder": draft_reminder(keys)}


def round_view(row):
    return {"id": row["id"], "title": row["title"], "state": row["state"], "publish_seq": row["publish_seq"],
            "created_at": row["created_at"], "published_at": row["published_at"], "graded_at": row["graded_at"]}


def cmd_round_draft(args):
    payload = read_payload(args)
    reject_unknown(payload, ("title", "questions"), "round draft")
    if "title" not in payload or "questions" not in payload:
        raise ValueError("round draft 必须提供 title 与 questions")
    title = as_text(payload["title"], "title", required=True)
    warnings, created = [], []
    scan_math_warnings(title, "title", warnings)
    with db_session(args.dir) as (conn, paths):
        try:
            paper = normalize_questions(paths, payload["questions"], warnings, created)
            validate_paper(conn, paper)
            with conn:
                cur = conn.execute("INSERT INTO rounds(title, state, paper_json, created_at) VALUES (?, '草稿', ?, ?)",
                                   (title, json.dumps(paper, ensure_ascii=False), now_utc()))
                rid = cur.lastrowid
        except BaseException:
            _cleanup_assets(created)
            raise
    print(json.dumps(_draft_response(rid, paper, warnings), ensure_ascii=False))
    return 0


def cmd_round_update(args):
    rid = parse_id(args.id, "轮次 ID")
    payload = read_payload(args)
    reject_unknown(payload, ("title", "questions"), "round update")
    if "title" not in payload and "questions" not in payload:
        raise ValueError("round update 至少提供 title 或 questions 之一")
    warnings, created = [], []
    with db_session(args.dir) as (conn, paths):
        row = conn.execute("SELECT * FROM rounds WHERE id = ?", (rid,)).fetchone()
        if row is None:
            raise ValueError(f"轮次 r{rid} 不存在")
        if row["state"] != "草稿":
            raise ValueError(f"轮次 r{rid} 状态为 {row['state']}，仅草稿可修改")
        title = row["title"]
        paper = json.loads(row["paper_json"])
        if "title" in payload:
            title = as_text(payload["title"], "title", required=True)
            scan_math_warnings(title, "title", warnings)
        try:
            if "questions" in payload:
                paper = normalize_questions(paths, payload["questions"], warnings, created)
                validate_paper(conn, paper)
            with conn:
                conn.execute("UPDATE rounds SET title = ?, paper_json = ? WHERE id = ?",
                             (title, json.dumps(paper, ensure_ascii=False), rid))
        except BaseException:
            _cleanup_assets(created)
            raise
    print(json.dumps(_draft_response(rid, paper, warnings), ensure_ascii=False))
    return 0


def pick_root_round(conn):
    active = conn.execute("SELECT * FROM rounds WHERE state = '待批改' LIMIT 1").fetchone()
    if active is not None:
        return active
    return conn.execute(
        "SELECT * FROM rounds WHERE state = '已批改' ORDER BY publish_seq DESC LIMIT 1").fetchone()


def _page_failure(action, target, exc):
    return PageError(
        f"{action} 已提交到数据库，但写入页面 {target} 失败：{exc}。请执行 `prep round show --html`（重建根页）"
        f"或 `prep round show <id> --html`（重建指定轮历史页及必要根页）恢复页面；不要重复提交本命令。")


def refresh_root(conn, paths, action):
    try:
        page = render_root_html(conn, paths)
        write_page(paths["root_page"], page)
    except (OSError, ValueError) as exc:
        raise _page_failure(action, paths["root_page"], exc)


def cmd_round_publish(args):
    rid = parse_id(args.id, "轮次 ID")
    conn, paths = open_db(args.dir)
    row = conn.execute("SELECT * FROM rounds WHERE id = ?", (rid,)).fetchone()
    if row is None:
        raise ValueError(f"轮次 r{rid} 不存在")
    if row["state"] != "草稿":
        raise ValueError(f"轮次 r{rid} 状态为 {row['state']}，仅草稿可发布")
    paper = json.loads(row["paper_json"])
    warnings = []
    with conn:
        other = conn.execute("SELECT id FROM rounds WHERE state = '待批改' AND id != ?", (rid,)).fetchone()
        if other is not None:
            raise ValueError(f"已存在待批改轮次 r{other['id']}，同时最多 1 份待批改（请先完成该轮批改或撤回）")
        validate_paper(conn, paper)
        seq = conn.execute("SELECT COALESCE(MAX(publish_seq), 0) + 1 FROM rounds").fetchone()[0]
        now = now_utc()
        conn.execute("UPDATE rounds SET state = '待批改', publish_seq = ?, published_at = ? WHERE id = ?",
                     (seq, now, rid))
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
    row = conn.execute("SELECT * FROM rounds WHERE id = ?", (rid,)).fetchone()
    if row is None:
        raise ValueError(f"轮次 r{rid} 不存在")
    if row["state"] == "已批改":
        raise ValueError(f"轮次 r{rid} 已批改，禁止删除（已批改历史须永久保留）")
    with conn:
        conn.execute("DELETE FROM rounds WHERE id = ?", (rid,))
    refresh_root(conn, paths, f"round delete r{rid}")
    nxt = pick_root_round(conn)
    print(json.dumps({"deleted": rid, "root_round_id": nxt["id"] if nxt is not None else None}, ensure_ascii=False))
    return 0


# -------------------- 批改：判定校验、首次全量、封闭域局部改判 --------------------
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
            all_skip = all(r["result"] in ("未做", "废题") for r in rows)
            white = any(r["result"] == "有错" and not r["causes"] for r in rows)
            if not (all_skip or white):
                raise ValueError(f"小问 {pkey} 缺少作答：answer_text 或 answer_refs 至少一项非空（整问 未做/废题 或白卷 有错 causes=[] 除外）")


def load_round_rows(conn, rid):
    rows_by_part = {}
    for r in conn.execute("SELECT * FROM grades WHERE round_id = ? ORDER BY part_key, point_id", (rid,)):
        rows_by_part.setdefault(r["part_key"], []).append({
            "point_id": r["point_id"], "is_main": r["is_main"], "is_objective": r["is_objective"],
            "answer_text": r["answer_text"], "answer_refs": json.loads(r["answer_refs_json"]),
            "result": r["result"], "causes": json.loads(r["causes_json"]), "analysis_md": r["analysis_md"],
        })
    return rows_by_part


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
    with conn:
        if is_first:
            for pkey, rows in rows_by_part.items():
                for r in rows:
                    conn.execute(
                        "INSERT INTO grades(round_id, part_key, point_id, is_main, is_objective, answer_text, "
                        "answer_refs_json, result, causes_json, analysis_md) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                        (rid, pkey, r["point_id"], r["is_main"], r["is_objective"], r["answer_text"],
                         json.dumps(r["answer_refs"], ensure_ascii=False), r["result"],
                         json.dumps(r["causes"], ensure_ascii=False), r["analysis_md"]))
            conn.execute("UPDATE rounds SET state = '已批改', graded_at = ? WHERE id = ? AND state = '待批改'", (now, rid))
        else:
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
        row = conn.execute("SELECT * FROM rounds WHERE id = ?", (rid,)).fetchone()
        if row is None:
            raise ValueError(f"轮次 r{rid} 不存在")
        if row["state"] == "草稿":
            raise ValueError(f"轮次 r{rid} 为草稿，拒绝批改；请先执行 round publish")
        paper = json.loads(row["paper_json"])
        try:
            graded_parts = submit_grade(conn, paths, row, paper, parts_in, warnings, created)
        except BaseException:
            _cleanup_assets(created)
            raise
        action = f"round grade r{rid}"
        try:
            write_page(paths["views"] / f"r{rid}.html", render_round_html(conn, paths, rid))
        except (OSError, ValueError) as exc:
            raise _page_failure(action, paths["views"] / f"r{rid}.html", exc)
        root_updated = False
        root = pick_root_round(conn)
        if root is not None and root["id"] == rid:
            refresh_root(conn, paths, action)
            root_updated = True
    print(json.dumps({"round_id": rid, "state": "已批改", "graded_parts": graded_parts,
                      "view_page": f"_agent/prep/views/r{rid}.html", "root_updated": root_updated,
                      "warnings": warnings}, ensure_ascii=False))
    return 0


# -------------------- 富文本词法解析与 HTML 渲染 --------------------
def esc(text):
    return html.escape("" if text is None else str(text), quote=True)


def math_span(content, block):
    return f'<span class="math" data-block="{1 if block else 0}">{esc(content)}</span>'


def _escaped(text, idx):
    n, j = 0, idx - 1
    while j >= 0 and text[j] == "\\":
        n += 1
        j -= 1
    return n % 2 == 1


def inline(text):
    """行内优先级：行内代码 `...` → \\(...\\) → $...$ → **加粗** → 普通文本（严格转义）。"""
    out, i, n = [], 0, len(text)
    while i < n:
        c = text[i]
        if c == "\\" and i + 1 < n and text[i + 1] == "$":
            out.append("$")
            i += 2
            continue
        if c == "`":
            j = text.find("`", i + 1)
            if j != -1:
                out.append("<code>" + esc(text[i + 1:j]) + "</code>")
                i = j + 1
                continue
        if c == "\\" and i + 1 < n and text[i + 1] == "(" and not _escaped(text, i):
            j = text.find("\\)", i + 2)
            if j != -1:
                out.append(math_span(text[i + 2:j], False))
                i = j + 2
                continue
        if c == "$":
            if i + 1 < n and text[i + 1] == "$":
                out.append("$")
                i += 1
                continue
            if (i == 0 or text[i - 1] != "$") and i + 1 < n and not text[i + 1].isspace():
                close, line_end = -1, text.find("\n", i + 1)
                if line_end == -1:
                    line_end = n
                for j in range(i + 1, line_end):
                    if text[j] == "$" and not (j + 1 < n and text[j + 1] == "$") \
                            and not text[j - 1].isspace() and not _escaped(text, j):
                        close = j
                        break
                if close != -1:
                    out.append(math_span(text[i + 1:close], False))
                    i = close + 1
                    continue
            out.append("$")
            i += 1
            continue
        if c == "*" and i + 1 < n and text[i + 1] == "*":
            j = text.find("**", i + 2)
            if j != -1:
                out.append("<strong>" + inline(text[i + 2:j]) + "</strong>")
                i = j + 2
                continue
            out.append("**")
            i += 2
            continue
        out.append(esc(c))
        i += 1
    return "".join(out)


def _is_table_sep(line):
    s = line.strip()
    if "|" not in s:
        return False
    cells = [c.strip() for c in s.strip("|").split("|")]
    return all(re.fullmatch(r":?-{3,}:?", c) for c in cells)


def _split_table_row(line):
    s = line.strip()
    if s.startswith("|"):
        s = s[1:]
    if s.endswith("|"):
        s = s[:-1]
    return [c.strip() for c in s.split("|")]


def _parse_table(lines, i, caption_html):
    header = _split_table_row(lines[i])
    rows, i = [], i + 2
    while i < len(lines) and lines[i].strip() and "|" in lines[i]:
        rows.append(_split_table_row(lines[i]))
        i += 1
    head_html = "".join("<th>" + inline(c) + "</th>" for c in header)
    body_html = "".join("<tr>" + "".join("<td>" + inline(c) + "</td>" for c in row) + "</tr>" for row in rows)
    cap = f'<div class="cap">{caption_html}</div>' if caption_html is not None else ""
    return f'<div class="tbl">{cap}<table><thead><tr>{head_html}</tr></thead><tbody>{body_html}</tbody></table></div>', i


def rich_blocks(text):
    """块级优先级：围栏代码块 → 块级 $$...$$ → 表格/列表/普通段落（空行分段，块内空行不切断）。"""
    lines = (text or "").replace("\r\n", "\n").replace("\r", "\n").split("\n")
    blocks, table_buf, i, n = [], [], 0, len(lines)

    def flush_tables():
        nonlocal table_buf
        if table_buf:
            blocks.append(("table", f'<div class="tables">{"".join(table_buf)}</div>' if len(table_buf) > 1 else table_buf[0]))
            table_buf = []

    while i < n:
        line, s = lines[i], lines[i].strip()
        if not s:
            i += 1
            continue
        if s.startswith("```"):
            flush_tables()
            code, i = [], i + 1
            while i < n and not lines[i].strip().startswith("```"):
                code.append(lines[i])
                i += 1
            if i < n:
                i += 1
            blocks.append(("code", "<pre><code>" + esc("\n".join(code)) + "</code></pre>"))
            continue
        if s.startswith("$$"):
            flush_tables()
            rest = s[2:]
            if "$$" in rest:
                k = rest.index("$$")
                blocks.append(("math", math_span(rest[:k].strip(), True)))
                tail, i = rest[k + 2:], i + 1
            else:
                buf, i = [rest], i + 1
                while i < n and "$$" not in lines[i]:
                    buf.append(lines[i])
                    i += 1
                tail = ""
                if i < n:
                    k = lines[i].index("$$")
                    buf.append(lines[i][:k])
                    tail = lines[i][k + 2:]
                    i += 1
                    blocks.append(("math", math_span("\n".join(buf).strip(), True)))
                else:
                    blocks.append(("p", "<p>" + inline("$$" + "\n".join(buf)) + "</p>"))
                    continue
            if tail.strip():
                blocks.append(("p", "<p>" + inline(tail.strip()) + "</p>"))
            continue
        if "|" not in line and s.endswith(("：", ":")) and i + 1 < n and "|" in lines[i + 1] \
                and i + 2 < n and _is_table_sep(lines[i + 2]):
            tbl, i = _parse_table(lines, i + 1, inline(s))
            table_buf.append(tbl)
            continue
        if "|" in line and i + 1 < n and _is_table_sep(lines[i + 1]):
            tbl, i = _parse_table(lines, i, None)
            table_buf.append(tbl)
            continue
        if re.match(r"^\s*-\s+", line):
            flush_tables()
            items = []
            while i < n and re.match(r"^\s*-\s+", lines[i]):
                items.append("<li>" + inline(re.sub(r"^\s*-\s+", "", lines[i], count=1)) + "</li>")
                i += 1
            blocks.append(("ul", "<ul>" + "".join(items) + "</ul>"))
            continue
        para, i = [line], i + 1
        while i < n:
            nxt = lines[i]
            ns = nxt.strip()
            if not ns or ns.startswith("```") or ns.startswith("$$") or re.match(r"^\s*-\s+", nxt):
                break
            if "|" in nxt and i + 1 < n and _is_table_sep(lines[i + 1]):
                break
            para.append(nxt)
            i += 1
        flush_tables()
        blocks.append(("p", "<p>" + inline("\n".join(para)) + "</p>"))
    flush_tables()
    return blocks


def rich(text):
    return "".join(h for _, h in rich_blocks(text))


def rich_fold_answer(text):
    """长标答折叠：仅在顶层普通段落空行处切分；无空行超长整体折叠。"""
    blocks = rich_blocks(text)
    body = "".join(h for _, h in blocks)
    if len(text or "") <= 200:
        return body
    split = next((k for k in range(1, len(blocks)) if blocks[k - 1][0] == "p"), None)
    if split is None:
        return "<details><summary>查看完整标答</summary>" + body + "</details>"
    head = "".join(h for _, h in blocks[:split])
    tail = "".join(h for _, h in blocks[split:])
    return head + "<details><summary>完整推导</summary>" + tail + "</details>"


def asset_data_uri(paths, filename):
    if Path(filename).name != filename:
        raise ValueError(f"非法附件文件名：{filename}")
    p = paths["assets"] / filename
    mime = MIME.get(p.suffix.lower())
    if not mime:
        raise ValueError(f"不支持的图片格式：{filename}")
    if not p.is_file():
        raise ValueError(f"附件不存在：{filename}")
    return f"data:{mime};base64," + base64.b64encode(p.read_bytes()).decode("ascii")


def figure_button(paths, filename, alt):
    try:
        uri = asset_data_uri(paths, filename)
    except ValueError:
        return f'<p class="erratum">附件缺失：{esc(filename)}（{esc(alt)}）</p>'
    return f'<button class="figure" type="button"><img src="{uri}" alt="{esc(alt)}"></button>'


def fmt_time(ts):
    if not ts:
        return ""
    return datetime.strptime(ts, "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=timezone.utc).astimezone().strftime("%Y-%m-%d %H:%M")


def controls_html(mode):
    opts = '<option value="">全部小问</option>' + "".join(
        f'<option value="{esc(tok)}">{esc(label)}</option>' for tok, label in FILTER_OPTIONS)
    sel = f'<select id="filter-select">{opts}</select>'
    if mode == "评阅":
        return '<button id="switcher" type="button">查看试卷</button>' + sel
    if mode == "错题本":
        return sel
    return ""


def fill_template(title, heading, time_text, mode, controls, nav, content):
    try:
        tpl = TEMPLATE_PATH.read_text(encoding="utf-8")
        katex = KATEX_PATH.read_text(encoding="utf-8")
    except OSError as exc:
        raise ValueError(f"无法读取页面模板或 KaTeX：{exc}")
    reps = {"@@title@@": esc(title), "@@heading@@": esc(heading), "@@time@@": esc(time_text), "@@mode@@": esc(mode),
            "@@controls@@": controls, "@@nav@@": nav, "@@math@@": "<script>" + katex + "</script>", "@@content@@": content}
    return re.sub(r"@@(title|heading|time|mode|controls|nav|math|content)@@", lambda m: reps[m.group(0)], tpl)


def write_page(path, text):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=str(path.parent), prefix=".prep-tmp-", suffix=".html")
    try:
        with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as f:
            f.write(text)
        os.replace(tmp, str(path))
    except BaseException:
        with contextlib.suppress(OSError):
            os.unlink(tmp)
        raise


def points_map(conn):
    return {r["id"]: dict(r) for r in conn.execute("SELECT * FROM points")}


def order_part_rows(part, rows):
    by_pid = {r["point_id"]: r for r in rows}
    ordered = [by_pid[pt["point_id"]] for pt in part["points"] if pt["point_id"] in by_pid]
    seen = {r["point_id"] for r in ordered}
    return ordered + [r for r in rows if r["point_id"] not in seen]


def render_assessment(paths, pmap, part, rows):
    verdicts = []
    for r in rows:
        name = pmap.get(r["point_id"], {}).get("name", f"p{r['point_id']}")
        tags = "".join(f'<span class="cause-tag">错因：{esc(c)}</span>' for c in r["causes"])
        verdicts.append(f'<span class="verdict {R_CLASS[r["result"]]}"><span class="v-point">{esc(name)}</span>'
                        f'<span class="badge">{esc(r["result"])}</span>{tags}</span>')
    sample = rows[0]
    refs_html = "".join(figure_button(paths, fn, f"答卷 {k + 1}") for k, fn in enumerate(sample["answer_refs"]))
    corr = part.get("correction") or {}
    eff_answer = corr.get("answer", part.get("answer", ""))
    eff_rubric = corr.get("rubric", part.get("rubric", ""))
    erratum = f'<div class="erratum">勘误：{esc(corr["erratum"])}</div>' if corr.get("erratum") else ""
    rubric_html = f'<div class="rich"><p><strong>采分点：</strong></p>{rich(eff_rubric)}</div>' if eff_rubric.strip() else ""
    return ('<div class="assessment"><div class="verdicts">' + "".join(verdicts) + '</div><div class="pair">'
            f'<div><small>你的作答</small><div class="rich">{rich(sample["answer_text"])}</div>{refs_html}</div>'
            f'<div><small>标准答案</small>{erratum}<div class="rich">{rich_fold_answer(eff_answer)}</div>{rubric_html}</div>'
            '</div>'
            f'<div class="analysis"><small>解析</small><div class="rich">{rich(sample["analysis_md"])}</div></div>'
            '</div>')


def render_article(paths, pmap, q, qid, h2_text, rows_by_part=None, sid_prefix=""):
    parts_html, sub_nav = [], []
    for pi, part in enumerate(q.get("parts", []), 1):
        sid = f"p-{sid_prefix}{part['key']}"
        attrs, assessment = "", ""
        if rows_by_part is not None:
            rows = order_part_rows(part, rows_by_part.get(part["key"], []))
            tokens = []
            for r in rows:
                tokens.append(f"r:{r['result']}")
                tokens.extend(f"c:{c}" for c in r["causes"])
            attrs = f' data-filters="{esc(" ".join(dict.fromkeys(tokens)))}"'
            assessment = render_assessment(paths, pmap, part, rows)
        parts_html.append(
            f'<section class="part" id="{esc(sid)}"{attrs}><b>({pi})</b><div class="part-body">'
            f'<div class="rich">{rich(part.get("prompt", ""))}</div>{assessment}</div></section>')
        sub_nav.append(f'<a class="sub" href="#{esc(sid)}">({pi})</a>')
    figs = "".join(figure_button(paths, img, f"题图 {k + 1}") for k, img in enumerate(q.get("images", [])))
    art = (f'<article id="{esc(qid)}"><h2>{esc(h2_text)}</h2>'
           f'<div class="rich">{rich(q.get("stem", ""))}</div>{figs}{"".join(parts_html)}</article>')
    return art, sub_nav


def _render_round_articles(paths, pmap, paper, rows_by_part=None, sid_prefix=""):
    articles, nav = [], []
    for qi, q in enumerate(paper.get("questions", []), 1):
        qid = f"q{qi}"
        h2 = f"第 {qi} 题" + (f"：{q['title']}" if q.get("title") else "")
        art, subs = render_article(paths, pmap, q, qid, h2, rows_by_part, sid_prefix)
        articles.append(art)
        nav.append(f'<a href="#{qid}">第 {qi} 题</a>' + "".join(subs))
    return "".join(articles), "".join(nav)


def render_round_page(conn, paths, row, review=False):
    course = course_dict(conn)
    paper = json.loads(row["paper_json"])
    rows_by_part = load_round_rows(conn, row["id"]) if review else None
    content, nav = _render_round_articles(paths, points_map(conn), paper, rows_by_part)
    mode = "评阅" if review else "试卷"
    ts = row["graded_at"] or row["published_at"] if review else row["published_at"]
    return fill_template(f"{course['name']} · 第 {row['id']} 轮",
                         f"{course['name']}　第 {row['id']} 轮：{row['title']}",
                         fmt_time(ts), mode, controls_html(mode), nav, content)


def render_root_html(conn, paths):
    course = course_dict(conn)
    root = pick_root_round(conn)
    if root is None:
        return fill_template(f"{course['name']} · 待开练", f"{course['name']}　待开练", "", "待开练", "", "",
                             EMPTY_ROOT_HTML)
    return render_round_page(conn, paths, root, review=root["state"] != "待批改")


def render_round_html(conn, paths, rid):
    row = conn.execute("SELECT * FROM rounds WHERE id = ?", (rid,)).fetchone()
    if row is None:
        raise ValueError(f"轮次 r{rid} 不存在")
    if row["state"] == "草稿":
        raise ValueError(f"轮次 r{rid} 为草稿，无法生成页面")
    return render_round_page(conn, paths, row, review=row["state"] != "待批改")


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


# -------------------- 进度状态与导出 --------------------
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
            for part in q.get("parts", []):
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
                out.append({"round": dict(r), "qi": qi, "question": q, "part": part, "rows": rows})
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


def render_mistakes_html(conn, paths, items):
    course = course_dict(conn)
    pmap = points_map(conn)
    articles, nav = [], []
    for k, it in enumerate(items, 1):
        r, q, part, rows = it["round"], it["question"], it["part"], it["rows"]
        qid = f"m{k}"
        h2 = f"第 {r['id']} 轮 · 第 {it['qi']} 题" + (f"：{q['title']}" if q.get("title") else "") + f" · 小问 {part['key']}"
        art, subs = render_article(paths, pmap, {"stem": q.get("stem", ""), "images": q.get("images", []), "parts": [part]},
                                   qid, h2, {part["key"]: rows}, sid_prefix=f"{qid}-")
        articles.append(art)
        nav.append(f'<a href="#{qid}">错题 {k}</a>' + "".join(subs))
    content = "".join(articles) or '<div class="empty-state"><h2>暂无错题</h2><p>当前没有仍未消除的错题。</p></div>'
    return fill_template(f"{course['name']} · 错题汇总", f"{course['name']}　错题汇总", fmt_time(now_utc()),
                         "错题本", controls_html("错题本"), "".join(nav), content)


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


# -------------------- guide 内置可端到端串行样例（通用工科/理科：斜面受力与匀变速运动） --------------------
GUIDE_POINTS = [
    {"chapter": "第1章 力学基础", "code": "1.1", "name": "受力分析与牛顿第二定律",
     "criteria": "给定质点受力条件，能正确隔离受力并列出牛顿第二定律方程求解加速度",
     "scope": "考内", "weight": 3, "source": "通用教材 1.1"},
    {"chapter": "第1章 力学基础", "code": "1.2", "name": "匀变速直线运动公式",
     "criteria": "给定初速度、加速度与位移条件，能独立选用运动学公式求出时间与速度",
     "scope": "考内", "weight": 2, "source": "通用教材 1.2"},
]
GUIDE_DRAFT = {
    "title": "斜面受力与匀变速运动",
    "questions": [{
        "key": "q1", "title": "斜面上的滑块运动",
        "stem": r"质量 $m = 2\text{ kg}$ 的滑块从倾角 $\theta = 30^\circ$ 的光滑斜面顶端由静止下滑，斜面长 $L = 4\text{ m}$，取 $g = 10\text{ m/s}^2$。",
        "parts": [
            {"key": "q1.1", "prompt": "列出滑块沿斜面与垂直斜面两个方向的受力方程，求滑块沿斜面下滑的加速度大小与方向。",
             "points": [{"point_id": 1, "is_main": True, "is_objective": False}],
             "answer": r"取沿斜面向下为正，沿斜面方向 $mg\sin\theta = ma$，垂直斜面方向 $N - mg\cos\theta = 0$，解得 $a = g\sin\theta = 5\text{ m/s}^2$，方向沿斜面向下。",
             "rubric": "沿斜面与垂直斜面两个方向的受力方程均完整正确，加速度大小与方向均准确。"},
            {"key": "q1.2", "prompt": "说明滑块下滑过程加速度是否恒定，并列式写出代入过程，求滑块滑到底端所用的时间与到达底端时的速度大小（结果保留两位小数）。",
             "points": [{"point_id": 2, "is_main": True, "is_objective": False},
                        {"point_id": 1, "is_main": False, "is_objective": False}],
             "answer": r"下滑过程中重力与支持力的合力 $mg\sin\theta$ 恒定，故加速度 $a = 5\text{ m/s}^2$ 恒定。由 $L = \frac{1}{2}at^2$ 得 $t = \sqrt{2L/a} = \sqrt{8/5} \approx 1.26\text{ s}$，由 $v = at$ 得 $v = 5\sqrt{8/5} \approx 6.32\text{ m/s}$。",
             "rubric": "依据合力恒定说明加速度恒定；公式与代入过程正确；最终时间与速度按精确值保留两位小数（t = 1.26 s，v = 6.32 m/s）。"},
        ],
    }],
}
GUIDE_GRADE = {
    "parts": [
        {"part": "q1.1", "answer_text": "取沿斜面向下为正，沿斜面 mg sinθ = ma，垂直斜面 N - mg cosθ = 0，故 a = 5 m/s²，方向沿斜面向下。",
         "result": "全对", "causes": [],
         "analysis_md": "两个方向的受力方程均完整正确，加速度大小和方向与受力分析一致。"},
        {"part": "q1.2", "answer_text": "合力恒定故 a = 5 m/s² 恒定。由 L = 1/2 a t² 得 t = √(8/5) ≈ 1.26 s；v = at = 5 × 1.26 = 6.30 m/s。",
         "results": [{"point_id": 1, "result": "全对", "causes": []},
                     {"point_id": 2, "result": "粗心", "causes": ["计算"]}],
         "analysis_md": "依据合力恒定判断匀加速与运动学列式均正确，但计算速度时直接代入已舍入的 t = 1.26 s 得到 6.30 m/s，偏离精确值 6.32 m/s。\n\n多步计算保留中间精确值或至少多留一位有效数字，仅在最终结论处统一舍入。"},
    ],
}
GUIDE_REGRADE = {
    "parts": [{
        "part": "q1.2",
        "correction": {"rubric": "依据合力恒定说明加速度恒定；公式与代入过程正确；按精确值算得 6.32 m/s 或按已舍入 t = 1.26 s 算得 6.30 m/s 均给全对。",
                       "erratum": "原采分点未放行两步间合理舍入，现补充中间舍入等价口径，原题干与精确标答不变。"},
        "results": [{"point_id": 2, "result": "全对", "causes": []}],
        "analysis_md": "复核采分口径后，题面仅要求结果保留两位小数、未强制保留中间精确值，代入 t = 1.26 s 算得 6.30 m/s 属合理近似，点 2 改判全对，点 1 保持全对。\n\n后续遇闭卷多步计算时仍建议保留中间根式或多位小数，避免与其他严格口径冲突。",
    }],
}
GUIDE_COURSE_SET = {
    "name": "通用力学与运动学复习",
    "exam_date": "2026-12-30",
    "exam_notes": "闭卷笔试，覆盖受力分析、牛顿运动定律与匀变速直线运动。",
    "plan_md": "第1周：受力分析与牛顿第二定律；第2周：匀变速直线运动与综合题。",
    "preferences": ["每次练习 3 个小问", "先讲评错因再出下一轮"],
}
GUIDE_CLUE_ADD = [
    {"content": "斜面摩擦系数是否纳入本次考试范围待确认", "chapter": "第1章 力学基础",
     "point_id": 1, "source": "课堂板书"},
]
GUIDE_CLUE_RESOLVE = [
    {"id": 1, "resolution": "已对照考纲确认：本次仅考光滑斜面，摩擦力不计。"},
]
GUIDE_POINT_UPDATE = [
    {"id": 2, "weight": 3,
     "criteria": "给定初速度、加速度与位移条件，能独立选用运动学公式求出时间与速度，并说明公式适用条件。"},
]
GUIDE_POINT_SPLIT = [
    {"name": "匀变速直线运动基本公式", "criteria": "给定初速度、加速度与时间，能求出末速度与位移。"},
    {"name": "位移与速度关系推理", "criteria": "给定初速度、加速度与位移，能求出时间与末速度。"},
]
GUIDE_ROUND_UPDATE = {"title": "斜面受力与匀变速运动（修订版）"}

GUIDE_COMMANDS = {
    "init": ["init --name <课程名> [--exam-date YYYY-MM-DD]", "course show [--json]",
             "course set (--file <path> | --stdin)", "point import (--file <path> | --stdin)",
             "point list [--chapter <c>] [--state <未测|待复测|初步过|已过>] [--ids 1,2] [--detail] [--json]",
             "point update (--file <path> | --stdin)", "point split <id> (--file <path> | --stdin)",
             "point delete <id>", "clue add (--file <path> | --stdin)", "clue list [--all] [--json]",
             "clue resolve (--file <path> | --stdin)", "status [--chapter <c>] [--json]"],
    "practice": ["round draft (--file <path> | --stdin)", "round update <id> (--file <path> | --stdin)",
                 "round publish <id>", "round list [--json]", "round show <id> [--for-grade] [--json]",
                 "round show [<id>] --html", "round delete <id>"],
    "grade": ["round grade <id> (--file <path> | --stdin)", "round show <id> [--for-grade] [--json]",
              "round show --html", "round show <id> --html", "status [--chapter <c>] [--json]",
              "export points [--out <path>]", "export plan [--out <path>]",
              "export feedback --round <id> [--out <path>]", "export mistakes [--all] [--html | --out <path>]"],
}
GUIDE_FIELDS = {
    "init": {
        "course set": (["name", "exam_date", "exam_notes", "plan_md", "preferences"], [],
                       "仅更新显式字段；exam_date 为 YYYY-MM-DD 或 null；preferences 为短句字符串数组，≤8 条、单条 ≤60 字，整组替换"),
        "point import": (["chapter", "code", "name", "criteria", "scope", "weight", "scope_note", "source"],
                         ["chapter", "name"], "scope 默认 考内；weight 默认 2；code/criteria/scope_note/source 默认空串"),
        "point update": (["id", "chapter", "code", "name", "criteria", "scope", "weight", "scope_note", "source", "status"],
                         ["id"], "仅更新显式字段；scope/weight 同 point import；status 仅可写 有效/已停用（已拆分只由 split 写入）"),
        "point split": (["chapter", "code", "name", "criteria", "scope", "weight", "scope_note", "source"],
                        ["name（数组至少 2 个子点）"], "chapter/scope/weight 省略时继承源点；code/criteria/scope_note/source 默认空串"),
        "clue add": (["content", "chapter", "point_id", "source"], ["content"],
                     "chapter/source 默认空串；point_id 可省略或 null"),
        "clue resolve": (["id", "resolution"], ["id", "resolution"], "无（resolution 必填非空）"),
    },
    "practice": {
        "round draft": (["title", "questions[].key/title/stem/images",
                         "questions[].parts[].key/prompt/points/answer/rubric",
                         "questions[].parts[].points[].point_id/is_main/is_objective"],
                        ["title", "questions", "questions[].key", "questions[].parts[].key",
                         "questions[].parts[].prompt", "questions[].parts[].points[].point_id"],
                        "顶层 title 必填非空；questions[].title 与 questions[].stem 默认空串；questions[].parts[].answer 与 questions[].parts[].rubric 默认空串；每个考点的 is_main 默认 true，is_objective 默认 false；images 支持 .png/.jpg/.jpeg/.webp/.gif，复制到 _agent/prep/assets/"),
        "round update": (["title", "questions"], [],
                         "至少提供 title 或 questions 之一；仅草稿可改，questions 为整组替换并重新校验"),
    },
    "grade": {
        "round grade 首次": (["parts[].part", "answer_text", "answer_refs", "analysis_md", "results[]", "result",
                              "causes", "correction", "point_id", "is_main", "is_objective"],
                             ["parts[].part 全量覆盖全部小问与考点", "result（单考点）或 results[]（多考点）", "analysis_md（每问非空）", "correction.erratum"],
                             "causes 默认 []；answer_text 默认空串，analysis_md 必填非空；answer_refs 为字符串或数组；is_main 省略继承卷面（默认 true），显式仅允许主降辅 true→false；is_objective 只读继承卷面（默认 false）；correction 可选 answer/rubric，erratum 必填"),
        "round grade 改判": (["parts[].part", "answer_text", "answer_refs", "analysis_md", "results[]", "result",
                              "causes", "correction", "point_id", "is_main", "is_objective"],
                             ["parts[].part（仅既有键，禁补插）", "改 result 时显式提供新 causes；correction.erratum"],
                             "仅更新显式字段；is_main 仅允许单向主降辅 true→false，禁止辅升主；is_objective 只读继承冻结卷面；correction 必填 erratum"),
    },
}
GUIDE_EXAMPLES = {
    "init": {"point_import": GUIDE_POINTS, "course_set": GUIDE_COURSE_SET, "clue_add": GUIDE_CLUE_ADD,
             "clue_resolve": GUIDE_CLUE_RESOLVE, "point_update": GUIDE_POINT_UPDATE, "point_split": GUIDE_POINT_SPLIT},
    "practice": {"round_draft": GUIDE_DRAFT, "round_update": GUIDE_ROUND_UPDATE},
    "grade": {"round_grade": GUIDE_GRADE, "round_grade_regrade": GUIDE_REGRADE},
}
GUIDE_PHASES = ("init", "practice", "grade")


def cmd_guide(args):
    phase = args.phase or "all"
    if args.phase:
        commands = list(GUIDE_COMMANDS[args.phase])
        fields = GUIDE_FIELDS[args.phase]
        examples = dict(GUIDE_EXAMPLES[args.phase])
    else:
        commands = [c for ph in GUIDE_PHASES for c in GUIDE_COMMANDS[ph]]
        fields = {name: spec for ph in GUIDE_PHASES for name, spec in GUIDE_FIELDS[ph].items()}
        examples = {k: v for ph in GUIDE_PHASES for k, v in GUIDE_EXAMPLES[ph].items()}
    if args.json:
        print(json.dumps({"phase": phase, "commands": commands, "fields": fields, "examples": examples},
                         ensure_ascii=False))
        return 0
    print(f"== exam-prep v0.3 guide（{phase}）==")
    print("合法命令：")
    for c in commands:
        print("  prep " + c)
    print("\n字段白名单与缺省规则：")
    for name, (whitelist, required, defaults) in fields.items():
        print(f"  [{name}]")
        print("    字段：" + ", ".join(whitelist))
        if required:
            print("    必填：" + "；".join(required))
        print("    缺省/规则：" + defaults)
    print("\n可串行样例（--json 可直接取出 examples；以下 JSON 可直接喂给对应命令）：")
    print(json.dumps(examples, ensure_ascii=False, indent=2))
    return 0


# -------------------- CLI 入口 --------------------
BOOL = {"action": "store_true"}


def add_io(p):
    g = p.add_mutually_exclusive_group(required=False)
    g.add_argument("--file")
    g.add_argument("--stdin", action="store_true")


def _leaf(parent, sp_name, func, pos=(), io=False, **opts):
    sp = parent.add_parser(sp_name)
    for pname, kw in pos:
        sp.add_argument(pname, **kw)
    if io:
        add_io(sp)
    for opt, kw in opts.items():
        sp.add_argument("--" + opt.replace("_", "-"), **kw)
    sp.set_defaults(func=func)


def build_parser():
    parser = argparse.ArgumentParser(prog="prep.py", description="exam-prep v0.3 单文件引擎")
    parser.add_argument("--dir", default=".", help="课程目录（默认当前目录）")
    sub = parser.add_subparsers(dest="cmd", required=True)

    _leaf(sub, "guide", cmd_guide,
          pos=(("phase", {"nargs": "?", "choices": GUIDE_PHASES}),), json=BOOL)
    _leaf(sub, "init", init_course, name={"required": True}, exam_date={})

    course = sub.add_parser("course").add_subparsers(dest="course_cmd", required=True)
    _leaf(course, "show", cmd_course_show, json=BOOL)
    _leaf(course, "set", cmd_course_set, io=True)

    point = sub.add_parser("point").add_subparsers(dest="point_cmd", required=True)
    _leaf(point, "import", cmd_point_import, io=True)
    _leaf(point, "list", cmd_point_list, chapter={}, state={"choices": ("未测", "待复测", "初步过", "已过")},
          ids={}, detail=BOOL, json=BOOL)
    _leaf(point, "update", cmd_point_update, io=True)
    _leaf(point, "split", cmd_point_split, pos=(("id", {}),), io=True)
    _leaf(point, "delete", cmd_point_delete, pos=(("id", {}),))

    clue = sub.add_parser("clue").add_subparsers(dest="clue_cmd", required=True)
    _leaf(clue, "add", cmd_clue_add, io=True)
    _leaf(clue, "list", cmd_clue_list, all=BOOL, json=BOOL)
    _leaf(clue, "resolve", cmd_clue_resolve, io=True)

    rnd = sub.add_parser("round").add_subparsers(dest="round_cmd", required=True)
    _leaf(rnd, "draft", cmd_round_draft, io=True)
    _leaf(rnd, "update", cmd_round_update, pos=(("id", {}),), io=True)
    _leaf(rnd, "publish", cmd_round_publish, pos=(("id", {}),))
    _leaf(rnd, "grade", cmd_round_grade, pos=(("id", {}),), io=True)
    _leaf(rnd, "show", cmd_round_show, pos=(("id", {"nargs": "?"}),), for_grade=BOOL, html=BOOL, json=BOOL)
    _leaf(rnd, "list", cmd_round_list, json=BOOL)
    _leaf(rnd, "delete", cmd_round_delete, pos=(("id", {}),))

    _leaf(sub, "status", cmd_status, chapter={}, json=BOOL)

    export = sub.add_parser("export").add_subparsers(dest="export_kind", required=True)
    _leaf(export, "points", cmd_export, out={})
    _leaf(export, "plan", cmd_export, out={})
    _leaf(export, "feedback", cmd_export, round={"required": True}, out={})
    _leaf(export, "mistakes", cmd_export, all=BOOL, html=BOOL, out={})
    return parser


def main(argv=None):
    for stream, errors in ((sys.stdout, "strict"), (sys.stderr, "replace")):
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(encoding="utf-8", errors=errors)
    parser = build_parser()
    args = parser.parse_args(argv)
    try:
        return args.func(args)
    except (ValueError, OverflowError, sqlite3.Error, OSError) as exc:
        print(f"错误：{exc}", file=sys.stderr)
        return 1
    finally:
        close_open_dbs()


if __name__ == "__main__":
    sys.exit(main())
