"""exam-prep v0.4 模块化引擎·底层根模块：常量、校验、SQLite 会话与共享数据访问（仅依赖标准库）。"""
import contextlib
import hashlib
import json
import os
import re
import sqlite3
import sys
import tempfile
from datetime import date, datetime, timezone
from pathlib import Path

SCRIPT_DIR = Path(__file__).resolve().parent.parent
TEMPLATE_PATH = SCRIPT_DIR / "practice.html"
KATEX_PATH = SCRIPT_DIR / "vendor" / "katex.min.js"

SCOPES = ("考内", "了解", "不考")
WEIGHTS = (1, 2, 3)
RESULTS = ("全对", "粗心", "有错", "非独立", "未做", "废题")
CAUSES = ("记忆", "原理", "方法", "审题", "计算", "漏写")
ABILITY = ("记忆", "原理", "方法")
EXECUTION = ("审题", "计算", "漏写")
R_CLASS = {"全对": "v-ok", "粗心": "v-slip", "有错": "v-err", "非独立": "v-dep", "未做": "v-skip", "废题": "v-void"}
FILTER_OPTIONS = [("r:有错", "有错"), ("r:粗心", "粗心"), ("r:非独立", "非独立"), ("r:全对", "全对"),
                  ("r:未做", "未做"), ("r:废题", "废题")] + [("c:" + c, c) for c in CAUSES]
MAX_ID = 2 ** 63 - 1
MIME = {".png": "image/png", ".jpg": "image/jpeg", ".jpeg": "image/jpeg", ".webp": "image/webp", ".gif": "image/gif"}
EMPTY_ROOT_HTML = ('<div class="empty-state"><h2>还没有可查看的练习</h2>'
                   '<p>请让 Agent 发布一轮练习，随后刷新或重新打开本页。</p></div>')

DDL = """
CREATE TABLE course (
    id               INTEGER PRIMARY KEY CHECK (id = 1),
    name             TEXT    NOT NULL,
    exam_date        TEXT,
    exam_notes       TEXT    NOT NULL DEFAULT '',
    preferences_json TEXT    NOT NULL DEFAULT '[]',
    roadmap_json     TEXT    NOT NULL DEFAULT '[]',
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
            raise ValueError(f"{what} 不合法：{value!r}（请填正整数 ID，也可带单字母前缀如 p12 / r3）")
        value = int(m.group(1))
    if isinstance(value, int):
        if 0 < value <= MAX_ID:
            return value
        if value > MAX_ID:
            raise ValueError(f"{what} 超出范围：{value}（最大 {MAX_ID}）")
    raise ValueError(f"{what} 不合法：{value!r}（请填正整数 ID，也可带单字母前缀如 p12 / r3）")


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
    raise ValueError(f"{where} 必须为布尔值 true / false（或整数 1 / 0）")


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


def prep_paths(course):
    root = Path(course).resolve()
    base = root / "_agent" / "prep"
    return {"root": root, "base": base, "db": base / "prep.db", "assets": base / "assets",
            "views": base / "views", "root_page": root / "练习.html",
            "points_md": root / "考点.md", "outline_md": root / "备考纲要.md",
            "study_plan_md": root / "复习计划.md"}


_OPEN_DBS = []


def open_db(course):
    paths = prep_paths(course)
    if not paths["db"].is_file():
        raise ValueError(f"课程库未初始化（未找到 {paths['db']}）。请先运行：prep init --name <课程名>")
    conn = sqlite3.connect(str(paths["db"]))
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    uv = conn.execute("PRAGMA user_version").fetchone()[0]
    cols = {r["name"] for r in conn.execute("PRAGMA table_info(course)")}
    if uv != 4 or "roadmap_json" not in cols:
        conn.close()
        raise ValueError(
            f"课程库版本不兼容（user_version={uv}，需要 v0.4 结构含 roadmap_json）。"
            "请用匹配版本打开旧课，或备份后在新的课程目录初始化。")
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


@contextlib.contextmanager
def write_tx(conn, on_error=None):
    """极简写事务：BEGIN IMMEDIATE 获取写锁，正常退出提交；正文或 commit() 阶段的任意 BaseException
    都先经 on_error(in_tx) 清理（True=仍持锁在事务内；False=SQLite 已自动回滚释放锁），再回滚并重抛。"""
    conn.execute("BEGIN IMMEDIATE")
    try:
        yield
        conn.commit()
    except BaseException:
        was_in_tx = conn.in_transaction
        try:
            if on_error is not None and was_in_tx:
                on_error(True)
        finally:
            if conn.in_transaction:
                conn.rollback()
        if on_error is not None and not was_in_tx:
            on_error(False)
        raise


def close_open_dbs():
    while _OPEN_DBS:
        conn = _OPEN_DBS.pop()
        with contextlib.suppress(sqlite3.Error):
            conn.close()


def course_dict(conn):
    row = conn.execute("SELECT * FROM course WHERE id = 1").fetchone()
    if row is None:
        raise ValueError("course 表缺少 id=1 行，数据库损坏")
    return {"name": row["name"], "exam_date": row["exam_date"], "exam_notes": row["exam_notes"],
            "preferences": json.loads(row["preferences_json"]), "roadmap": json.loads(row["roadmap_json"]),
            "updated_at": row["updated_at"]}


def _read_roadmap(conn):
    row = conn.execute("SELECT roadmap_json FROM course WHERE id = 1").fetchone()
    if row is None:
        raise ValueError("course 表缺少 id=1 行，数据库损坏")
    raw = row[0] if row[0] is not None else "[]"
    return json.loads(raw)


def _write_roadmap(conn, roadmap):
    conn.execute("UPDATE course SET roadmap_json = ?, updated_at = ? WHERE id = 1",
                 (json.dumps(roadmap, ensure_ascii=False), now_utc()))


def validate_roadmap(conn, items, warnings):
    """校验并规范化 course roadmap（轮次预安排）；空数组表示清空。"""
    if not isinstance(items, list):
        raise ValueError("roadmap 必须为 JSON 数组")
    normalized = []
    for i, item in enumerate(items):
        where = f"roadmap[{i}]"
        reject_unknown(item, ("chapter", "title", "point_ids", "focus"), where)
        title = as_text(item.get("title"), f"{where}.title", required=True)
        chapter = as_text(item.get("chapter", ""), f"{where}.chapter")
        focus = as_text(item.get("focus", ""), f"{where}.focus")
        raw_ids = item.get("point_ids")
        if not isinstance(raw_ids, list) or not raw_ids:
            raise ValueError(f"{where}.point_ids 必须为非空 ID 数组")
        pids = []
        for j, raw_pid in enumerate(raw_ids):
            pid = parse_id(raw_pid, f"{where}.point_ids[{j}]")
            if pid in pids:
                raise ValueError(f"{where}.point_ids 中重复：p{pid}")
            prow = conn.execute("SELECT status, scope FROM points WHERE id = ?", (pid,)).fetchone()
            if prow is None:
                raise ValueError(f"{where}.point_ids[{j}] 考点 p{pid} 不存在")
            if prow[0] != "有效":
                raise ValueError(f"{where}.point_ids[{j}] 考点 p{pid} 状态为 {prow[0]}，仅 '有效' 考点可进入 roadmap")
            if prow[1] != "考内":
                raise ValueError(f"{where}.point_ids[{j}] 考点 p{pid} 范围为 {prow[1]}，仅 '考内' 考点可进入 roadmap")
            pids.append(pid)
        scan_math_warnings(chapter, f"{where}.chapter", warnings)
        scan_math_warnings(title, f"{where}.title", warnings)
        scan_math_warnings(focus, f"{where}.focus", warnings)
        normalized.append({"chapter": chapter, "title": title, "point_ids": pids, "focus": focus})
    if normalized:
        covered = {pid for item in normalized for pid in item["point_ids"]}
        all_ids = [r[0] for r in conn.execute(
            "SELECT id FROM points WHERE status = '有效' AND scope = '考内' ORDER BY id")]
        uncovered = sorted(pid for pid in all_ids if pid not in covered)
        if uncovered:
            preview = ", ".join(f"p{i}" for i in uncovered[:10]) + (" 等" if len(uncovered) > 10 else "")
            warnings.append(f"roadmap 未覆盖 {len(uncovered)} 个考内考点：{preview}")
    return normalized


def replace_point_in_roadmap(conn, old_pid, new_in_scope_pids, warnings=None, skipped_pids=None):
    """在 roadmap 条目内原地把 old_pid 展开为考内子点（保持顺序并按条目内去重）；
    非考内子点跳过并提醒；条目被清空时移除该计划轮次并提醒。"""
    roadmap = _read_roadmap(conn)
    appeared = False
    changed = False
    kept = []
    for item in roadmap:
        ids = item.get("point_ids", [])
        if old_pid not in ids:
            kept.append(item)
            continue
        appeared = True
        rebuilt = []
        for pid in ids:
            if pid == old_pid:
                for npid in new_in_scope_pids:
                    if npid not in rebuilt:
                        rebuilt.append(npid)
            elif pid not in rebuilt:
                rebuilt.append(pid)
        changed = True
        if rebuilt:
            item["point_ids"] = rebuilt
            kept.append(item)
        elif warnings is not None:
            warnings.append(
                f"roadmap 中计划轮次「{item.get('title', '')}」的考点已全部移出考内或删除，已自动移除该计划轮次")
    if appeared and skipped_pids and warnings is not None:
        warnings.append(
            f"考点 p{old_pid} 拆分出的非考内子点（{', '.join('p' + str(i) for i in skipped_pids)}）未加入 roadmap")
    if changed:
        _write_roadmap(conn, kept)
    return changed


def prune_points_from_roadmap(conn, removed_pids, warnings=None):
    """从 roadmap 条目中滤掉 removed_pids；条目清空时移除该计划轮次并记录提醒。"""
    removed_set = set(removed_pids)
    if not removed_set:
        return False
    roadmap = _read_roadmap(conn)
    changed = False
    kept = []
    for item in roadmap:
        ids = item.get("point_ids", [])
        remaining = [pid for pid in ids if pid not in removed_set]
        if len(remaining) == len(ids):
            kept.append(item)
            continue
        changed = True
        if remaining:
            item["point_ids"] = remaining
            kept.append(item)
        elif warnings is not None:
            warnings.append(
                f"roadmap 中计划轮次「{item.get('title', '')}」的考点已全部移出考内或删除，已自动移除该计划轮次")
    if changed:
        _write_roadmap(conn, kept)
    return changed


def clue_view(row):
    return {"id": row["id"], "point_id": row["point_id"], "chapter": row["chapter"], "content": row["content"],
            "source": row["source"], "resolved": row["resolved"], "resolution": row["resolution"],
            "created_at": row["created_at"]}


def round_view(row):
    return {"id": row["id"], "title": row["title"], "state": row["state"], "publish_seq": row["publish_seq"],
            "created_at": row["created_at"], "published_at": row["published_at"], "graded_at": row["graded_at"]}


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


def _check_image_suffix(path, where):
    if path.suffix.lower() not in MIME:
        raise ValueError(
            f"{where} 图片格式不受支持：{path.suffix or '(无扩展名)'}（支持 .png/.jpg/.jpeg/.webp/.gif）")


def _cleanup_assets(created):
    for p in created:
        with contextlib.suppress(OSError):
            p.unlink()


def cleanup_unreferenced_assets(conn, created):
    """SQLite 已自动回滚释放写锁时的清理：重取写锁，仅删除 created 中当前无人引用的附件。"""
    if not created:
        return
    conn.execute("BEGIN IMMEDIATE")
    try:
        referenced = set()
        for row in conn.execute("SELECT paper_json FROM rounds"):
            for q in json.loads(row[0]).get("questions", []):
                referenced.update(q.get("images", []))
        for row in conn.execute("SELECT answer_refs_json FROM grades"):
            referenced.update(json.loads(row[0]))
        for p in created:
            if p.name not in referenced:
                with contextlib.suppress(OSError):
                    p.unlink()
    except BaseException:
        if conn.in_transaction:
            conn.rollback()
        raise
    else:
        conn.commit()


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
        assets_dir = paths["assets"]
        dest = assets_dir / fname
        if dest.exists():
            try:
                if dest.read_bytes() == data:
                    return fname
            except OSError:
                pass
        existed = dest.exists()
        assets_dir.mkdir(parents=True, exist_ok=True)
        tmp = None
        try:
            with tempfile.NamedTemporaryFile(dir=str(assets_dir), prefix=".asset-tmp-", delete=False) as tf:
                tmp = Path(tf.name)
                tf.write(data)
            os.replace(str(tmp), str(dest))
            tmp = None
        finally:
            if tmp is not None:
                with contextlib.suppress(OSError):
                    tmp.unlink()
        if not existed and created is not None:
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


def pick_root_round(conn):
    active = conn.execute("SELECT * FROM rounds WHERE state = '待批改' LIMIT 1").fetchone()
    if active is not None:
        return active
    return conn.execute(
        "SELECT * FROM rounds WHERE state = '已批改' ORDER BY publish_seq DESC LIMIT 1").fetchone()


def load_round_rows(conn, rid):
    rows_by_part = {}
    for r in conn.execute("SELECT * FROM grades WHERE round_id = ? ORDER BY part_key, point_id", (rid,)):
        rows_by_part.setdefault(r["part_key"], []).append({
            "point_id": r["point_id"], "is_main": r["is_main"], "is_objective": r["is_objective"],
            "answer_text": r["answer_text"], "answer_refs": json.loads(r["answer_refs_json"]),
            "result": r["result"], "causes": json.loads(r["causes_json"]), "analysis_md": r["analysis_md"],
        })
    return rows_by_part


def points_map(conn):
    return {r["id"]: dict(r) for r in conn.execute("SELECT * FROM points")}
