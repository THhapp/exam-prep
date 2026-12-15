"""Shared black-box helpers for the exam-prep v0.3 acceptance suite.

Pure Python standard library only.  The engine under test is exercised
exclusively through real CLI subprocesses::

    python <REPO_ROOT>/skills/exam-prep/scripts/prep.py --dir <COURSE_DIR> ...

No engine module is imported and no engine implementation detail is assumed.
Only the contracts in ``.local/issues/v0.3-design/01``, ``03`` and the two
``.local/orch/contract-*.md`` files are treated as truth.
"""
from __future__ import annotations

import base64
import hashlib
import itertools
import json
import os
import re
import shutil
import sqlite3
import subprocess
import sys
import tempfile
import time
import unittest
from datetime import datetime, timedelta, timezone
from html.parser import HTMLParser
from pathlib import Path
from urllib.parse import quote, unquote_to_bytes

REPO_ROOT = Path(__file__).resolve().parent.parent
PREP_SCRIPT = REPO_ROOT / "skills" / "exam-prep" / "scripts" / "prep.py"

_UNSET = object()


# ---------------------------------------------------------------------------
# generic id / json helpers
# ---------------------------------------------------------------------------

def norm_id(value):
    """Normalize ``12`` / ``"12"`` / ``"p12"`` / ``"r3"`` / dict with id."""
    if isinstance(value, bool):
        raise AssertionError(f"boolean is not an id: {value!r}")
    if isinstance(value, int):
        return value
    if isinstance(value, str):
        m = re.fullmatch(r"[A-Za-z]?(\d+)", value.strip())
        if m:
            return int(m.group(1))
        raise AssertionError(f"cannot normalize id string {value!r}")
    if isinstance(value, dict):
        for key in ("id", "point_id", "round_id", "clue_id"):
            if key in value:
                return norm_id(value[key])
        raise AssertionError(f"no id key in dict: {value!r}")
    raise AssertionError(f"cannot normalize id {value!r}")


def norm_ids(values):
    return [norm_id(v) for v in values]


def json_text(obj):
    return json.dumps(obj, ensure_ascii=False, sort_keys=True)


def contains_marker(obj, marker):
    return marker in json_text(obj)


def ids_of_queue(queue):
    return norm_ids(queue or [])


def sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def sha256_file(path) -> str:
    return sha256_bytes(Path(path).read_bytes())


def tree_hashes(root) -> dict:
    root = Path(root)
    if not root.exists():
        return {}
    return {
        p.relative_to(root).as_posix(): sha256_file(p)
        for p in sorted(root.rglob("*"))
        if p.is_file()
    }


def utc_iso(dt: datetime) -> str:
    return dt.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def local_noon_days_ago_utc(days: int) -> str:
    """A UTC ISO timestamp whose *local* calendar date is ``days`` ago."""
    now_local = datetime.now().astimezone()
    target_date = now_local.date() - timedelta(days=days)
    local_dt = datetime(
        target_date.year, target_date.month, target_date.day,
        12, 0, 0, tzinfo=now_local.tzinfo,
    )
    return utc_iso(local_dt)


def local_date_of_utc_iso(ts: str):
    dt = datetime.strptime(ts, "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=timezone.utc)
    return dt.astimezone().date()


def expected_days_since(ts: str) -> int:
    return (datetime.now().astimezone().date() - local_date_of_utc_iso(ts)).days


# ---------------------------------------------------------------------------
# CLI runner
# ---------------------------------------------------------------------------

def _utf8_env():
    env = os.environ.copy()
    env["PYTHONUTF8"] = "1"
    env["PYTHONIOENCODING"] = "utf-8"
    return env


class CliResult:
    def __init__(self, cmd, returncode, stdout, stderr, cwd):
        self.cmd = cmd
        self.returncode = returncode
        self.stdout = stdout or ""
        self.stderr = stderr or ""
        self.cwd = cwd

    @property
    def combined(self):
        return self.stdout + "\n" + self.stderr

    def json(self):
        try:
            return json.loads(self.stdout)
        except Exception as exc:  # pragma: no cover - diagnostic path
            raise AssertionError(
                "CLI stdout must be 100% valid JSON.\n"
                f"cmd={self.cmd}\nexit={self.returncode}\n"
                f"stdout={self.stdout[:3000]!r}\nstderr={self.stderr[:3000]!r}"
            ) from exc


def fmt_cli(r: CliResult) -> str:
    return (
        f"cmd={r.cmd}\ncwd={r.cwd}\nexit={r.returncode}\n"
        f"stdout={r.stdout[:4000]!r}\nstderr={r.stderr[:4000]!r}"
    )


def db_path(course) -> Path:
    return Path(course) / "_agent" / "prep" / "prep.db"


def _ro_uri(path: Path) -> str:
    return path.resolve().as_uri() + "?mode=ro"


def query_db(course, sql, params=()):
    path = db_path(course)
    conn = sqlite3.connect(_ro_uri(path), uri=True)
    conn.row_factory = sqlite3.Row
    try:
        return [dict(row) for row in conn.execute(sql, params).fetchall()]
    finally:
        conn.close()


def db_snapshot(course):
    out = {}
    for table in ("course", "points", "rounds", "grades", "clues"):
        try:
            out[table] = query_db(course, f"SELECT * FROM {table} ORDER BY rowid")
        except sqlite3.Error:
            out[table] = None
    return out


def set_round_times(course, round_id, published_at=_UNSET, graded_at=_UNSET):
    """TEST FIXTURE ONLY: simulate clock passage/rollback by ageing timestamps.

    The contract exposes no CLI flag to control the wall clock; A05/A08 need
    deterministic same-second / rollback / cross-day scenarios.  This helper
    rewrites only ``published_at`` / ``graded_at`` in the test's own SQLite
    file and never touches any other column or table.
    """
    sets = []
    params = []
    if published_at is not _UNSET:
        sets.append("published_at=?")
        params.append(published_at)
    if graded_at is not _UNSET:
        sets.append("graded_at=?")
        params.append(graded_at)
    if not sets:
        return
    params.append(norm_id(round_id))
    conn = sqlite3.connect(str(db_path(course)))
    try:
        conn.execute(f"UPDATE rounds SET {', '.join(sets)} WHERE id=?", params)
        conn.commit()
    finally:
        conn.close()


class PrepTestCase(unittest.TestCase):
    maxDiff = None

    def setUp(self):
        self._tmpdir = tempfile.TemporaryDirectory(prefix="exam-prep-test-")
        self.tmp = Path(self._tmpdir.name)
        self.course = self.tmp / "course"
        self.course.mkdir()
        self._input_counter = 0

    def tearDown(self):
        self._tmpdir.cleanup()

    # -- course dirs -----------------------------------------------------
    def new_course(self, name="course", init=True, course_name="测试课程", exam_date="2026-12-20"):
        self.course = self.tmp / name
        self.course.mkdir(parents=True, exist_ok=True)
        if init:
            self.init_course(course_name, exam_date)
        return self.course

    def _c(self, course=None):
        return Path(course) if course is not None else self.course

    # -- raw CLI ---------------------------------------------------------
    def run_cli(self, *args, obj=_UNSET, raw_stdin=_UNSET, use_file=False,
                course=None, cwd=None, timeout=120):
        course_dir = self._c(course)
        cmd = [sys.executable, str(PREP_SCRIPT), "--dir", str(course_dir)]
        arg_list = [str(a) for a in args]
        data = None
        if obj is not _UNSET:
            if use_file:
                self._input_counter += 1
                input_dir = self.tmp / "inputs"
                input_dir.mkdir(exist_ok=True)
                fpath = input_dir / f"input_{self._input_counter}.json"
                fpath.write_text(json.dumps(obj, ensure_ascii=False), encoding="utf-8")
                arg_list += ["--file", str(fpath)]
            else:
                arg_list += ["--stdin"]
                data = json.dumps(obj, ensure_ascii=False)
        elif raw_stdin is not _UNSET:
            arg_list += ["--stdin"]
            data = raw_stdin
        cmd += arg_list
        run_cwd = Path(cwd) if cwd is not None else course_dir
        proc = subprocess.run(
            cmd, input=data, cwd=str(run_cwd),
            capture_output=True, encoding="utf-8", errors="replace",
            timeout=timeout, env=_utf8_env(),
        )
        return CliResult(cmd, proc.returncode, proc.stdout, proc.stderr, str(run_cwd))

    def ok(self, *args, **kw):
        r = self.run_cli(*args, **kw)
        self.assertEqual(r.returncode, 0, "expected exit 0\n" + fmt_cli(r))
        return r

    def ok_json(self, *args, **kw):
        return self.ok(*args, **kw).json()

    def fail(self, *args, **kw):
        expect_code = kw.pop("expect_code", 1)
        r = self.run_cli(*args, **kw)
        self.assertNotEqual(r.returncode, 0, "expected a non-zero exit\n" + fmt_cli(r))
        if expect_code is not None:
            self.assertEqual(r.returncode, expect_code, f"expected exit {expect_code}\n" + fmt_cli(r))
        self.assertTrue(r.stderr.strip(), "errors must be written to stderr\n" + fmt_cli(r))
        return r

    def assert_mentions(self, text, *needles):
        low = text.lower()
        if not any(str(n) in text or str(n).lower() in low for n in needles):
            self.fail(f"expected error text to mention one of {needles!r}, got: {text!r}")

    # -- domain shorthands ----------------------------------------------
    def init_course(self, name="测试课程", exam_date="2026-12-20", course=None):
        args = ["init", "--name", name]
        if exam_date is not None:
            args += ["--exam-date", exam_date]
        data = self.ok_json(*args, course=course)
        self.assertTrue(data.get("ok"), f"init must return ok=true: {data!r}")
        self.assertEqual(data.get("db"), "_agent/prep/prep.db")
        cdir = self._c(course)
        self.assertTrue(db_path(cdir).is_file(), f"db missing after init: {db_path(cdir)}")
        self.assertTrue((cdir / "_agent" / "prep" / "assets").is_dir())
        self.assertTrue((cdir / "_agent" / "prep" / "views").is_dir())
        return data

    def add_points(self, specs, use_file=True, course=None):
        data = self.ok_json("point", "import", obj=specs, use_file=use_file, course=course)
        self.assertIsInstance(data, dict)
        self.assertIn("imported", data)
        self.assertIn("warnings", data)
        ids = norm_ids(data["imported"])
        self.assertEqual(len(ids), len(specs), f"imported id count mismatch: {data!r}")
        return ids

    def points(self, *extra, course=None):
        data = self.ok_json("point", "list", "--json", *extra, course=course)
        self.assertIsInstance(data, dict)
        self.assertIn("points", data)
        return {norm_id(p["id"]): p for p in data["points"]}

    def point(self, pid, course=None):
        return self.points(course=course)[norm_id(pid)]

    def assert_point(self, pid, course=None, **expected):
        p = self.point(pid, course=course)
        for key, want in expected.items():
            got = p.get(key)
            if key == "active_causes":
                got = set(got or [])
                want = set(want)
            elif key == "preliminary_reasons":
                got = list(got or [])
                want = list(want)
            self.assertEqual(got, want, f"point {pid} field {key!r} mismatch; point={p!r}")
        return p

    def update_points(self, items, use_file=True, course=None):
        return self.ok_json("point", "update", obj=items, use_file=use_file, course=course)

    def split_point(self, pid, children, use_file=False, course=None):
        return self.ok_json("point", "split", str(pid), obj=children, use_file=use_file, course=course)

    def status(self, *extra, course=None):
        return self.ok_json("status", "--json", *extra, course=course)

    def course_set(self, payload, use_file=True, course=None):
        return self.ok_json("course", "set", obj=payload, use_file=use_file, course=course)

    def course_show(self, *extra, course=None):
        return self.ok_json("course", "show", "--json", *extra, course=course)

    def draft(self, payload, use_file=True, course=None):
        data = self.ok_json("round", "draft", obj=payload, use_file=use_file, course=course)
        self.assertEqual(data.get("state"), "草稿", f"draft state mismatch: {data!r}")
        self.assertIn("round_id", data)
        self.assertIn("parts", data)
        self.assertIn("reminder", data)
        return data

    def draft_fail_or_publish(self, payload, course=None):
        """Draft then publish; return the first rejecting result (if any)."""
        r = self.run_cli("round", "draft", obj=payload, use_file=True, course=course)
        if r.returncode != 0:
            return r, None
        rid = norm_id(r.json()["round_id"])
        r2 = self.run_cli("round", "publish", str(rid), course=course)
        return r2, rid

    def publish(self, rid, course=None):
        data = self.ok_json("round", "publish", str(rid), course=course)
        self.assertEqual(data.get("state"), "待批改", f"publish state mismatch: {data!r}")
        return data

    def draft_and_publish(self, payload, use_file=True, course=None):
        d = self.draft(payload, use_file=use_file, course=course)
        rid = norm_id(d["round_id"])
        p = self.publish(rid, course=course)
        return rid, d, p

    def grade(self, rid, parts, use_file=False, course=None):
        data = self.ok_json("round", "grade", str(rid), obj={"parts": parts},
                            use_file=use_file, course=course)
        self.assertEqual(data.get("state"), "已批改", f"grade state mismatch: {data!r}")
        return data

    def grade_fail(self, rid, parts, use_file=False, course=None):
        return self.fail("round", "grade", str(rid), obj={"parts": parts},
                         use_file=use_file, course=course)

    def show(self, rid, *flags, course=None):
        return self.ok_json("round", "show", str(rid), *flags, "--json", course=course)

    def delete_round(self, rid, course=None):
        return self.ok_json("round", "delete", str(rid), course=course)

    def clue_add(self, items, use_file=False, course=None):
        data = self.ok_json("clue", "add", obj=items, use_file=use_file, course=course)
        return norm_ids(data["added"])

    def clue_list(self, *flags, course=None):
        return self.ok_json("clue", "list", *flags, "--json", course=course)

    def clue_resolve(self, items, use_file=False, course=None):
        data = self.ok_json("clue", "resolve", obj=items, use_file=use_file, course=course)
        return norm_ids(data["resolved"])

    def export_text(self, *args, course=None, cwd=None):
        return self.ok("export", *args, course=course, cwd=cwd).stdout

    # -- database reads --------------------------------------------------
    def db_query(self, sql, params=(), course=None):
        return query_db(self._c(course), sql, params)

    def db_rounds(self, course=None):
        return self.db_query("SELECT * FROM rounds ORDER BY id", course=course)

    def db_round(self, rid, course=None):
        rows = self.db_query("SELECT * FROM rounds WHERE id=?", (norm_id(rid),), course=course)
        self.assertEqual(len(rows), 1, f"round {rid} not found")
        return rows[0]

    def db_grades(self, rid=None, course=None):
        if rid is None:
            return self.db_query("SELECT * FROM grades ORDER BY round_id, part_key, point_id", course=course)
        return self.db_query(
            "SELECT * FROM grades WHERE round_id=? ORDER BY part_key, point_id",
            (norm_id(rid),), course=course,
        )

    def snapshot(self, course=None):
        return db_snapshot(self._c(course))

    # -- files -----------------------------------------------------------
    def root_page(self, course=None):
        return self._c(course) / "练习.html"

    def view_page(self, rid, course=None):
        return self._c(course) / "_agent" / "prep" / "views" / f"r{norm_id(rid)}.html"

    def assets_dir(self, course=None):
        return self._c(course) / "_agent" / "prep" / "assets"


# ---------------------------------------------------------------------------
# paper / grade payload builders
# ---------------------------------------------------------------------------

def pt_ref(pid, main=True, objective=False):
    return {"point_id": pid, "is_main": bool(main), "is_objective": bool(objective)}


def part(key, points, prompt="请完成本小问。", answer="标准答案文本", rubric="采分点文本", **extra):
    d = {
        "key": key,
        "prompt": prompt,
        "points": list(points),
        "answer": answer,
        "rubric": rubric,
    }
    d.update(extra)
    return d


def question(key, title, stem, parts, **extra):
    d = {"key": key, "title": title, "stem": stem, "parts": list(parts)}
    d.update(extra)
    return d


def paper(title, questions):
    return {"title": title, "questions": list(questions)}


def simple_paper(title, parts, stem="共用题干：请根据条件完成各小问。",
                 qkey="q1", qtitle="综合题", **qextra):
    return paper(title, [question(qkey, qtitle, stem, parts, **qextra)])


def single_point_paper(title, pid, *, main=True, objective=False,
                       part_key="q1.1", prompt="请完成本小问。",
                       answer="标准答案文本", rubric="采分点文本",
                       stem="共用题干：请根据条件完成各小问。"):
    return simple_paper(
        title,
        [part(part_key, [pt_ref(pid, main=main, objective=objective)],
              prompt=prompt, answer=answer, rubric=rubric)],
        stem=stem,
    )


def res(pid, result, causes=None, **extra):
    d = {"point_id": pid, "result": result}
    if causes is not None:
        d["causes"] = list(causes)
    elif result in ("全对", "非独立", "未做", "废题"):
        d["causes"] = []
    d.update(extra)
    return d


def gpart(part_key, results=None, *, answer_text="学习者的作答内容",
          analysis_md="本小问解析说明。", answer_refs=None, correction=None, **extra):
    d = {
        "part": part_key,
        "answer_text": answer_text,
        "analysis_md": analysis_md,
    }
    if answer_refs is not None:
        d["answer_refs"] = answer_refs
    if results is not None:
        d["results"] = list(results)
    if correction is not None:
        d["correction"] = correction
    d.update(extra)
    return d


def point_spec(name, chapter="第1章 基础", criteria=None, scope="考内",
               weight=2, code="", source="", scope_note=""):
    if criteria is None:
        criteria = f"能独立完成「{name}」的验收任务并给出可验证结果。"
    d = {
        "chapter": chapter,
        "name": name,
        "criteria": criteria,
        "scope": scope,
        "weight": weight,
    }
    if code:
        d["code"] = code
    if source:
        d["source"] = source
    if scope_note:
        d["scope_note"] = scope_note
    return d


# ---------------------------------------------------------------------------
# show-json navigation helpers
# ---------------------------------------------------------------------------

def grade_row_value(row, base):
    """Read ``base`` from a show/grade row accepting both ``base`` and ``base_json``."""
    if base in row:
        value = row[base]
    elif base + "_json" in row:
        value = row[base + "_json"]
    else:
        return None
    if isinstance(value, str) and (base.endswith("s") or base in ("causes", "answer_refs")):
        try:
            value = json.loads(value)
        except Exception:
            pass
    return value


def find_part_dicts(obj, part_key):
    found = []

    def rec(o):
        if isinstance(o, dict):
            key = o.get("key", o.get("part_key", o.get("part")))
            if key == part_key and any(
                k in o for k in ("prompt", "points", "answer", "rubric", "correction",
                                 "effective_answer", "effective_rubric")
            ):
                found.append(o)
            for v in o.values():
                rec(v)
        elif isinstance(o, list):
            for v in o:
                rec(v)

    rec(obj)
    return found


def find_dicts_with_key(obj, wanted_key):
    out = []

    def rec(o):
        if isinstance(o, dict):
            if wanted_key in o:
                out.append(o)
            for v in o.values():
                rec(v)
        elif isinstance(o, list):
            for v in o:
                rec(v)

    rec(obj)
    return out


# ---------------------------------------------------------------------------
# media fixtures
# ---------------------------------------------------------------------------

PNG_1X1 = base64.b64decode(
    "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mP8/x8AAusB9Wl2nWQAAAAASUVORK5CYII="
)


def unique_png_bytes(n: int) -> bytes:
    return PNG_1X1 + b"\n# exam-prep test image " + str(int(n)).encode("ascii")


def unique_jpg_bytes(n: int) -> bytes:
    return b"\xff\xd8\xff\xe0" + b"exam-prep-jpeg-" + str(int(n)).encode("ascii") + b"\xff\xd9"


def write_bytes(path, data: bytes) -> Path:
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(data)
    return path


# ---------------------------------------------------------------------------
# HTML DOM parser + helpers
# ---------------------------------------------------------------------------

VOID_TAGS = {
    "area", "base", "br", "col", "embed", "hr", "img", "input",
    "link", "meta", "param", "source", "track", "wbr",
}


class HtmlNode:
    def __init__(self, tag, attrs=None, parent=None):
        self.tag = tag
        self.attrs = {str(k).lower(): ("" if v is None else v) for k, v in (attrs or [])}
        self.parent = parent
        self.children = []

    @property
    def id(self):
        return self.attrs.get("id", "")

    def classes(self):
        return [c for c in self.attrs.get("class", "").split() if c]

    def has_class(self, cls):
        return cls in self.classes()

    def descendants(self):
        for ch in self.children:
            if isinstance(ch, HtmlNode):
                yield ch
                yield from ch.descendants()

    def find_all(self, tag=None, cls=None, id=None):
        out = []
        for n in self.descendants():
            if tag is not None and n.tag != tag:
                continue
            if cls is not None and not n.has_class(cls):
                continue
            if id is not None and n.id != id:
                continue
            out.append(n)
        return out

    def find(self, tag=None, cls=None, id=None):
        found = self.find_all(tag=tag, cls=cls, id=id)
        return found[0] if found else None

    def text(self, skip=()):
        parts = []

        def rec(node):
            if isinstance(node, str):
                parts.append(node)
                return
            if node.tag in skip:
                return
            for ch in node.children:
                rec(ch)

        for ch in self.children:
            rec(ch)
        return "".join(parts)

    def visible_text(self):
        return self.text(skip=("script", "style"))


class _DomBuilder(HTMLParser):
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.root = HtmlNode("#document")
        self.stack = [self.root]

    def handle_starttag(self, tag, attrs):
        node = HtmlNode(tag.lower(), attrs, self.stack[-1])
        self.stack[-1].children.append(node)
        if node.tag not in VOID_TAGS:
            self.stack.append(node)

    def handle_startendtag(self, tag, attrs):
        node = HtmlNode(tag.lower(), attrs, self.stack[-1])
        self.stack[-1].children.append(node)

    def handle_endtag(self, tag):
        tag = tag.lower()
        for i in range(len(self.stack) - 1, 0, -1):
            if self.stack[i].tag == tag:
                del self.stack[i:]
                return

    def handle_data(self, data):
        self.stack[-1].children.append(data)


def parse_html(text: str) -> HtmlNode:
    builder = _DomBuilder()
    builder.feed(text)
    builder.close()
    return builder.root


def load_html(path) -> HtmlNode:
    return parse_html(Path(path).read_text(encoding="utf-8"))


def html_text(path) -> str:
    return Path(path).read_text(encoding="utf-8")


def find_by_id(root: HtmlNode, wanted_id: str):
    for n in root.descendants():
        if n.id == wanted_id:
            return n
    return None


def find_part_section(root: HtmlNode, part_key: str) -> HtmlNode:
    wanted = f"p-{part_key}"
    for n in root.descendants():
        if n.tag == "section" and n.has_class("part") and n.id == wanted:
            return n
    for n in root.descendants():
        if n.tag == "section" and n.has_class("part") and n.id.endswith(part_key):
            return n
    ids = [n.id for n in root.descendants() if n.tag == "section"]
    raise AssertionError(f"section.part for {part_key!r} (id={wanted!r}) not found; sections={ids!r}")


def css_text(root: HtmlNode) -> str:
    return "\n".join(s.text() for s in root.find_all(tag="style"))


def script_texts(root: HtmlNode):
    return [s.text() for s in root.find_all(tag="script")]


def all_scripts_text(root: HtmlNode) -> str:
    return "\n".join(script_texts(root))


def img_srcs(root: HtmlNode):
    return [img.attrs.get("src", "") for img in root.find_all(tag="img")]


def decode_data_uri(src: str):
    m = re.match(r"^data:([^;,]*)(;base64)?,(.*)$", src, flags=re.S)
    if not m:
        return None
    payload = m.group(3)
    if m.group(2):
        return base64.b64decode(re.sub(r"\s+", "", payload))
    return unquote_to_bytes(payload)


def decoded_images(root: HtmlNode):
    out = []
    for src in img_srcs(root):
        data = decode_data_uri(src)
        if data is not None:
            out.append(data)
    return out


def find_meta_csp(root: HtmlNode):
    for m in root.find_all(tag="meta"):
        if m.attrs.get("http-equiv", "").lower() == "content-security-policy":
            return m.attrs.get("content")
    return None


# ---------------------------------------------------------------------------
# tiny CSS parser (for print/filter rules assertions)
# ---------------------------------------------------------------------------

def _parse_css_blocks(text):
    blocks = []
    i = 0
    buf = ""
    n = len(text)
    while i < n:
        ch = text[i]
        if ch == "{":
            prelude = buf.strip()
            buf = ""
            depth = 1
            j = i + 1
            while j < n and depth:
                if text[j] == "{":
                    depth += 1
                elif text[j] == "}":
                    depth -= 1
                j += 1
            body = text[i + 1:j - 1]
            blocks.append((prelude, body))
            i = j
        elif ch == "}":
            buf = ""
            i += 1
        elif ch == ";":
            if not buf.strip().startswith("@"):
                buf = ""
            i += 1
        else:
            buf += ch
            i += 1
    return blocks


def iter_css_rules(css: str):
    """Yield ``(media_context, selector, declarations)`` rules."""
    text = re.sub(r"/\*.*?\*/", "", css or "", flags=re.S)
    out = []

    def rec(src, media):
        for prelude, body in _parse_css_blocks(src):
            pre = prelude.strip()
            if pre.lower().startswith("@media"):
                rec(body, pre)
            elif pre.startswith("@"):
                if "{" in body:
                    rec(body, media)
            elif pre:
                out.append((media, pre, body))

    rec(text, "")
    return out


def rules_matching(css: str, selector_pattern: str):
    return [
        (media, sel, decl)
        for media, sel, decl in iter_css_rules(css)
        if re.search(selector_pattern, sel)
    ]
