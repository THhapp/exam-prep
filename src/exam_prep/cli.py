"""Command-line interface for agent-assisted exam preparation."""

import argparse
import json
import re
import sqlite3
import sys
from collections import Counter
from contextlib import closing
from datetime import UTC, datetime, timedelta
from pathlib import Path

from . import db
from .derive import MASTERED, TODO, derive_state


DEFAULT_RED_LINE = "[红线] 默认高标准全覆盖｜学习者未授权降标或放弃范围｜禁主动提切速读"
RISK_WARNING = "[注意] 关联材料含未视觉复核的非纯文本高敏页"
RECENT_LOG_LIMIT = 5
RECENT_TYPO_DAYS = 7


def json_text(value):
    return json.dumps(value, ensure_ascii=False)


def string_list(value):
    try:
        items = json.loads(value)
    except json.JSONDecodeError as exc:
        raise argparse.ArgumentTypeError("请提供 JSON 字符串数组") from exc
    if not isinstance(items, list) or not all(isinstance(item, str) for item in items):
        raise argparse.ArgumentTypeError("请提供 JSON 字符串数组")
    return items


def fields_from_args(args, names):
    return {name: getattr(args, name) for name in names if getattr(args, name) is not None}


def manifest_write(conn, args):
    names = db.MANIFEST_REQUIRED + db.MANIFEST_OPTIONAL
    fields = fields_from_args(args, names)
    if "paired_doc_ids" in fields:
        fields["paired_doc_ids"] = json_text(fields["paired_doc_ids"])
    if args.manifest_action == "add":
        item = db.manifest_add(conn, args.doc_id, fields)
    else:
        item = db.manifest_update(conn, args.doc_id, fields)
    message = f"已登记材料 {args.doc_id}" if args.manifest_action == "add" else f"已更新材料 {args.doc_id}"
    if item["extraction_risk"]:
        message += f"\n{RISK_WARNING}｜{item['doc_id']}：{item['extraction_risk']}"
    return message


def manifest_list(conn, args):
    lines = []
    for item in conn.execute("SELECT * FROM manifest ORDER BY doc_id"):
        fields = dict(item)
        if fields["paired_doc_ids"] is not None:
            fields["paired_doc_ids"] = json.loads(fields["paired_doc_ids"])
        if item["extraction_risk"]:
            lines.append(f"{RISK_WARNING}｜{item['doc_id']}")
        lines.append(json_text(fields))
    return "\n".join(lines) or "尚未登记材料"


def validate_topic(fields):
    if not isinstance(fields, dict):
        raise db.PrepError("知识点必须是 JSON 对象")
    topic_id = fields.get("topic_id")
    if not isinstance(topic_id, str) or not topic_id.strip():
        raise db.PrepError("知识点缺少有效的 topic_id")

    allowed = {"topic_id", *db.TOPIC_REQUIRED, *db.TOPIC_OPTIONAL}
    unknown = fields.keys() - allowed
    if unknown:
        raise db.PrepError(f"知识点 {topic_id} 字段无效：{', '.join(sorted(unknown))}")
    enums = {"exam_priority": db.EXAM_PRIORITIES, "target_level": db.TARGET_LEVELS}
    fields = fields.copy()
    for name, value in fields.items():
        if name in enums:
            if value not in enums[name]:
                raise db.PrepError(f"知识点 {topic_id} 的 {name} 无效：{value!r}，可选：{' / '.join(enums[name])}")
        elif name == "scope_unverified":
            if type(value) is not int or value not in (0, 1):
                raise db.PrepError(f"知识点 {topic_id} 的 scope_unverified 无效：{value!r}，可选：0 / 1")
        elif name == "evidence_sources":
            if value is not None:
                if not isinstance(value, list) or not all(isinstance(item, str) for item in value):
                    raise db.PrepError(f"知识点 {topic_id} 的 evidence_sources 必须是 JSON 字符串数组")
                fields[name] = json_text(value)
        elif value is not None and not isinstance(value, str):
            raise db.PrepError(f"知识点 {topic_id} 的 {name} 必须是字符串")
    return fields


def topic_upsert(conn, args):
    fields = fields_from_args(args, ("topic_id",) + db.TOPIC_REQUIRED + db.TOPIC_OPTIONAL)
    if "scope_unverified" in fields:
        fields["scope_unverified"] = int(fields["scope_unverified"])
    db.topic_upsert(conn, validate_topic(fields))
    return f"已写入知识点 {args.topic_id}"


def topic_import(conn, args):
    try:
        items = json.loads(args.path.read_text(encoding="utf-8"))
    except (json.JSONDecodeError, UnicodeDecodeError) as exc:
        raise db.PrepError(f"无法读取知识点 JSON {args.path}：{exc}") from exc
    if not isinstance(items, list):
        raise db.PrepError("知识总表导入文件必须是知识点对象的 JSON 数组")
    for index, item in enumerate(items, start=1):
        try:
            db.topic_upsert(conn, validate_topic(item))
        except db.PrepError as exc:
            raise db.PrepError(f"第 {index} 条：{exc}") from exc
    return f"已导入 {len(items)} 条知识点"


def overview(conn, args):
    meta = conn.execute("SELECT * FROM course_meta WHERE id = 1").fetchone()
    directives = meta["learner_scope_directives"]
    lines = [
        f"[红线] 学习者授权的范围或模式指令｜{directives}" if directives else DEFAULT_RED_LINE,
        f"目标｜{meta['target_standard']}",
        f"考试日期｜{meta['exam_date'] or '未设置'}",
        f"剩余时间｜{meta['remaining_budget'] or '未设置'}",
        f"当前阶段｜{meta['current_stage'] or '未设置'}",
        f"下一步｜{meta['next_action'] or '未设置'}",
        "\n未消项诊断线索",
    ]
    clues = conn.execute("SELECT * FROM diagnostic_clues WHERE resolved = 0 ORDER BY clue_id").fetchall()
    for clue in clues:
        location = "/".join(value for value in (clue["chapter"], clue["topic_id"]) if value)
        lines.append(f"- {clue['clue_id']}｜{clue['source']}｜{location or '未定位'}｜{clue['detail']}")
    if not clues:
        lines.append("暂无")

    notes = json.loads(meta["profile_notes"])
    lines.append("\n活跃复习画像")
    if notes:
        lines.extend(f"- {note}" for note in notes)
    else:
        lines.append("暂无")

    chapters = {row["chapter"]: row["note"] for row in conn.execute("SELECT * FROM chapter_notes")}
    counts = {chapter: Counter() for chapter in chapters}
    for topic in conn.execute("SELECT * FROM topics ORDER BY chapter, topic_id"):
        logs = db.topic_evidence(conn, topic["topic_id"])
        _, status = derive_state(topic["exam_priority"], topic["target_level"], logs)
        counts.setdefault(topic["chapter"], Counter())[status] += 1
    lines.append("\n章节统计")
    for chapter in sorted(counts):
        counts_for_chapter = counts[chapter]
        note = f"｜备注：{chapters[chapter]}" if chapters.get(chapter) else ""
        lines.append(f"- {chapter}｜已达标 {counts_for_chapter[MASTERED]}｜待攻克 {counts_for_chapter[TODO]}{note}")
    if not counts:
        lines.append("暂无")

    cutoff = (datetime.now(UTC) - timedelta(days=RECENT_TYPO_DAYS)).isoformat(timespec="seconds")
    typo_counts = conn.execute(
        """SELECT topic_id, COUNT(*) AS total FROM evidence_log
           WHERE is_typo = 1 AND created_at >= ? GROUP BY topic_id ORDER BY total DESC, topic_id""",
        (cutoff,),
    ).fetchall()
    total = sum(item["total"] for item in typo_counts)
    lines.append(f"\n近 {RECENT_TYPO_DAYS} 天笔误｜{total} 条")
    lines.extend(f"- {item['topic_id']}｜{item['total']} 条" for item in typo_counts)
    return "\n".join(lines)


def inspect_topics(conn, args):
    query = "SELECT * FROM topics WHERE 1 = 1"
    params = []
    if args.ch is not None:
        query += " AND chapter = ?"
        params.append(args.ch)
    if args.topic is not None:
        db.require_topic(conn, args.topic)
        query += " AND topic_id = ?"
        params.append(args.topic)
    if args.only == "core":
        query += " AND exam_priority = '核心重点'"
    topics = conn.execute(query + " ORDER BY chapter, topic_id", params).fetchall()

    lines = []
    references = []
    for topic in topics:
        logs = db.topic_evidence(conn, topic["topic_id"])
        fine_state, learner_state = derive_state(topic["exam_priority"], topic["target_level"], logs)
        if args.only == "todo" and learner_state != TODO:
            continue
        item = dict(topic)
        if item["evidence_sources"] is not None:
            item["evidence_sources"] = json.loads(item["evidence_sources"])
        if item["slide_ref"]:
            references.append(item["slide_ref"])
        lines.append(json_text(item))
        lines.append(f"精细状态｜{fine_state}　学习者状态｜{learner_state}")
        lines.append(f"最近证据（最多 {RECENT_LOG_LIMIT} 条，共 {len(logs)} 条）")
        lines.extend(json_text(dict(log)) for log in reversed(logs[-RECENT_LOG_LIMIT:]))
        lines.append("")

    documents = conn.execute(
        "SELECT doc_id, extraction_risk FROM manifest WHERE extraction_risk <> '' ORDER BY doc_id"
    )
    refs_text = "\n".join(references)
    risks = [
        f"- {doc['doc_id']}｜{doc['extraction_risk']}" for doc in documents
        if re.search(rf"(?<![A-Za-z0-9_.-]){re.escape(doc['doc_id'])}(?![A-Za-z0-9_.-])", refs_text)
    ]
    if risks:
        lines = [RISK_WARNING, *risks, "", *lines]
    return "\n".join(lines).rstrip() or "没有符合条件的知识点"


def round_open(conn, args):
    db.round_open(conn, args.round, args.question, args.source_ref)
    return f"已登记轮次 {args.round}｜单题 {'、'.join(args.question)}"


def round_set_question(conn, args):
    db.round_set_question(conn, args.round, args.question, args.state, args.source_ref)
    return f"已更新 {args.round}/{args.question}｜{args.state}"


def round_close(conn, args):
    db.round_close(conn, args.round)
    return f"轮次 {args.round} 已结案"


def log_add(conn, args):
    topic = db.require_topic(conn, args.topic)
    logs = db.topic_evidence(conn, args.topic)
    before = derive_state(topic["exam_priority"], topic["target_level"], logs)
    log_id = db.log_add(conn, args.round, args.question, args.topic, args.role, args.form, args.result, args.note)
    logs = db.topic_evidence(conn, args.topic)
    after = derive_state(topic["exam_priority"], topic["target_level"], logs)
    return f"已追加证据 {log_id}｜{args.topic}｜{' / '.join(before)} -> {' / '.join(after)}"


def log_mark_typo(conn, args):
    db.log_mark_typo(conn, args.log_id, args.reason)
    return f"证据 {args.log_id} 已标记为笔误"


def status_set(conn, args):
    fields = fields_from_args(args, db.META_FIELDS)
    if (args.chapter is None) != (args.chapter_note is None):
        raise db.PrepError("--chapter 与 --chapter-note 必须同时提供")
    if not fields and args.chapter is None:
        raise db.PrepError("请提供至少一项课程信息或章节备注")
    db.status_set(conn, fields, args.chapter, args.chapter_note)
    return "已更新课程状态"


def clue_add(conn, args):
    if args.topic is not None:
        db.require_topic(conn, args.topic)
    db.clue_add(conn, args.clue_id, args.source, args.topic, args.chapter, args.detail)
    return f"已登记诊断线索 {args.clue_id}"


def profile_set(conn, args):
    if not 1 <= len(args.note) <= 5 or any(not note.strip() for note in args.note):
        raise db.PrepError("复习画像需要 1 至 5 条非空 --note")
    db.profile_set(conn, args.note)
    return f"已设置 {len(args.note)} 条活跃复习画像"


class PrepParser(argparse.ArgumentParser):
    def error(self, message):
        self.exit(1, f"{self.prog}: {message}\n")


def command(group, name, handler, *, write=False, output=False):
    parser = group.add_parser(name)
    parser.set_defaults(handler=handler, write=write)
    if output:
        parser.add_argument("--output", type=Path, help="将完整结果写入 UTF-8 文件")
    return parser


def build_parser():
    parser = PrepParser(prog="prep", description="管理课程材料、知识点和练习证据")
    parser.add_argument("--db", required=True, type=Path, help="课程数据库路径")
    commands = parser.add_subparsers(dest="action", required=True)
    commands.add_parser("init")

    manifest = commands.add_parser("manifest").add_subparsers(dest="manifest_action", required=True)
    manifest_enums = {
        "format": db.MANIFEST_FORMATS, "layer": db.MANIFEST_LAYERS, "role": db.MANIFEST_ROLES,
        "tier": db.MANIFEST_TIERS, "state": db.MANIFEST_STATES,
    }
    for action in ("add", "update"):
        material = command(manifest, action, manifest_write, write=True)
        material.add_argument("--doc-id", required=True)
        for field in db.MANIFEST_REQUIRED:
            material.add_argument(f"--{field}", choices=manifest_enums.get(field), required=action == "add")
        material.add_argument("--coverage")
        material.add_argument("--paired-doc-ids", type=string_list, metavar="JSON")
        material.add_argument("--extraction-risk")
    command(manifest, "list", manifest_list, output=True)

    topic = commands.add_parser("topic").add_subparsers(required=True)
    upsert = command(topic, "upsert", topic_upsert, write=True)
    upsert.add_argument("--topic-id", required=True)
    upsert.add_argument("--chapter")
    upsert.add_argument("--title")
    upsert.add_argument("--slide-ref")
    upsert.add_argument("--exam-priority", choices=db.EXAM_PRIORITIES)
    upsert.add_argument("--scope-unverified", choices=("0", "1"))
    upsert.add_argument("--target-level", choices=db.TARGET_LEVELS)
    upsert.add_argument("--acceptance-note")
    upsert.add_argument("--evidence-sources", type=string_list, metavar="JSON")
    upsert.add_argument("--conflict-note")
    upsert.add_argument("--course-conventions")
    upsert.add_argument("--refs")
    command(topic, "import", topic_import, write=True).add_argument("path", type=Path)

    command(commands, "overview", overview, output=True)
    inspect = command(commands, "inspect", inspect_topics, output=True)
    inspect.add_argument("--ch")
    inspect.add_argument("--topic")
    inspect.add_argument("--only", choices=("todo", "core"))

    rounds = commands.add_parser("round").add_subparsers(required=True)
    opening = command(rounds, "open", round_open, write=True)
    opening.add_argument("--round", required=True)
    opening.add_argument("--question", required=True, action="append", help="可重复提供")
    opening.add_argument("--source-ref")
    set_question = command(rounds, "set-q", round_set_question, write=True)
    set_question.add_argument("--round", required=True)
    set_question.add_argument("--question", required=True)
    set_question.add_argument("--state", required=True, choices=db.QUESTION_STATES)
    set_question.add_argument("--source-ref")
    command(rounds, "close", round_close, write=True).add_argument("--round", required=True)

    logs = commands.add_parser("log").add_subparsers(required=True)
    add_log = command(logs, "add", log_add, write=True)
    add_log.add_argument("--round", required=True)
    add_log.add_argument("--question", required=True)
    add_log.add_argument("--topic", required=True)
    add_log.add_argument("--role", required=True, choices=db.EVIDENCE_ROLES)
    add_log.add_argument("--form", required=True, choices=db.EVIDENCE_FORMS)
    add_log.add_argument("--result", required=True, choices=db.EVIDENCE_RESULTS)
    add_log.add_argument("--note")
    typo = command(logs, "mark-typo", log_mark_typo, write=True)
    typo.add_argument("--log-id", type=int, required=True)
    typo.add_argument("--reason", required=True)

    status = commands.add_parser("status").add_subparsers(required=True)
    set_status = command(status, "set", status_set, write=True)
    for name in db.META_FIELDS:
        set_status.add_argument("--" + name.replace("_", "-"))
    set_status.add_argument("--chapter")
    set_status.add_argument("--chapter-note")

    clues = commands.add_parser("clue").add_subparsers(required=True)
    clue = command(clues, "add", clue_add, write=True)
    clue.add_argument("--clue-id", required=True)
    clue.add_argument("--source", required=True, choices=db.CLUE_SOURCES)
    clue.add_argument("--topic")
    clue.add_argument("--chapter", required=True)
    clue.add_argument("--detail", required=True)

    profile = commands.add_parser("profile").add_subparsers(required=True)
    command(profile, "set", profile_set, write=True).add_argument("--note", required=True, action="append")
    return parser


def main(argv=None):
    args = build_parser().parse_args(argv)
    try:
        if args.action == "init":
            db.initialize(args.db)
            print(f"已初始化数据库 {args.db}")
            return 0
        if not args.db.is_file():
            raise db.PrepError(f"数据库尚未初始化：{args.db}，请先运行 prep --db <路径> init")
        with closing(db.connect(args.db)) as conn, conn:
            conn.execute("BEGIN IMMEDIATE" if args.write else "BEGIN")
            db.require_initialized(conn, args.db)
            result = args.handler(conn, args)
        output = getattr(args, "output", None)
        if output is None:
            print(result)
        else:
            output.parent.mkdir(parents=True, exist_ok=True)
            output.write_text(result + "\n", encoding="utf-8")
            print(f"已写入 {output}")
        return 0
    except (db.PrepError, OSError, sqlite3.Error) as exc:
        print(f"prep: {exc}", file=sys.stderr)
        sys.exit(1)


if __name__ == "__main__":
    raise SystemExit(main())
