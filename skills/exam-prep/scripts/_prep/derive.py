"""exam-prep v0.3 模块化引擎·按轮聚合派生纯函数。"""
import json
from datetime import datetime, timezone

from .store import today_local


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


def recent_questions_for(conn, pid):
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
    return recent


def last_error_for(conn, pid):
    err = conn.execute(
        "SELECT g.round_id, g.part_key, g.result, g.causes_json, g.analysis_md FROM grades g "
        "JOIN rounds r ON r.id = g.round_id WHERE g.point_id = ? AND g.result IN ('有错', '粗心') "
        "ORDER BY r.publish_seq DESC LIMIT 1", (pid,)).fetchone()
    last_error = None
    if err is not None:
        last_error = {"round_id": err["round_id"], "part_key": err["part_key"], "result": err["result"],
                      "causes": json.loads(err["causes_json"]), "analysis_md": err["analysis_md"]}
    return last_error
