"""exam-prep v0.4 模块化引擎·富文本词法解析与全内联离线 HTML 门户渲染。"""
import base64
import contextlib
import html
import json
import os
import re
import tempfile
import urllib.parse
from datetime import datetime, timezone
from pathlib import Path

from .derive import derive_all
from .store import (
    CAUSES,
    EMPTY_ROOT_HTML,
    KATEX_PATH,
    MIME,
    R_CLASS,
    TEMPLATE_PATH,
    course_dict,
    load_round_rows,
    now_utc,
    pick_root_round,
    points_map,
    today_local,
)


def esc(text):
    return html.escape("" if text is None else str(text), quote=True)


def math_span(content, block):
    text = content.replace("\x00", "\n")
    return f'<span class="math" data-block="{1 if block else 0}">{esc(text)}</span>'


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
            k = 1
            while i + k < n and text[i + k] == "`":
                k += 1
            fence = "`" * k
            j = i + k
            close = -1
            while True:
                j = text.find(fence, j)
                if j == -1:
                    break
                if (j == 0 or text[j - 1] != "`") and (j + k == n or text[j + k] != "`"):
                    close = j
                    break
                j += 1
            if close != -1:
                inner = text[i + k:close]
                if len(inner) >= 2 and inner[0] == " " and inner[-1] == " " and inner.strip(" "):
                    inner = inner[1:-1]
                out.append("<code>" + esc(inner) + "</code>")
                i = close + k
                continue
            out.append(esc(fence))
            i += k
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
            if (i == 0 or text[i - 1] != "$") and i + 1 < n and not text[i + 1].isspace() and text[i + 1] != "\x00":
                close = -1
                line_end = n
                for stop in ("\n", "\x00"):
                    pos = text.find(stop, i + 1)
                    if pos != -1 and pos < line_end:
                        line_end = pos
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
_OL_ITEM = re.compile(r"^\s*(\d{1,9})\.\s+")
_UL_ITEM = re.compile(r"^\s*-\s+")


def _inline_para(lines):
    """整段解析行内语法并把单换行转为 <br>（兼容跨行 **加粗**、`代码`、\\(...\\)）。"""
    return inline("\x00".join(lines)).replace("\x00", "<br>")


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
    """块级优先级：围栏代码块 → 块级 $$...$$ → 表格/无序列表/有序列表/段落（段落内保留单换行 <br>）。"""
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
                    blocks.append(("p", "<p>" + _inline_para(["$$" + buf[0]] + buf[1:]) + "</p>"))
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
        if _UL_ITEM.match(line):
            flush_tables()
            items = []
            while i < n and _UL_ITEM.match(lines[i]):
                items.append("<li>" + inline(_UL_ITEM.sub("", lines[i], count=1)) + "</li>")
                i += 1
            blocks.append(("ul", "<ul>" + "".join(items) + "</ul>"))
            continue
        ol_match = _OL_ITEM.match(line)
        if ol_match:
            flush_tables()
            start_num = int(ol_match.group(1))
            expected = start_num
            items = []
            while i < n:
                m = _OL_ITEM.match(lines[i])
                if not m or int(m.group(1)) != expected:
                    break
                items.append("<li>" + inline(_OL_ITEM.sub("", lines[i], count=1)) + "</li>")
                expected += 1
                i += 1
            start_attr = f' start="{start_num}"' if start_num != 1 else ""
            blocks.append(("ol", f"<ol{start_attr}>" + "".join(items) + "</ol>"))
            continue
        para, i = [line], i + 1
        while i < n:
            nxt = lines[i]
            ns = nxt.strip()
            if not ns or ns.startswith("```") or ns.startswith("$$") or _UL_ITEM.match(nxt):
                break
            m_ol = _OL_ITEM.match(nxt)
            if m_ol and int(m_ol.group(1)) == 1:
                break
            if _has_table_pipe(nxt) and i + 1 < n and _is_table_sep(lines[i + 1]):
                break
            para.append(nxt)
            i += 1
        flush_tables()
        blocks.append(("p", "<p>" + _inline_para(para) + "</p>"))
    flush_tables()
    return blocks


def rich(text):
    return "".join(h for _, h in rich_blocks(text))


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
        return f'<p class="erratum">{esc(alt)} 无法显示，请让 Agent 核对附件后重新生成页面。</p>'
    return f'<button class="figure" type="button"><img src="{uri}" alt="{esc(alt)}"></button>'


def fmt_time(ts):
    if not ts:
        return ""
    return datetime.strptime(ts, "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=timezone.utc).astimezone().strftime("%Y-%m-%d %H:%M")


def _overview_metrics(conn):
    course = course_dict(conn)
    derived = derive_all(conn)
    valid = [(pd, d) for pd, d in derived.values() if pd["status"] == "有效"]
    active = [(pd, d) for pd, d in valid if pd["scope"] == "考内"]
    excluded = len(valid) - len(active)
    counts = {"已过": 0, "初步过": 0, "待复测": 0, "未测": 0}
    chapters = {}
    for pd, d in valid:
        ch = chapters.setdefault(pd["chapter"], {
            "chapter": pd["chapter"], "passed": 0, "prelim": 0, "retest": 0, "untested": 0,
            "total": 0, "excluded": 0,
        })
        if pd["scope"] != "考内":
            ch["excluded"] += 1
            continue
        state = d["state"]
        counts[state] = counts.get(state, 0) + 1
        ch["total"] += 1
        if state == "已过":
            ch["passed"] += 1
        elif state == "初步过":
            ch["prelim"] += 1
        elif state == "待复测":
            ch["retest"] += 1
        else:
            ch["untested"] += 1
    priority = [(pd, d) for pd, d in active if d["state"] in ("待复测", "初步过")]

    def sort_key(item):
        pd, d = item
        seq = d["last_activity_seq"]
        return (0 if d["state"] == "待复测" else 1, -pd["weight"], -d["rounds_since_activity"],
                (seq is not None, seq or 0), pd["id"])

    priority.sort(key=sort_key)
    return {
        "course": course, "all_points": len(derived), "valid": valid, "active": active, "excluded": excluded,
        "counts": counts, "total": len(active), "passed": counts["已过"],
        "chapters": list(chapters.values()), "priority": priority,
    }


def _stacked_bar_html(passed, prelim, retest, total, cls):
    if total <= 0:
        return ""
    segs = []
    for n, sc in ((passed, "seg-ok"), (prelim, "seg-prelim"), (retest, "seg-retest")):
        if n > 0:
            segs.append(f'<span class="{sc}" style="width:{n / total * 100:.2f}%"></span>')
    return (f'<div class="{cls}" role="progressbar" aria-valuemin="0" aria-valuemax="{total}" '
            f'aria-valuenow="{passed}">{"".join(segs)}</div>')


def _exam_due_badge(exam_date):
    if not exam_date:
        return ""
    try:
        target = datetime.strptime(exam_date, "%Y-%m-%d").date()
        delta = (target - today_local()).days
    except ValueError:
        return f'<span class="ov-due">{esc(exam_date)}</span>'
    if delta > 0:
        txt = f"生成时距考 {delta} 天"
    else:
        txt = f"考试日 {exam_date}"
    return f'<span class="ov-due" title="考试日期：{esc(exam_date)}">{esc(txt)}</span>'


def _ov_btn_html(passed, total):
    ratio = (passed / total) if total > 0 else 0.0
    circ = 37.7
    offset = circ * (1.0 - ratio)
    ring = (f'<svg width="16" height="16" viewBox="0 0 16 16" aria-hidden="true">'
            f'<circle cx="8" cy="8" r="6" fill="none" stroke="#dce4ee" stroke-width="2.2"/>'
            f'<circle cx="8" cy="8" r="6" fill="none" stroke="#0f766e" stroke-width="2.2" '
            f'stroke-linecap="round" stroke-dasharray="{circ:.1f}" stroke-dashoffset="{offset:.1f}" '
            f'transform="rotate(-90 8 8)"/></svg>')
    return (f'<button id="overview-btn" class="ov-btn" type="button" aria-expanded="false" '
            f'aria-controls="overview-panel">{ring}<span>总览</span>'
            f'<span class="ov-ratio">{passed}/{total}</span></button>')


def render_overview_button(conn, metrics=None):
    m = metrics if metrics is not None else _overview_metrics(conn)
    return _ov_btn_html(m["passed"], m["total"])


def render_overview_html(conn, metrics=None):
    """右上角总览浮层：只展示总进度、待优先回炉与分章进度，绝不包含计划、线索、criteria、原题或标答。"""
    m = metrics if metrics is not None else _overview_metrics(conn)
    course, counts, total, passed = m["course"], m["counts"], m["total"], m["passed"]
    out = ['<div class="ov">']

    pct_txt = f"{int(passed * 100 / total + 0.5)}%" if total else "0%"
    due = _exam_due_badge(course.get("exam_date"))
    out.append('<div class="ov-sec"><div class="ov-h"><span>总进度</span></div>'
               f'<div class="ov-hero-top"><div class="ov-hero-num"><span class="ov-pct">{pct_txt}</span>'
               f'<span class="ov-sub">已过 {passed} / 考内 {total}</span></div>{due}</div>')
    if total:
        out.append(_stacked_bar_html(passed, counts["初步过"], counts["待复测"], total, "ov-stack"))
        stat_items = (
            ("已过", counts["已过"], "var(--ok-bar)"),
            ("初步过", counts["初步过"], "var(--prelim-bar)"),
            ("待复测", counts["待复测"], "var(--err-bar)"),
            ("未测", counts["未测"], "#cbd5e1"),
        )
        out.append('<div class="ov-stats">' + "".join(
            f'<div class="ov-stat"><span class="ov-stat-v">{val}</span>'
            f'<span class="ov-stat-k"><i style="background:{color}"></i>{label}</span></div>'
            for label, val, color in stat_items
        ) + '</div>')
    elif m["all_points"] == 0:
        out.append('<div class="ov-empty">尚未导入考点</div>')
    elif not m["valid"]:
        out.append(f'<div class="ov-empty">当前无有效考点（{m["all_points"]} 个已停用/已拆分）</div>')
    else:
        out.append(f'<div class="ov-empty">当前无考内考点（另有 {m["excluded"]} 个考点已标为不考/了解）</div>')
    out.append('</div>')

    priority = m["priority"]
    if priority:
        out.append(f'<div class="ov-sec"><div class="ov-h"><span>待优先回炉</span>'
                   f'<span class="ov-h-cnt">{len(priority)}</span></div><div class="ov-list">')
        for pd, d in priority[:6]:
            label = " ".join(f"{pd['code']} {pd['name']}".split()) if pd["code"] else " ".join(pd["name"].split())
            badge_cls = "is-retest" if d["state"] == "待复测" else "is-prelim"
            causes = "".join(f'<span class="ov-cause">{esc(c)}</span>' for c in d["active_causes"])
            out.append(f'<div class="ov-item"><span class="ov-name">{esc(label)}</span>'
                       f'<span class="ov-tags">{causes}<span class="ov-badge {badge_cls}">{esc(d["state"])}</span></span></div>')
        out.append('</div>')
        if len(priority) > 6:
            out.append(f'<div class="ov-more">另有 {len(priority) - 6} 项待回炉，详见 考点.md</div>')
        out.append('</div>')

    chapters = m["chapters"]
    if chapters:
        out.append('<div class="ov-sec"><div class="ov-h"><span>分章进度</span></div><div class="ov-chs">')
        for ch in chapters:
            if ch["total"]:
                retest = f'<span class="ov-retest">{ch["retest"]} 待复测</span>' if ch["retest"] else ""
                meta = f'<span>{ch["passed"]}/{ch["total"]}</span>{retest}'
                bar = _stacked_bar_html(ch["passed"], ch["prelim"], ch["retest"], ch["total"], "ov-mini-stack")
            else:
                meta = f'<span>0/0（{ch["excluded"]} 非考内）</span>'
                bar = ""
            out.append(f'<div class="ov-ch"><div class="ov-ch-top"><span class="ov-ch-name">{esc(ch["chapter"])}</span>'
                       f'<span class="ov-ch-meta">{meta}</span></div>{bar}</div>')
        out.append('</div></div>')

    out.append('</div>')
    return "".join(out)


MODE_CLASS = {"评阅": "mode-review", "试卷": "mode-paper", "错题本": "mode-mistakes", "待开练": "mode-idle"}


def mode_badge_html(mode):
    cls = MODE_CLASS.get(mode, "mode-idle")
    return f'<span id="mode-pill" class="mode-pill {cls}">{esc(mode)}</span>'


def controls_html(mode):
    if mode == "评阅":
        return '<button id="switcher" type="button">查看试卷</button>'
    return ""


FILTER_VERDICT_SPEC = (
    ("有错", "fc-err", "var(--err-bar)"),
    ("粗心", "fc-slip", "var(--slip-bar)"),
    ("非独立", "fc-dep", "var(--prelim-bar)"),
    ("全对", "fc-ok", "var(--ok-bar)"),
    ("未做", "fc-skip", "#94a3b8"),
    ("废题", "fc-void", "#8b5cf6"),
)


def render_filter_bar(part_tokens_list, label="本轮诊断"):
    total = len(part_tokens_list)
    if not total:
        return ""
    verdict_btns, cause_btns = [], []
    for res, cls, dot_color in FILTER_VERDICT_SPEC:
        tok = f"r:{res}"
        cnt = sum(1 for toks in part_tokens_list if tok in toks)
        if cnt:
            verdict_btns.append(
                f'<button type="button" class="f-chip {cls}" data-filter="{esc(tok)}" aria-pressed="false">'
                f'<span class="f-dot" style="background:{dot_color}"></span>{esc(res)}'
                f'<span class="f-cnt">{cnt}</span></button>'
            )
    for cause in CAUSES:
        tok = f"c:{cause}"
        cnt = sum(1 for toks in part_tokens_list if tok in toks)
        if cnt:
            cause_btns.append(
                f'<button type="button" class="f-chip fc-cause" data-filter="{esc(tok)}" aria-pressed="false">'
                f'{esc(cause)}<span class="f-cnt">{cnt}</span></button>'
            )
    sep = '<span class="fb-sep" aria-hidden="true"></span>' if (verdict_btns and cause_btns) else ""
    all_btn = (f'<button type="button" class="f-chip is-active" data-filter="" aria-pressed="true">'
               f'全部<span class="f-cnt">{total}</span></button>')
    return (f'<div id="filter-bar" class="filter-bar" role="toolbar" title="按考点判定筛选小问，同一问可归入多类" '
            f'aria-label="按考点判定筛选小问，同一问可归入多类">'
            f'<span class="fb-title">{esc(label)}</span>{all_btn}'
            f'{"".join(verdict_btns)}{sep}{"".join(cause_btns)}</div>')


def fill_template(title, heading, time_text, mode, controls, nav, content, overview="", overview_btn="", toolbar=""):
    try:
        tpl = TEMPLATE_PATH.read_text(encoding="utf-8")
        katex = KATEX_PATH.read_text(encoding="utf-8")
    except OSError as exc:
        raise ValueError(f"无法读取页面模板或 KaTeX：{exc}")
    reps = {
        "@@title@@": esc(title),
        "@@heading@@": esc(heading),
        "@@time@@": esc(time_text),
        "@@mode@@": mode_badge_html(mode),
        "@@controls@@": controls,
        "@@ov_btn@@": overview_btn or _ov_btn_html(0, 0),
        "@@nav@@": nav,
        "@@toolbar@@": toolbar,
        "@@overview@@": overview,
        "@@math@@": "<script>" + katex + "</script>",
        "@@content@@": content,
    }
    return re.sub(r"@@(title|heading|time|mode|controls|ov_btn|nav|toolbar|overview|math|content)@@",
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
SEVERITY_DOT = {"is-err": "dot-err", "is-slip": "dot-slip", "is-dep": "dot-dep",
                "is-void": "dot-void", "is-skip": "dot-skip", "is-ok": "dot-ok"}


def _rows_severity(rows):
    results = {r["result"] for r in rows}
    return next((cls for res, cls in ASSESSMENT_SEVERITY if res in results), "is-ok")


def render_assessment(paths, pmap, part, rows):
    verdicts = []
    for r in rows:
        name = pmap.get(r["point_id"], {}).get("name", f"p{r['point_id']}")
        tags = "".join(f'<span class="cause-tag">错因：{esc(c)}</span>' for c in r["causes"])
        role = ('<span class="v-role">主测</span>' if r["is_main"]
                else '<span class="v-role is-aux">辅测</span>')
        verdicts.append(f'<span class="verdict {R_CLASS[r["result"]]}"><span class="v-point">{esc(name)}</span>'
                        f'{role}<span class="badge">{esc(r["result"])}</span>{tags}</span>')
    severity = _rows_severity(rows)
    sample = rows[0]
    refs_html = ""
    if not sample["answer_text"].strip() and sample["answer_refs"]:
        refs_html = "".join(figure_button(paths, fn, f"答卷 {k + 1}")
                            for k, fn in enumerate(sample["answer_refs"]))
    if not sample["answer_text"].strip() and not refs_html:
        answer_html = '<p class="muted-empty">本问没有作答记录</p>'
    elif sample["answer_text"].strip():
        answer_html = f'<div class="rich">{rich(sample["answer_text"])}</div>'
    else:
        answer_html = ""
    corr = part.get("correction") or {}
    eff_answer = corr.get("answer", part.get("answer", ""))
    eff_rubric = corr.get("rubric", part.get("rubric", ""))
    erratum = f'<div class="erratum">勘误：{esc(corr["erratum"])}</div>' if corr.get("erratum") else ""
    if eff_answer.strip():
        answer_md_html = f'<div class="rich">{rich(eff_answer)}</div>'
    else:
        answer_md_html = '<p class="muted-empty">本问未附标准答案</p>'
    rubric_html = (f'<div class="rubric-box"><span class="rubric-label">采分点</span>'
                   f'<div class="rich">{rich(eff_rubric)}</div></div>') if eff_rubric.strip() else ""
    return (f'<div class="assessment {severity}"><div class="assess-head">' + "".join(verdicts)
            + '</div><div class="pair">'
            f'<div class="pair-col"><div class="col-label">你的作答</div>'
            f'{answer_html}{refs_html}</div>'
            f'<div class="pair-col"><div class="col-label">标准答案</div>{erratum}'
            f'{answer_md_html}{rubric_html}</div>'
            '</div>'
            f'<div class="analysis"><div class="analysis-inner"><div class="col-label">解析</div>'
            f'<div class="rich">{rich(sample["analysis_md"])}</div></div></div>'
            '</div>')


def render_article(paths, pmap, q, qid, h2_text, rows_by_part=None, sid_prefix="", start_part=1, token_sink=None):
    parts_html, sub_nav = [], []
    for pi, part in enumerate(q.get("parts", []), start_part):
        sid = f"p-{sid_prefix}{part['key']}"
        attrs, assessment, dot = "", "", ""
        if rows_by_part is not None:
            rows = order_part_rows(part, rows_by_part.get(part["key"], []))
            tokens = []
            for r in rows:
                tokens.append(f"r:{r['result']}")
                tokens.extend(f"c:{c}" for c in r["causes"])
            uniq = list(dict.fromkeys(tokens))
            if token_sink is not None:
                token_sink.append(set(uniq))
            attrs = f' data-filters="{esc(" ".join(uniq))}"'
            assessment = render_assessment(paths, pmap, part, rows)
            dot = f'<span class="nav-dot {SEVERITY_DOT[_rows_severity(rows)]}" aria-hidden="true"></span>'
        parts_html.append(
            f'<section class="part" id="{esc(sid)}"{attrs}><b>({pi})</b><div class="part-body">'
            f'<div class="rich">{rich(part.get("prompt", ""))}</div>{assessment}</div></section>')
        sub_nav.append(f'<a class="sub" href="#{esc(urllib.parse.quote(sid, safe=""))}"><span>({pi})</span>{dot}</a>')
    figs = "".join(figure_button(paths, img, f"题图 {k + 1}") for k, img in enumerate(q.get("images", [])))
    art = (f'<article id="{esc(qid)}"><h2>{esc(h2_text)}</h2>'
           f'<div class="rich">{rich(q.get("stem", ""))}</div>{figs}{"".join(parts_html)}</article>')
    return art, sub_nav


def _render_round_articles(paths, pmap, paper, rows_by_part=None, sid_prefix="", token_sink=None):
    articles, nav = [], []
    for qi, q in enumerate(paper.get("questions", []), 1):
        qid = f"q{qi}"
        h2 = f"第 {qi} 题" + (f"：{q['title']}" if q.get("title") else "")
        art, subs = render_article(paths, pmap, q, qid, h2, rows_by_part, sid_prefix, token_sink=token_sink)
        articles.append(art)
        nav.append(f'<a href="#{qid}">第 {qi} 题</a>' + "".join(subs))
    return "".join(articles), "".join(nav)


def render_round_page(conn, paths, row, review=False):
    course = course_dict(conn)
    paper = json.loads(row["paper_json"])
    rows_by_part = load_round_rows(conn, row["id"]) if review else None
    token_sink = [] if review else None
    content, nav = _render_round_articles(paths, points_map(conn), paper, rows_by_part, token_sink=token_sink)
    mode = "评阅" if review else "试卷"
    ts = row["graded_at"] or row["published_at"] if review else row["published_at"]
    metrics = _overview_metrics(conn)
    toolbar = render_filter_bar(token_sink, "本轮诊断") if review else ""
    return fill_template(f"{course['name']} · 第 {row['id']} 轮",
                         f"{course['name']}　第 {row['id']} 轮：{row['title']}",
                         fmt_time(ts), mode, controls_html(mode), nav, content,
                         overview=render_overview_html(conn, metrics),
                         overview_btn=render_overview_button(conn, metrics),
                         toolbar=toolbar)


def render_root_html(conn, paths):
    course = course_dict(conn)
    root = pick_root_round(conn)
    if root is None:
        metrics = _overview_metrics(conn)
        return fill_template(f"{course['name']} · 待开练", f"{course['name']}　待开练", "", "待开练", "", "",
                             EMPTY_ROOT_HTML, overview=render_overview_html(conn, metrics),
                             overview_btn=render_overview_button(conn, metrics))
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
    articles, nav, token_sink = [], [], []
    for k, it in enumerate(items, 1):
        r, q, part, rows = it["round"], it["question"], it["part"], it["rows"]
        qid = f"m{k}"
        h2 = f"第 {r['id']} 轮 · 第 {it['qi']} 题" + (f"：{q['title']}" if q.get("title") else "")
        art, subs = render_article(paths, pmap, {"stem": q.get("stem", ""), "images": q.get("images", []), "parts": [part]},
                                   qid, h2, {part["key"]: rows}, f"m{k}-", start_part=it["part_index"], token_sink=token_sink)
        articles.append(art)
        nav.append(f'<a href="#{qid}">第 {r["id"]} 轮 · 题 {it["qi"]}</a>' + "".join(subs))
    body = "".join(articles) or ('<div class="empty-state"><h2>暂无错题</h2>'
                                 '<p>本次筛选没有找到错题。</p></div>')
    metrics = _overview_metrics(conn)
    return fill_template(f"{course['name']} · 错题本", f"{course['name']}　错题本", fmt_time(now_utc()),
                         "错题本", controls_html("错题本"), "".join(nav), body,
                         overview=render_overview_html(conn, metrics),
                         overview_btn=render_overview_button(conn, metrics),
                         toolbar=render_filter_bar(token_sink, "错题筛选"))
