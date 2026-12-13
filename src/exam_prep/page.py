"""Publish a single offline snapshot after the course transaction commits."""

import base64
import hashlib
import os
import re
from datetime import datetime
from html import escape
from pathlib import Path
from uuid import uuid4

from .derive import FAIL
from .practice import can_reveal, public_note

DIR = Path(__file__).parent
NAME = "练习.html"
ACTIVE = ("待交付", "已发", "批改中")


def schedule(c, cmd, o, x):
    if cmd not in (
        "round publish",
        "round prepare",
        "round confirm",
        "round close",
        "round cancel",
        "round grade",
        "correct",
        "review resolve",
        "page rebuild",
    ):
        return False
    active = [r for r in c.all("round") if r["state"] in ACTIVE]
    rid = c.info.get("page_round")
    if cmd == "round publish" or cmd == "round prepare" and o.publish:
        if active:
            raise ValueError("请先处理已有轮次 " + active[0]["id"])
        return True
    if not rid and active:
        if len(active) > 1:
            if cmd == "round cancel":
                return False
            raise ValueError("请先撤销多余待交付卷")
        c.info["page_round"] = rid = active[0]["id"]
        return True
    if cmd == "page rebuild":
        if not rid:
            raise ValueError("尚无已发布试卷")
        return True
    if cmd in ("round cancel", "round confirm"):
        return rid == o.round
    if cmd == "round close" or cmd == "round grade" and o.close:
        return c.attempt(o.attempt)["id"] == rid
    if cmd in ("review resolve", "correct") and rid:
        return c.get(rid, "round")["state"] == "已结案" and any(
            j["round"] == rid and j["id"] == x.get("id") for j in c.current()
        )
    return False


def mark(c, cmd, result):
    info = c.info
    if cmd in ("round prepare", "round publish"):
        info["page_round"] = result["round"]
        info["published"] = datetime.now().strftime("%m-%d %H:%M")
    info.setdefault("page_owner", uuid4().hex)
    info["page_revision"] = uuid4().hex
    c.update("c1", info)


def status(c):
    dest = c.root / NAME
    if dest.is_symlink() or dest.exists() and not dest.is_file():
        return "路径冲突"
    if not dest.exists():
        return "缺失" if c.info.get("page_round") else "未发布"
    with dest.open("rb") as f:
        head = f.read(180)
    owner = c.info.get("page_owner")
    if not owner or not head.startswith(f"<!doctype html><!--prep:{owner}:".encode()):
        return "路径冲突"
    return "当前" if c.info["page_revision"].encode() in head else "过期"


def publish(c):
    if status(c) == "路径冲突":
        raise ValueError("练习.html 不是本课程生成文件")
    r = c.get(c.info["page_round"], "round")
    data = render(c, r).encode()
    limit = int(os.getenv("PREP_PAGE_MAX_BYTES", "0"))
    if limit and len(data) > limit:
        raise ValueError(f"页面 {len(data)} 字节超限，检查题图与公式资源")
    path = c.root / "_agent/prep/page.pending"
    if path.resolve() != path:
        raise ValueError("工作层路径冲突")
    path.parent.mkdir(parents=True, exist_ok=True)
    if path.exists():
        with path.open("rb") as f:
            if not f.read(120).startswith(
                f"<!doctype html><!--prep:{c.info['page_owner']}:".encode()
            ):
                raise ValueError("待发布路径冲突")
        path.unlink()
    f = path.open("xb")
    try:
        with f:
            f.write(data)
        os.replace(path, c.root / NAME)
    finally:
        path.unlink(missing_ok=True)
    return dict(file=NAME, mode=r["state"], bytes=len(data), updated=True)


TOKEN = re.compile(r"`([^`]+)`|\\\((.+?)\\\)|\$\$(.+?)\$\$", re.S)


def inline(s):
    def token(m):
        if m[1]:
            return "<code>" + escape(m[1]) + "</code>"
        return (
            '<span class="math" data-block="'
            + str(int(bool(m[3])))
            + '">'
            + escape(m[2] or m[3])
            + "</span>"
        )

    chunks = []
    i = 0
    for m in TOKEN.finditer(s):
        chunks.extend((escape(s[i : m.start()]), token(m)))
        i = m.end()
    return "".join(chunks) + escape(s[i:])


LABEL = re.compile(r"[^\s|][^|]{0,23}[：:]$")


def _is_label(line):
    return bool(LABEL.fullmatch(line.strip()))


def _table(rows):
    cells = []
    for n, row in enumerate(rows):
        if n == 1:
            continue
        tag = "th" if n == 0 else "td"
        cells.append(
            "<tr>"
            + "".join(
                f"<{tag}>" + inline(cell.replace(r"\|", "|")) + f"</{tag}>"
                for cell in row
            )
            + "</tr>"
        )
    return "<table>" + "".join(cells) + "</table>"


def _blocks(s):
    blocks = []
    lines = s.splitlines()
    i = 0
    while i < len(lines):
        line = lines[i]
        i += 1
        if line.startswith("```"):
            start = i
            while i < len(lines) and lines[i].strip() != "```":
                i += 1
            blocks.append(
                ("pre", "<pre>" + escape("\n".join(lines[start:i])) + "</pre>")
            )
            i += 1
        elif (
            line.strip().startswith("|")
            and i < len(lines)
            and re.fullmatch(r"\s*\|(?:\s*:?-{3,}:?\s*\|)+\s*", lines[i])
        ):
            start = i - 1
            i += 1
            while i < len(lines) and lines[i].strip().startswith("|"):
                i += 1
            rows = [
                re.split(r"(?<!\\)\|", l.strip().strip("|")) for l in lines[start:i]
            ]
            if len({len(row) for row in rows}) != 1:
                blocks.append(
                    ("pre", "<pre>" + escape("\n".join(lines[start:i])) + "</pre>")
                )
            else:
                blocks.append(("table", _table(rows)))
        elif not line.strip():
            blocks.append(("blank",))
        else:
            raw = line
            while line.count("$$") == 1 and i < len(lines):
                line += "\n" + lines[i]
                i += 1
            blocks.append(("text", inline(line), raw))
    return blocks


def _group(blocks):
    n = len(blocks)

    def table_at(k):
        label = None
        while k < n and blocks[k][0] == "blank":
            k += 1
        if k < n and blocks[k][0] == "text" and _is_label(blocks[k][2]):
            label = blocks[k][2]
            k += 1
            while k < n and blocks[k][0] == "blank":
                k += 1
        if k < n and blocks[k][0] == "table":
            return label, k
        return None, None

    out = []
    i = 0
    while i < n:
        label, j = table_at(i)
        if j is None:
            out.append(blocks[i])
            i += 1
            continue
        tables = []
        while j is not None:
            tables.append({"label": label, "html": blocks[j][1]})
            i = j + 1
            label, j = table_at(i)
        out.append(("tables", tables))
    return out


def _tables_html(tables):
    if len(tables) == 1:
        t = tables[0]
        cap = f'<div class="cap">{inline(t["label"])}</div>' if t["label"] else ""
        return '<div class="wide">' + cap + t["html"] + "</div>"
    return (
        '<div class="tables">'
        + "".join(
            '<div class="tbl">'
            + (f'<div class="cap">{inline(t["label"])}</div>' if t["label"] else "")
            + t["html"]
            + "</div>"
            for t in tables
        )
        + "</div>"
    )


def rich(s):
    blocks = _group(_blocks(s))
    parts = []
    i = 0
    n = len(blocks)
    while i < n:
        if blocks[i][0] == "tables":
            parts.append(_tables_html(blocks[i][1]))
            i += 1
            continue
        run = []
        while i < n and blocks[i][0] != "tables":
            block = blocks[i]
            if block[0] == "blank":
                if run and run[-1] != "":
                    run.append("")
            else:
                run.append(block[1])
            i += 1
        while run and run[0] == "":
            run.pop(0)
        while run and run[-1] == "":
            run.pop()
        if run:
            parts.append('<div class="text">' + "\n".join(run) + "</div>")
    return '<div class="rich">' + "".join(parts) + "</div>"


def picture(root, name):
    path = root / name
    if path.resolve() != path or path.parent != root / "_agent/prep/assets":
        raise ValueError("题图路径越界")
    data = path.read_bytes()
    if hashlib.sha256(data).hexdigest() != path.stem:
        raise ValueError("题图摘要不符")
    if data.startswith(b"\x89PNG\r\n\x1a\n"):
        mime = "png"
    elif data.startswith(b"\xff\xd8\xff"):
        mime = "jpeg"
    elif data.startswith(b"RIFF") and data[8:12] == b"WEBP":
        mime = "webp"
    else:
        raise ValueError("题图需为 PNG、JPEG 或 WebP")
    return f"data:image/{mime};base64," + base64.b64encode(data).decode()


def feedback(p, a, js, complete, slots):
    error = any(j.get("result") == FAIL for j in js)
    review = any(j["disposition"] == "待复核" for j in js)
    label = " · ".join(dict.fromkeys(j.get("result", j["disposition"]) for j in js))
    answer = "暂不判定" if complete else "同组仍有未作答内容"
    notes = ""
    if complete and can_reveal(js, slots, p["key"]):
        answer = p["private"]["answer"]
        notes = "".join(rich(n) for n in map(public_note, js) if n)
    first, _, rest = answer.partition("\n\n")
    solution = (
        rich(first) + "<details><summary>详细解答</summary>" + rich(rest) + "</details>"
        if rest and not any(k in answer for k in ("$$", "```"))
        else rich(answer)
    )
    original = a.get(
        "answer", "原答见提交材料" if a.get("locator") else a.get("state", "未作答")
    )
    cls = (" error" if error else "") + (" review" if review else "")
    return (
        cls,
        f'<div class="assessment"><strong>{escape(label)}</strong><div class="pair"><div><small>你的作答</small>{rich(original)}</div><div><small>标准答案</small>{solution}</div></div>{notes}</div>',
    )


def render(c, r):
    info = c.info
    graded = r["state"] == "已结案"
    title = escape(info.get("name") or "练习")
    number = f"第 {r['number']:02} 轮" if "number" in r else "本次试卷 · 待确认"
    nav = []
    body = []
    images = {}
    if graded:
        c.apply_answers(r)
        slots = c.slots(r["id"])
        answers = c.responses(r["number"])
        grades = [j for j in c.current() if j["round"] == r["id"]]
    if r["state"] == "已撤销":
        number = "本轮已撤销，等待新卷"
        questions = []
    else:
        questions = r["questions"]
    for n, q in enumerate(questions, 1):
        nav.append(f'<a href="#q{n}">第 {n} 题</a>')
        body.append(f'<article id="q{n}"><h2>第 {n} 题</h2>' + rich(q["stem"]))
        for k, name in enumerate(q.get("images", []), 1):
            if name in images:
                body.append(
                    f'<a class="repeat" href="#{images[name]}">查看同一附图（第 {n} 题图 {k}）</a>'
                )
                continue
            images[name] = f"img{n}-{k}"
            body.append(
                f'<button class="figure" id="{images[name]}"><img alt="第 {n} 题图 {k}" src="{picture(c.root, name)}"></button>'
            )
        complete = graded and all(
            answers.get(p["key"], {}).get("state") in ("已作答", "交白卷")
            for p in q["parts"]
        )
        for i, p in enumerate(q["parts"], 1):
            cls = detail = badge = ""
            if graded:
                js = [j for j in grades if j["part"] == p["key"]]
                cls, detail = feedback(
                    p, answers.get(p["key"], {}), js, complete, slots
                )
                badge = (
                    '<span class="badge">'
                    + ("有误 " if "error" in cls else "")
                    + ("待复核" if "review" in cls else "")
                    + "</span>"
                )
            anchor = f"q{n}p{i}"
            nav.append(f'<a class="sub{cls}" href="#{anchor}">{n}.{i}{badge}</a>')
            body.append(
                f'<section id="{anchor}" class="part{cls}"><b>（{i}）</b>'
                + rich(p["prompt"])
                + detail
                + "</section>"
            )
        body.append("</article>")
    controls = (
        ""
        if not graded
        else '<button id="switcher">查看试卷</button><select aria-label="筛选评阅"><option value="">全部</option><option value="error">有误</option><option value="review">待复核</option></select>'
    )
    content = "".join(body)
    math = ""
    if 'class="math"' in content:
        license_text = (DIR / "vendor/KaTeX-LICENSE.txt").read_text(encoding="utf8")
        js = (DIR / "vendor/katex.min.js").read_text(encoding="utf8")
        math = f"<!--{license_text}--><script>{js}</script>"
    template = (DIR / "practice.html").read_text(encoding="utf8")
    values = dict(
        title=title,
        number=number,
        time=info.get("published", ""),
        controls=controls,
        nav="".join(nav),
        content=content,
        math=math,
        mode="评阅" if graded else "试卷",
    )
    return (
        f"<!doctype html><!--prep:{info['page_owner']}:{info['page_revision']}-->"
        + re.sub(r"@@(\w+)@@", lambda m: values[m[1]], template)
    )
