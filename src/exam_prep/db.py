"""SQLite schema and operations for one course."""

import json
import sqlite3
from contextlib import closing
from datetime import UTC, datetime
from pathlib import Path


MANIFEST_FORMATS = ("pdf", "md", "docx", "img", "audio", "other")
MANIFEST_LAYERS = ("原件", "粗加工稿")
MANIFEST_ROLES = (
    "课程主线", "范围口令", "校内真题样卷", "作业与题源", "学习者一手材料", "额外外部参考"
)
MANIFEST_TIERS = ("必查", "按需")
MANIFEST_STATES = ("未处理", "已建索引", "已入总表", "仅按需")
EXAM_PRIORITIES = ("核心重点", "一般必考", "可能考", "了解", "明确不考")
TARGET_LEVELS = ("辨认", "手写输出")
QUESTION_STATES = ("待作答", "已作答", "交白卷", "未触达", "已改阅读")
EVIDENCE_ROLES = ("主", "辅")
EVIDENCE_FORMS = ("辨认", "手写")
EVIDENCE_RESULTS = ("独立全对", "受提示完成", "猜对或有疑", "错或部分错", "未触达")
CLUE_SOURCES = ("一手薄弱清单", "摸底大题思路自评", "粗加工手写笔记")

MANIFEST_REQUIRED = ("path", "format", "layer", "role", "tier", "state")
MANIFEST_OPTIONAL = ("coverage", "paired_doc_ids", "extraction_risk")
TOPIC_REQUIRED = ("chapter", "title", "exam_priority", "target_level")
TOPIC_OPTIONAL = (
    "slide_ref", "scope_unverified", "acceptance_note", "evidence_sources",
    "conflict_note", "course_conventions", "refs",
)
META_FIELDS = (
    "target_standard", "exam_date", "remaining_budget", "current_stage",
    "learner_scope_directives", "next_action",
)

SCHEMA = """
CREATE TABLE IF NOT EXISTS manifest (
    doc_id TEXT PRIMARY KEY NOT NULL,
    path TEXT NOT NULL,
    format TEXT NOT NULL,
    layer TEXT NOT NULL,
    role TEXT NOT NULL,
    tier TEXT NOT NULL,
    coverage TEXT,
    paired_doc_ids TEXT,
    extraction_risk TEXT,
    state TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS topics (
    topic_id TEXT PRIMARY KEY NOT NULL,
    chapter TEXT NOT NULL,
    title TEXT NOT NULL,
    slide_ref TEXT,
    exam_priority TEXT NOT NULL,
    scope_unverified INTEGER DEFAULT 0,
    target_level TEXT NOT NULL,
    acceptance_note TEXT,
    evidence_sources TEXT,
    conflict_note TEXT,
    course_conventions TEXT,
    refs TEXT
);

CREATE TABLE IF NOT EXISTS rounds (
    round_id TEXT NOT NULL,
    question_id TEXT NOT NULL,
    q_state TEXT NOT NULL,
    round_closed INTEGER DEFAULT 0,
    source_ref TEXT,
    updated_at TEXT NOT NULL,
    PRIMARY KEY (round_id, question_id)
);

CREATE TABLE IF NOT EXISTS evidence_log (
    log_id INTEGER PRIMARY KEY AUTOINCREMENT,
    round_id TEXT NOT NULL,
    question_id TEXT NOT NULL,
    topic_id TEXT NOT NULL REFERENCES topics(topic_id),
    role TEXT NOT NULL,
    q_form TEXT NOT NULL,
    result TEXT NOT NULL,
    note TEXT,
    is_typo INTEGER DEFAULT 0,
    typo_reason TEXT,
    created_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS course_meta (
    id INTEGER PRIMARY KEY CHECK (id = 1),
    target_standard TEXT NOT NULL DEFAULT '高标准全覆盖',
    exam_date TEXT,
    remaining_budget TEXT,
    current_stage TEXT,
    learner_scope_directives TEXT,
    profile_notes TEXT NOT NULL DEFAULT '[]',
    next_action TEXT
);

CREATE TABLE IF NOT EXISTS chapter_notes (
    chapter TEXT PRIMARY KEY NOT NULL,
    note TEXT,
    updated_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS diagnostic_clues (
    clue_id TEXT PRIMARY KEY NOT NULL,
    source TEXT NOT NULL,
    topic_id TEXT,
    chapter TEXT,
    detail TEXT NOT NULL,
    resolved INTEGER DEFAULT 0
);

INSERT OR IGNORE INTO course_meta (id) VALUES (1);
"""


class PrepError(Exception):
    """An input or course state the CLI can report directly."""


def connect(path):
    conn = sqlite3.connect(path)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    return conn


def initialize(path):
    Path(path).parent.mkdir(parents=True, exist_ok=True)
    with closing(connect(path)) as conn, conn:
        conn.executescript("BEGIN IMMEDIATE;\n" + SCHEMA + "\nCOMMIT;")


def require_initialized(conn, path):
    exists = conn.execute(
        "SELECT 1 FROM sqlite_schema WHERE type = 'table' AND name = 'course_meta'"
    ).fetchone()
    if exists is None:
        raise PrepError(f"数据库尚未初始化：{path}，请先运行 prep --db <路径> init")


def timestamp():
    return datetime.now(UTC).isoformat(timespec="seconds")


def manifest_add(conn, doc_id, fields):
    conn.execute(
        """INSERT INTO manifest (doc_id, path, format, layer, role, tier, state,
                                 coverage, paired_doc_ids, extraction_risk)
           VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
        (doc_id, *(fields.get(name) for name in MANIFEST_REQUIRED + MANIFEST_OPTIONAL)),
    )
    return conn.execute("SELECT * FROM manifest WHERE doc_id = ?", (doc_id,)).fetchone()


def manifest_update(conn, doc_id, fields):
    previous = conn.execute("SELECT * FROM manifest WHERE doc_id = ?", (doc_id,)).fetchone()
    if previous is None:
        raise PrepError(f"找不到 doc_id：{doc_id}")
    values = dict(previous) | fields
    conn.execute(
        """UPDATE manifest SET path = :path, format = :format, layer = :layer,
                  role = :role, tier = :tier, state = :state, coverage = :coverage,
                  paired_doc_ids = :paired_doc_ids, extraction_risk = :extraction_risk
           WHERE doc_id = :doc_id""",
        values,
    )
    return values


def topic_upsert(conn, fields):
    topic_id = fields["topic_id"]
    previous = conn.execute("SELECT * FROM topics WHERE topic_id = ?", (topic_id,)).fetchone()
    values = dict.fromkeys(TOPIC_OPTIONAL) | {"scope_unverified": 0}
    if previous is not None:
        values.update(previous)
    values.update(fields)
    missing = [name for name in TOPIC_REQUIRED if not values.get(name)]
    if missing:
        raise PrepError(f"知识点 {topic_id} 缺少字段：{', '.join(missing)}")
    conn.execute(
        """INSERT INTO topics (topic_id, chapter, title, slide_ref, exam_priority,
                               scope_unverified, target_level, acceptance_note,
                               evidence_sources, conflict_note, course_conventions, refs)
           VALUES (:topic_id, :chapter, :title, :slide_ref, :exam_priority,
                   :scope_unverified, :target_level, :acceptance_note,
                   :evidence_sources, :conflict_note, :course_conventions, :refs)
           ON CONFLICT(topic_id) DO UPDATE SET
               chapter = excluded.chapter, title = excluded.title, slide_ref = excluded.slide_ref,
               exam_priority = excluded.exam_priority, scope_unverified = excluded.scope_unverified,
               target_level = excluded.target_level, acceptance_note = excluded.acceptance_note,
               evidence_sources = excluded.evidence_sources, conflict_note = excluded.conflict_note,
               course_conventions = excluded.course_conventions, refs = excluded.refs""",
        values,
    )


def require_topic(conn, topic_id):
    topic = conn.execute("SELECT * FROM topics WHERE topic_id = ?", (topic_id,)).fetchone()
    if topic is None:
        raise PrepError(f"找不到 topic_id：{topic_id}")
    return topic


def topic_evidence(conn, topic_id):
    return conn.execute(
        "SELECT * FROM evidence_log WHERE topic_id = ? ORDER BY log_id", (topic_id,)
    ).fetchall()


def round_open(conn, round_id, questions, source_ref):
    closed = conn.execute(
        "SELECT 1 FROM rounds WHERE round_id = ? AND round_closed = 1", (round_id,)
    ).fetchone()
    if closed:
        raise PrepError(f"轮次 {round_id} 已结案")
    updated_at = timestamp()
    conn.executemany(
        """INSERT INTO rounds (round_id, question_id, q_state, source_ref, updated_at)
           VALUES (?, ?, '待作答', ?, ?)""",
        ((round_id, question_id, source_ref, updated_at) for question_id in questions),
    )


def round_set_question(conn, round_id, question_id, q_state, source_ref):
    question = conn.execute(
        "SELECT round_closed FROM rounds WHERE round_id = ? AND question_id = ?",
        (round_id, question_id),
    ).fetchone()
    if question is None:
        raise PrepError(f"找不到单题：{round_id}/{question_id}")
    if question["round_closed"]:
        raise PrepError(f"轮次 {round_id} 已结案")
    conn.execute(
        """UPDATE rounds SET q_state = ?, source_ref = COALESCE(?, source_ref), updated_at = ?
           WHERE round_id = ? AND question_id = ?""",
        (q_state, source_ref, timestamp(), round_id, question_id),
    )


def round_close(conn, round_id):
    questions = conn.execute(
        "SELECT 1 FROM rounds WHERE round_id = ?", (round_id,)
    ).fetchone()
    if questions is None:
        raise PrepError(f"找不到轮次：{round_id}")
    missing = conn.execute(
        """SELECT question_id FROM rounds
           WHERE round_id = ? AND q_state IN ('已作答', '交白卷') AND NOT EXISTS (
               SELECT 1 FROM evidence_log
               WHERE evidence_log.round_id = rounds.round_id
                 AND evidence_log.question_id = rounds.question_id
           )
           ORDER BY question_id""",
        (round_id,),
    ).fetchall()
    if missing:
        ids = "、".join(row["question_id"] for row in missing)
        raise PrepError(f"轮次 {round_id} 未结案，缺少证据的单题：{ids}")
    conn.execute(
        "UPDATE rounds SET round_closed = 1, updated_at = ? WHERE round_id = ?",
        (timestamp(), round_id),
    )


def log_add(conn, round_id, question_id, topic_id, role, q_form, result, note):
    cursor = conn.execute(
        """INSERT INTO evidence_log (round_id, question_id, topic_id, role, q_form,
                                      result, note, created_at)
           VALUES (?, ?, ?, ?, ?, ?, ?, ?)""",
        (round_id, question_id, topic_id, role, q_form, result, note, timestamp()),
    )
    if result != "未触达" and (role == "主" or result == "错或部分错"):
        conn.execute("UPDATE diagnostic_clues SET resolved = 1 WHERE topic_id = ?", (topic_id,))
    return cursor.lastrowid


def log_mark_typo(conn, log_id, reason):
    cursor = conn.execute(
        "UPDATE evidence_log SET is_typo = 1, typo_reason = ? WHERE log_id = ?", (reason, log_id)
    )
    if cursor.rowcount == 0:
        raise PrepError(f"找不到 log_id：{log_id}")


def status_set(conn, fields, chapter, chapter_note):
    meta = dict(conn.execute("SELECT * FROM course_meta WHERE id = 1").fetchone()) | fields
    conn.execute(
        """UPDATE course_meta SET target_standard = :target_standard, exam_date = :exam_date,
                  remaining_budget = :remaining_budget, current_stage = :current_stage,
                  learner_scope_directives = :learner_scope_directives, next_action = :next_action
           WHERE id = 1""",
        meta,
    )
    if chapter is not None:
        conn.execute(
            """INSERT INTO chapter_notes (chapter, note, updated_at) VALUES (?, ?, ?)
               ON CONFLICT(chapter) DO UPDATE SET note = excluded.note,
                                                  updated_at = excluded.updated_at""",
            (chapter, chapter_note, timestamp()),
        )


def clue_add(conn, clue_id, source, topic_id, chapter, detail):
    conn.execute(
        """INSERT INTO diagnostic_clues (clue_id, source, topic_id, chapter, detail, resolved)
           VALUES (?, ?, ?, ?, ?, EXISTS (
               SELECT 1 FROM evidence_log WHERE topic_id = ?
               AND is_typo = 0 AND result != '未触达'
               AND (role = '主' OR result = '错或部分错')
           ))""",
        (clue_id, source, topic_id, chapter, detail, topic_id),
    )


def profile_set(conn, notes):
    conn.execute(
        "UPDATE course_meta SET profile_notes = ? WHERE id = 1", (json.dumps(notes, ensure_ascii=False),)
    )
