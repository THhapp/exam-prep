"""exam-prep v0.3 模块化引擎·富文本词法解析与全内联离线 HTML 渲染。"""
import base64
import contextlib
import html
import json
import os
import re
import tempfile
from datetime import datetime, timezone
from pathlib import Path

from .derive import derive_all
from .store import (
    EMPTY_ROOT_HTML,
    FILTER_OPTIONS,
    KATEX_PATH,
    MIME,
    R_CLASS,
    TEMPLATE_PATH,
    clue_view,
    course_dict,
    load_round_rows,
    now_utc,
    pick_root_round,
    points_map,
)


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
    if not _has_table_pipe(s):
        return False
    cells = [c.strip() for c in _split_table_row(s)]
    return bool(cells) and all(re.fullmatch(r":?-{3,}:?", c) for c in cells)


_AMOUNT_TEXT = re.compile(r"\d+(?:,\d{3})*(?:\.\d+)?")
_CLOSE_PUNCT = "|,.;:!?)]}，。；：！？）》】"


def _dollar_looks_cross_cell(s, i, close):
    """单美元公式候选跨列时判定是否为相邻金额误匹配（如 |$5|$10|、|$5|$x+1$|）。"""
    inner = s[i + 1:close]
    if "|" not in inner:
        return False
    n = len(s)
    if close + 1 < n and s[close + 1].isdigit():
        return True
    pre = inner.split("|", 1)[0].strip()
    if not _AMOUNT_TEXT.fullmatch(pre):
        return False
    if s[close - 1] == "|" and (
            (close + 1 < n and not (s[close + 1].isspace() or s[close + 1] in _CLOSE_PUNCT))
            or re.match(r"\$\|[^$\n]+\|\$", s[close:])):
        return True
    k = close + 1
    while k < n and s[k] != "|":
        if s[k] == "$" and not _escaped(s, k):
            return True
        k += 1
    return False


def _split_table_cells(line):
    """按行内代码、数学定界与转义感知切分表格行；返回 (cells, had_top_pipe)。"""
    s = line.strip()
    cells, buf = [], []
    had_pipe = False
    starts_pipe = ends_pipe = False
    i, n = 0, len(s)
    while i < n:
        c = s[i]
        if c == "\\":
            if i + 1 < n and s[i + 1] == "|" and not _escaped(s, i):
                buf.append("|")
                i += 2
                continue
            if i + 1 < n and s[i + 1] == "(" and not _escaped(s, i):
                j = s.find("\\)", i + 2)
                if j != -1:
                    buf.append(s[i:j + 2])
                    i = j + 2
                    continue
            if i + 1 < n and s[i + 1] == "$":
                buf.append(s[i:i + 2])
                i += 2
                continue
            buf.append(c)
            i += 1
            continue
        if c == "`":
            k = 1
            while i + k < n and s[i + k] == "`":
                k += 1
            fence = "`" * k
            j = i + k
            close = -1
            while True:
                j = s.find(fence, j)
                if j == -1:
                    break
                if (j == 0 or s[j - 1] != "`") and (j + k == n or s[j + k] != "`"):
                    close = j
                    break
                j += 1
            if close != -1:
                buf.append(s[i:close + k])
                i = close + k
                continue
            buf.append(fence)
            i += k
            continue
        if c == "$":
            if i + 1 < n and s[i + 1] == "$":
                j = s.find("$$", i + 2)
                if j != -1:
                    buf.append(s[i:j + 2])
                    i = j + 2
                    continue
                buf.append("$$")
                i += 2
                continue
            if i + 1 < n and not s[i + 1].isspace() and not _escaped(s, i):
                j, close = i + 1, -1
                while j < n:
                    if s[j] == "$" and not (j + 1 < n and s[j + 1] == "$") \
                            and not _escaped(s, j):
                        if s[j - 1].isspace():
                            if j + 1 < n and not s[j + 1].isspace():
                                break
                        else:
                            close = j
                            break
                    j += 1
                if close != -1 and not _dollar_looks_cross_cell(s, i, close):
                    buf.append(s[i:close + 1])
                    i = close + 1
                    continue
            buf.append("$")
            i += 1
            continue
        if c == "|":
            had_pipe = True
            if i == 0:
                starts_pipe = True
            if i == n - 1:
                ends_pipe = True
            cells.append("".join(buf))
            buf = []
            i += 1
            continue
        buf.append(c)
        i += 1
    cells.append("".join(buf))
    if starts_pipe and cells:
        cells = cells[1:]
    if ends_pipe and cells:
        cells = cells[:-1]
    return [c.strip() for c in cells], had_pipe


def _split_table_row(line):
    cells, _ = _split_table_cells(line)
    return cells


def _has_table_pipe(line):
    _, had_pipe = _split_table_cells(line)
    return had_pipe


def _parse_table(lines, i, caption_html):
    header = _split_table_row(lines[i])
    rows, i = [], i + 2
    while i < len(lines) and lines[i].strip() and _has_table_pipe(lines[i]):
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
        if not _has_table_pipe(line) and s.endswith(("：", ":")) and i + 1 < n and _has_table_pipe(lines[i + 1]) \
                and i + 2 < n and _is_table_sep(lines[i + 2]):
            tbl, i = _parse_table(lines, i + 1, inline(s))
            table_buf.append(tbl)
            continue
        if _has_table_pipe(line) and i + 1 < n and _is_table_sep(lines[i + 1]):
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
            if _has_table_pipe(nxt) and i + 1 < n and _is_table_sep(lines[i + 1]):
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
    except (ValueError, OSError):
        return f'<p class="erratum">附件缺失：{esc(filename)}（{esc(alt)}）</p>'
    return f'<button class="figure" type="button"><img src="{uri}" alt="{esc(alt)}"></button>'


def fmt_time(ts):
    if not ts:
        return ""
    return datetime.strptime(ts, "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=timezone.utc).astimezone().strftime("%Y-%m-%d %H:%M")


def render_overview_html(conn):
    """右上角总览浮层：只展示进度/状态/计划/线索，绝不包含 criteria、原题、标答或采分点。"""
    course = course_dict(conn)
    derived = derive_all(conn)
    valid = [(pd, d) for pd, d in derived.values() if pd["status"] == "有效"]
    active = [(pd, d) for pd, d in valid if pd["scope"] == "考内"]
    excluded = len(valid) - len(active)
    counts = {"已过": 0, "初步过": 0, "待复测": 0, "未测": 0}
    chapters = {}
    for pd, d in valid:
        ch = chapters.setdefault(pd["chapter"], {"chapter": pd["chapter"], "passed": 0, "total": 0,
                                                 "retest": 0, "excluded": 0})
        if pd["scope"] != "考内":
            ch["excluded"] += 1
            continue
        state = d["state"]
        counts[state] = counts.get(state, 0) + 1
        ch["total"] += 1
        if state == "已过":
            ch["passed"] += 1
        elif state == "待复测":
            ch["retest"] += 1
    total = len(active)
    passed = counts["已过"]

    out = ['<div class="ov">']
    out.append('<div class="ov-sec"><div class="ov-h">总进度</div>'
               f'<div class="ov-progress-line"><strong>已过 {passed} / 考内 {total}</strong>'
               f'<span>初步过 {counts["初步过"]} · 待复测 {counts["待复测"]} · 未测 {counts["未测"]}</span></div>')
    if total:
        pct = f"{passed / total * 100:.1f}%"
        out.append(f'<div class="ov-bar" role="progressbar" aria-valuemin="0" aria-valuemax="{total}" '
                   f'aria-valuenow="{passed}"><span style="width:{pct}"></span></div>')
    elif not valid:
        out.append('<div class="ov-empty">尚未导入考点</div>')
    else:
        out.append(f'<div class="ov-empty">当前无考内考点（另有 {excluded} 个考点已标为不考/了解）</div>')
    out.append('</div>')

    priority = [(pd, d) for pd, d in active if d["state"] in ("待复测", "初步过")]

    def sort_key(item):
        pd, d = item
        seq = d["last_activity_seq"]
        return (0 if d["state"] == "待复测" else 1, -pd["weight"], -d["rounds_since_activity"],
                (seq is not None, seq or 0), pd["id"])

    priority.sort(key=sort_key)
    if priority:
        out.append('<div class="ov-sec"><div class="ov-h">待优先回炉</div>')
        for pd, d in priority[:5]:
            label = " ".join(f"{pd['code']} {pd['name']}".split()) if pd["code"] else " ".join(pd["name"].split())
            badge_cls = "is-retest" if d["state"] == "待复测" else "is-prelim"
            out.append(f'<div class="ov-item"><span class="ov-name">{esc(label)}</span>'
                       f'<span class="ov-badge {badge_cls}">{esc(d["state"])}</span></div>')
        out.append('</div>')

    if chapters:
        out.append('<div class="ov-sec"><div class="ov-h">分章进度</div>')
        for ch in chapters.values():
            if ch["total"]:
                retest = f'<span class="ov-retest">{ch["retest"]} 待复测</span>' if ch["retest"] else ""
                num = f'{ch["passed"]}/{ch["total"]}{retest}'
            else:
                num = f'0/0（{ch["excluded"]} 非考内）'
            out.append(f'<div class="ov-chapter"><span class="ov-ch-name">{esc(ch["chapter"])}</span>'
                       f'<span class="ov-ch-num">{num}</span></div>')
        out.append('</div>')

    if course["plan_md"].strip():
        out.append('<div class="ov-sec"><div class="ov-h">复习计划</div>'
                   f'<div class="ov-plan rich">{rich(course["plan_md"])}</div></div>')

    clues = [clue_view(r) for r in conn.execute("SELECT * FROM clues WHERE resolved = 0 ORDER BY id")]
    if clues:
        out.append('<div class="ov-sec"><div class="ov-h">待处理线索</div><ul class="ov-clues">')
        for c in clues:
            ch_txt = f'<span class="ov-clue-ch">[{esc(c["chapter"])}]</span> ' if c["chapter"].strip() else ""
            src_txt = f'<span class="ov-clue-src">（来源：{esc(c["source"])}）</span>' if c["source"].strip() else ""
            out.append(f'<li>{ch_txt}{esc(c["content"])}{src_txt}</li>')
        out.append('</ul></div>')

    out.append('</div>')
    return "".join(out)


def controls_html(mode):
    opts = '<option value="">全部小问</option>' + "".join(
        f'<option value="{esc(tok)}">{esc(label)}</option>' for tok, label in FILTER_OPTIONS)
    sel = f'<select id="filter-select">{opts}</select>'
    if mode == "评阅":
        return '<button id="switcher" type="button">查看试卷</button>' + sel
    if mode == "错题本":
        return sel
    return ""


def fill_template(title, heading, time_text, mode, controls, nav, content, overview=""):
    try:
        tpl = TEMPLATE_PATH.read_text(encoding="utf-8")
        katex = KATEX_PATH.read_text(encoding="utf-8")
    except OSError as exc:
        raise ValueError(f"无法读取页面模板或 KaTeX：{exc}")
    reps = {"@@title@@": esc(title), "@@heading@@": esc(heading), "@@time@@": esc(time_text), "@@mode@@": esc(mode),
            "@@controls@@": controls, "@@nav@@": nav, "@@overview@@": overview,
            "@@math@@": "<script>" + katex + "</script>", "@@content@@": content}
    return re.sub(r"@@(title|heading|time|mode|controls|nav|overview|math|content)@@",
                  lambda m: reps[m.group(0)], tpl)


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


def _write_or_raise(path, text, label):
    try:
        write_page(path, text)
    except (OSError, ValueError) as exc:
        raise ValueError(f"{label} {path} 失败：{exc}") from None


def order_part_rows(part, rows):
    by_pid = {r["point_id"]: r for r in rows}
    ordered = [by_pid[pt["point_id"]] for pt in part["points"] if pt["point_id"] in by_pid]
    seen = {r["point_id"] for r in ordered}
    return ordered + [r for r in rows if r["point_id"] not in seen]


ASSESSMENT_SEVERITY = (("有错", "is-err"), ("粗心", "is-slip"), ("非独立", "is-dep"),
                       ("废题", "is-void"), ("未做", "is-skip"), ("全对", "is-ok"))


def render_assessment(paths, pmap, part, rows):
    verdicts = []
    for r in rows:
        name = pmap.get(r["point_id"], {}).get("name", f"p{r['point_id']}")
        tags = "".join(f'<span class="cause-tag">错因：{esc(c)}</span>' for c in r["causes"])
        verdicts.append(f'<span class="verdict {R_CLASS[r["result"]]}"><span class="v-point">{esc(name)}</span>'
                        f'<span class="badge">{esc(r["result"])}</span>{tags}</span>')
    results = {r["result"] for r in rows}
    severity = next((cls for res, cls in ASSESSMENT_SEVERITY if res in results), "is-ok")
    sample = rows[0]
    refs_html = ""
    if not sample["answer_text"].strip() and sample["answer_refs"]:
        refs_html = "".join(figure_button(paths, fn, f"答卷 {k + 1}")
                            for k, fn in enumerate(sample["answer_refs"]))
    corr = part.get("correction") or {}
    eff_answer = corr.get("answer", part.get("answer", ""))
    eff_rubric = corr.get("rubric", part.get("rubric", ""))
    erratum = f'<div class="erratum">勘误：{esc(corr["erratum"])}</div>' if corr.get("erratum") else ""
    rubric_html = f'<div class="rich"><p><strong>采分点：</strong></p>{rich(eff_rubric)}</div>' if eff_rubric.strip() else ""
    return (f'<div class="assessment {severity}"><div class="verdicts">' + "".join(verdicts)
            + '</div><div class="pair">'
            f'<div><small>你的作答</small><div class="rich">{rich(sample["answer_text"])}</div>{refs_html}</div>'
            f'<div><small>标准答案</small>{erratum}<div class="rich">{rich_fold_answer(eff_answer)}</div>{rubric_html}</div>'
            '</div>'
            f'<div class="analysis"><small>解析</small><div class="rich">{rich(sample["analysis_md"])}</div></div>'
            '</div>')


def render_article(paths, pmap, q, qid, h2_text, rows_by_part=None, sid_prefix="", start_part=1):
    parts_html, sub_nav = [], []
    for pi, part in enumerate(q.get("parts", []), start_part):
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
                         fmt_time(ts), mode, controls_html(mode), nav, content,
                         overview=render_overview_html(conn))


def render_root_html(conn, paths):
    course = course_dict(conn)
    root = pick_root_round(conn)
    if root is None:
        return fill_template(f"{course['name']} · 待开练", f"{course['name']}　待开练", "", "待开练", "", "",
                             EMPTY_ROOT_HTML, overview=render_overview_html(conn))
    return render_round_page(conn, paths, root, review=root["state"] != "待批改")


def render_round_html(conn, paths, rid):
    row = conn.execute("SELECT * FROM rounds WHERE id = ?", (rid,)).fetchone()
    if row is None:
        raise ValueError(f"轮次 r{rid} 不存在")
    if row["state"] == "草稿":
        raise ValueError(f"轮次 r{rid} 为草稿，无法生成页面")
    return render_round_page(conn, paths, row, review=row["state"] != "待批改")


def render_mistakes_html(conn, paths, items):
    course = course_dict(conn)
    pmap = points_map(conn)
    articles, nav = [], []
    for k, it in enumerate(items, 1):
        r, q, part, rows = it["round"], it["question"], it["part"], it["rows"]
        qid = f"m{k}"
        h2 = f"第 {r['id']} 轮 · 第 {it['qi']} 题" + (f"：{q['title']}" if q.get("title") else "") + f" · 小问 {part['key']}"
        art, subs = render_article(paths, pmap, {"stem": q.get("stem", ""), "images": q.get("images", []), "parts": [part]},
                                   qid, h2, {part["key"]: rows}, sid_prefix=f"{qid}-",
                                   start_part=it["part_index"])
        articles.append(art)
        nav.append(f'<a href="#{qid}">错题 {k}</a>' + "".join(subs))
    content = "".join(articles) or '<div class="empty-state"><h2>暂无错题</h2><p>当前没有仍未消除的错题。</p></div>'
    return fill_template(f"{course['name']} · 错题汇总", f"{course['name']}　错题汇总", fmt_time(now_utc()),
                         "错题本", controls_html("错题本"), "".join(nav), content,
                         overview=render_overview_html(conn))
