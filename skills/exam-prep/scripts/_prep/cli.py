"""exam-prep v0.4 模块化引擎·命令行参数解析与入口。"""
import argparse
import sqlite3
import sys

from .catalog import (
    cmd_clue_add,
    cmd_clue_list,
    cmd_clue_resolve,
    cmd_course_set,
    cmd_course_show,
    cmd_point_delete,
    cmd_point_import,
    cmd_point_list,
    cmd_point_split,
    cmd_point_update,
    init_course,
)
from .guide import GUIDE_PHASES, cmd_guide
from .reports import cmd_export, cmd_status, cmd_sync
from .rounds import (
    cmd_round_delete,
    cmd_round_draft,
    cmd_round_grade,
    cmd_round_list,
    cmd_round_publish,
    cmd_round_show,
    cmd_round_update,
)
from .store import close_open_dbs

BOOL = {"action": "store_true"}


def add_io(p):
    g = p.add_mutually_exclusive_group(required=False)
    g.add_argument("--file", help="从 UTF-8 JSON 文件读取输入（与 --stdin 二选一）")
    g.add_argument("--stdin", action="store_true", help="从标准输入读取 UTF-8 JSON（与 --file 二选一）")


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
    parser = argparse.ArgumentParser(prog="prep.py", description="exam-prep v0.4 命令行引擎")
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
    _leaf(sub, "sync", cmd_sync, all_views=BOOL)

    export = sub.add_parser("export").add_subparsers(dest="export_kind", required=True)
    _leaf(export, "points", cmd_export, out={})
    _leaf(export, "outline", cmd_export, out={})
    _leaf(export, "feedback", cmd_export, round={"required": True}, out={})
    mistakes = export.add_parser("mistakes")
    mistakes.add_argument("--all", action="store_true")
    mix = mistakes.add_mutually_exclusive_group()
    mix.add_argument("--html", action="store_true")
    mix.add_argument("--out")
    mistakes.set_defaults(func=cmd_export)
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
