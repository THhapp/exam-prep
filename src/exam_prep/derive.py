"""Pure decisions over ordered course facts."""

from itertools import combinations, groupby

FORMS = "辨认 回忆 应用"
FAIL = "错或部分错"


def scope(a, claims, directives, scene):
    def matches(record):
        if "where" in record and record["where"] is None:
            return False
        if "where" in record:
            return all(a[k] == v for k, v in record["where"].items())
        return record["target"] in {"course", a["chapter"], a["topic"], a["id"]}

    ambiguous = [
        r["id"]
        for r in claims + directives
        if "where" in r
        and r["where"] is None
        and r["target"] in (a["chapter"], a["topic"])
        and not r.get("revoked")
    ]
    applicable = [c for c in claims if matches(c) and c.get("scene", scene) == scene]
    replaced = {c.get("replaces") for c in applicable}
    active = [c for c in applicable if c["id"] not in replaced]
    explicit = [c for c in active if c["basis"] == "当期明示" and c["rule"] != "未知"]
    rules = {
        c["rule"]
        for c in explicit or active
        if c["rule"] in ("主练", "了解", "明确排除")
    }
    group = next(iter(rules)) if len(rules) == 1 else "主练"
    if not a.get("source") or a.get("candidate"):
        group = "待核候选"
    paused = False
    base = group
    for d in directives:
        if not matches(d) or d.get("revoked"):
            continue
        mode = d["mode"]
        if mode in ("暂停", "阅读", "恢复"):
            paused = mode != "恢复"
        elif mode == "移出":
            group = "学习者移出"
        elif mode == "加练":
            group = "主练" if base in ("了解", "主练") else "额外练习"
    return {
        "scope": "退场" if a.get("retired") else group,
        "paused": paused,
        "conflict": len(rules) > 1 or bool(ambiguous),
        "ambiguous": ambiguous,
        "basis": [c["id"] for c in active],
    }


def replay(target, rows):
    tested = matched = gap = passed = False
    wins = []
    review = []
    causes = set()
    reason = "未安排"
    for attempt, batch in groupby(rows, lambda j: j["order"]):
        errors, successes = [], []
        for j in batch:
            reason = j["disposition"]
            if reason == "待复核":
                review.append(j["id"])
            if reason != "有效":
                continue
            reason = j["result"]
            if reason == FAIL:
                errors.append(j)
            if j["role"] != "主":
                continue
            tested = True
            if j["form"] == target:
                matched = True
                if reason == "独立全对":
                    successes.append(
                        (
                            attempt,
                            j["origin"],
                            j.get("condition"),
                            j.get("fingerprint", j["origin"]),
                        )
                    )
        if errors:
            wins.clear()
            passed = False
            gap = True
            for j in errors:
                causes.update(j["causes"])
            continue
        wins.extend(successes)
        if target == "辨认":
            passed = any(
                x[2] and y[2] and all(a != b for a, b in zip(x, y))
                for x, y in combinations(wins, 2)
            )
        else:
            passed = bool(wins)
        if passed:
            gap = False
            causes.clear()
    state = (
        "未实测"
        if not tested
        else "形态不足"
        if not matched
        else "已达标"
        if passed
        else "待复测"
    )
    return {
        "state": state,
        "tested": tested,
        "matched": matched,
        "gap": gap,
        "causes": sorted(causes),
        "review": review,
        "reason": "辨认待二检" if wins and not passed else reason,
    }


def coverage(rows):
    main = [a for a in rows if a["scope"] == "主练"]
    topics = {}
    for a in main:
        counts = topics.setdefault(a["chapter"] + " / " + a["topic"], [0, 0])
        counts[0] += int(a["state"] == "已达标")
        counts[1] += 1
    return {
        "total": len(main),
        "tested": sum(a["tested"] for a in main),
        "matched": sum(a["matched"] for a in main),
        "passed": sum(a["state"] == "已达标" for a in main),
        "topics": topics,
    }
